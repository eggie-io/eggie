import { delay, http, HttpResponse } from "msw";
import { RESERVED } from "../projects/secrets";
import { slugify } from "../projects/slugify";
import type { AddressList, CustomAddress, DnsRecord, DomainProblem } from "../domains/domains";
import type { Discovered, Job, JobKind, Project } from "../projects/types";
import type { PushRecord, TargetInstance } from "../push/push";
import { baseName, joinPath, parentOf } from "../uploads/paths";

export const SCENARIOS = [
  "ok",
  "empty",
  "fresh",
  "expired",
  "handoff-spent",
  "old-api",
  "down",
  "starting",
  "lost-mid-use",
  "wrong-host",
  "uploads",
  "full",
  "fills-up",
  "busy",
  "locked",
  "account-needed",
  "account-pending",
  "account-denied",
  "account-revoked",
  "account-unreachable",
  "public-on",
  "public-expiring",
  "public-active-elsewhere",
  "public-unavailable",
  "github-pending",
  "github-denied",
  "github-expired",
  "github-applying",
  "github-outdated",
  "github-reconnect",
  "github-clone-fails",
  "github-put-fails",
  "agents-connected",
  "agents-installing",
  "agents-failed",
  "secrets",
  "site",
  "site-signed-out",
  "instances",
  "no-instances",
  "instances-down",
  "push-no-account",
  "push-offline",
  "push-no-instances",
  "push-instances",
  "push-running",
  "push-done-secrets",
  "push-rate-limited",
  "instance-waiting-secrets",
  "handoff-new",
  "handoff-github",
  "handoff-folder",
  "update-available",
  "update-failed",
  "updating",
  "docs",
  "domains-none",
  "domains-waiting",
  "domains-active",
  "domains-problem",
  "domains-unavailable",
  "no-dns",
] as const;
export type Scenario = (typeof SCENARIOS)[number];

export function scenarioFrom(search: string): Scenario {
  const wanted = new URLSearchParams(search).get("scenario");
  return SCENARIOS.find((scenario) => scenario === wanted) ?? "ok";
}

const DOMAIN = "local.eggie.space";
let shownDomain = DOMAIN;
const address = (id: string, sub?: string) => `http://${sub ? `${sub}.` : ""}${id}.${shownDomain}:39080`;
const nowSec = () => Date.now() / 1000;

const LOOPBACK = { code: "bound_to_loopback", message: "the web service listens on 127.0.0.1 inside its container" };
const NO_COMPOSE = { code: "compose_missing", message: "there's no docker-compose.yml in this project yet" };

function project(id: string, over: Partial<Project> = {}): Project {
  return {
    id,
    status: "stopped",
    domain: DOMAIN,
    path: `/opt/eggie/projects/${id}`,
    urls: [address(id)],
    problem: null,
    empty: false,
    origin: "new",
    ran_ok: true,
    repo: null,
    remote_elsewhere: false,
    web: [{ url: address(id), service: "web", primary: true }],
    first_run: false,
    job: null,
    public: { state: "off", note: null },
    restart_needed: false,
    secrets_requested: 0,
    push: { blocked: null, last: null },
    start_when_ready: false,
    domains: [],
    ...over,
  };
}

function emptyProject(id: string): Project {
  return project(id, { urls: [], web: [], empty: true, problem: NO_COMPOSE, first_run: true, ran_ok: false });
}

const LOGS = `11:04:19 photo-sorter_web  listening on 127.0.0.1:8000
11:04:22 proxy  GET / → ECONNREFUSED 172.19.0.4:8000
11:04:27 proxy  health check failed 3/3
`;

// Same codes and wording as the API's own refusals.
const refuse = (code: string, message: string, status: number) =>
  HttpResponse.json({ error: { code, message } }, { status });
const notSignedIn = () => refuse("not_signed_in", "open Eggie from the desktop app to sign in", 401);
const expired = () => refuse("session_expired", "your sign-in ran out; open Eggie from the desktop app again", 401);
const notFound = (id: string) => refuse("project_not_found", `no project called ${id}`, 404);
const busy = () => refuse("project_busy", "this project is busy with another job", 409);

export function handlersFor(scenario: Scenario) {
  const onSite = scenario.startsWith("site") || scenario.startsWith("domains-") || scenario === "fresh";
  let signedIn = !["expired", "handoff-spent", "site-signed-out", "down", "wrong-host"].includes(scenario);
  const MOCK_CODE = "WDJB-MJHT";
  const pendingAccount = () => ({
    state: "pending" as const,
    user_code: MOCK_CODE,
    url: `https://eggie.example/device?user_code=${MOCK_CODE}`,
    expires_at: nowSec() + 600,
  });
  let account: Record<string, unknown> = scenario.startsWith("account-")
    ? scenario === "account-pending"
      ? pendingAccount()
      : { state: "signed_out", error: scenario === "account-revoked" ? "revoked" : null }
    : { state: "signed_in", email: "ada@example.com", sync: { last_ok_at: nowSec(), last_error: null } };
  let approveAt = 0;
  // The sign-in screen asks for a code as soon as it shows, so the stand-in
  // for "approved in the browser" counts from a click, not from the code.
  let pressed = false;
  if (typeof document !== "undefined") document.addEventListener("click", () => { pressed = true; });
  const GH_CODE = "C0DE-F00D";
  const ghConnected = (setup: string, setup_error: string | null = null) =>
    ({ state: "connected", login: "ada", name: "Ada", email: "1+ada@users.noreply.github.com", setup, setup_error });
  const ghPending = () => ({ state: "pending", user_code: GH_CODE, url: "https://github.com/login/device", expires_at: nowSec() + 900 });
  let github: Record<string, unknown> =
    scenario === "github-pending" ? ghPending()
    : scenario === "github-applying" ? ghConnected("applying")
    : scenario === "github-outdated" ? ghConnected("runtime_outdated")
    : scenario === "github-reconnect" ? { state: "needs_reconnect", login: "ada" }
    : { state: "disconnected", error: null };
  let ghSettleAt = 0;
  shownDomain = scenario === "no-dns" ? "localhost" : DOMAIN;
  const projects = new Map<string, Project>();
  const linkedRepos = new Map<string, string>([["ada/recipe-box", "recipe-box"]]);
  const discovered: Discovered[] = [];
  const jobs = new Map<string, Job>();
  const secrets = new Map<string, { names: Map<string, number>; files: Map<string, string>; requested: Map<string, string>; fileRequests: Set<string>; unused: Set<string> }>();
  const secretsOf = (id: string) => {
    let entry = secrets.get(id);
    if (!entry) {
      entry = scenario === "secrets" && id === "recipe-box"
        ? { names: new Map([["STRIPE_KEY", nowSec()]]), files: new Map<string, string>(), requested: new Map([["OPENAI_API_KEY", "OpenAI → API keys → Create new secret key"], ["APPLE_AUTH_KEY", "Apple → Users and Access → Keys → download the .p8"]]), fileRequests: new Set(["APPLE_AUTH_KEY"]), unused: new Set<string>() }
        : scenario === "instance-waiting-secrets" && id === "weekend-shop"
        ? {
            files: new Map<string, string>(),
            names: new Map([["MAIL_PASSWORD", nowSec() - 3600], ["OLD_SENTRY_DSN", nowSec() - 86_400]]),
            requested: new Map([
              ["STRIPE_KEY", "Set on your computer. Enter its value for the kitchen."],
              ["OPENAI_API_KEY", "OpenAI → API keys → Create new secret key"],
            ]),
            fileRequests: new Set<string>(),
            unused: new Set(["OLD_SENTRY_DSN"]),
          }
        : { names: new Map(), files: new Map<string, string>(), requested: new Map(), fileRequests: new Set<string>(), unused: new Set<string>() };
      secrets.set(id, entry);
    }
    return entry;
  };
  const touched = (target: Project) => {
    if (target.status === "started_ok" || target.status === "crash_looping") target.restart_needed = true;
  };

  let putFailed = false;
  function startJob(target: Project, kind: JobKind): Job {
    const id = Math.random().toString(16).slice(2, 14);
    const steps =
      kind === "down" ? ["preparing", "stopping"]
      : kind === "clone" ? ["cloning", "starting", "checking"]
      : kind === "github" ? ["preparing", "creating", "uploading"]
      : ["preparing", "starting", "checking"];
    const stepMs = target.first_run && kind !== "down" ? 6000 : 2000;
    const job: Job = {
      job_id: id,
      kind,
      phase: steps[0],
      state: "running",
      detail: "",
      result: null,
      started_at: nowSec(),
      finished_at: null,
    };
    jobs.set(id, job);
    target.job = { id, kind, phase: steps[0], started_at: job.started_at };
    let step = 0;
    const tick = () => {
      // github-clone-fails exercises the failure path while still on the
      // "cloning" phase, before any other step runs.
      if (kind === "clone" && scenario === "github-clone-fails" && step === 0) {
        target.job = null;
        job.state = "failed";
        job.detail = "fatal: repository not found";
        job.finished_at = nowSec();
        return;
      }
      step += 1;
      if (step < steps.length) {
        job.phase = steps[step];
        if (target.job) target.job = { ...target.job, phase: job.phase };
        window.setTimeout(tick, stepMs);
        return;
      }
      target.job = null;
      job.finished_at = nowSec();
      if (kind === "github") {
        // github-put-fails fails the first upload, so Try again can be walked.
        if (scenario === "github-put-fails" && !putFailed) {
          putFailed = true;
          job.state = "failed";
          job.detail = "GitHub can't be reached. Check the internet connection and try again.";
          return;
        }
        target.repo = `ada/${target.id}`;
        job.state = "done";
        job.result = { repo: target.repo };
        return;
      }
      if (kind === "down") {
        target.status = "stopped";
        job.state = "done";
        job.result = { status: "stopped" };
        return;
      }
      target.first_run = false;
      target.restart_needed = false;
      target.status = "started_ok";
      // photo-sorter never gets better, so "Try again" can be walked.
      target.problem = target.id === "photo-sorter" ? LOOPBACK : null;
      if (!target.problem) target.ran_ok = true;
      // started_ok with a diagnosed problem still finishes the job as done,
      // same as the real API; the problem lives on the project, in result.
      job.state = "done";
      job.detail = "";
      job.result = { status: target.status, urls: target.urls, problem: target.problem };
    };
    window.setTimeout(tick, stepMs);
    return job;
  }

  // Shared by POST /api/projects and the GitHub clone mock, so a bad name or
  // a clash with an existing project is refused the same way from both.
  function makeProject(rawId: string, origin: Project["origin"] = "new"): Project | Response {
    const id = slugify(rawId);
    if (!id) return refuse("invalid_project", "a project needs a name made of letters, numbers or dashes", 422);
    if (projects.has(id)) return refuse("project_exists", `a project called ${id} already exists`, 409);
    const created = { ...emptyProject(id), origin };
    projects.set(id, created);
    return created;
  }

  if (scenario !== "empty" && scenario !== "fresh") {
    const minutesAgo = (n: number) => nowSec() - n * 60;
    for (const p of [
      project("recipe-box", {
        status: "started_ok",
        urls: [address("recipe-box"), address("recipe-box", "api"), address("recipe-box", "studio")],
        web: [
          { url: address("recipe-box"), service: "web", primary: true },
          { url: address("recipe-box", "api"), service: "api", primary: false },
          { url: address("recipe-box", "studio"), service: "studio", primary: false },
        ],
      }),
      project("weekend-shop"),
      project("tiny-crm", { first_run: true }),
      project("photo-sorter", { status: "started_ok", problem: LOOPBACK }),
      emptyProject("notes-app"),
      project("old-blog", { urls: [], web: [], problem: { code: "folder_missing", message: "this project's folder is gone" } }),
    ]) {
      projects.set(p.id, p);
    }
    startJob(projects.get("tiny-crm")!, "up");
    if (scenario === "handoff-github") {
      projects.set("sebone-poc", project("sebone-poc", {
        origin: "github",
        repo: "ada/sebone-poc",
        ran_ok: false,
        status: "failed_to_start",
        problem: { code: "failed_to_start", message: 'failed to solve: process "/bin/sh -c npm ci" did not complete successfully: exit code 1' },
      }));
    }
    if (scenario === "handoff-folder") {
      projects.set("family-photos", { ...emptyProject("family-photos"), origin: "folder" });
    }
    discovered.push(
      { name: "invoice-helper", seen_at: minutesAgo(4), adoptable: true, reason: null },
      { name: "spice-rack", seen_at: minutesAgo(20), adoptable: false, reason: "compose_missing" },
      { name: "Tax Stuff", seen_at: minutesAgo(130), adoptable: false, reason: "bad_name" },
    );
    if (scenario === "public-on" || scenario === "public-expiring") {
      const box = projects.get("recipe-box")!;
      box.public = {
        state: "on",
        urls: [{ url: "https://k3x9m2p7qa.eggie.io", service: "web", local_url: address("recipe-box") }],
        expires_at: nowSec() + (scenario === "public-expiring" ? 20 : 42 * 60),
      };
    }
    // recipe-box shows the disabled state; the others still reach the refused POST below.
    if (scenario === "public-unavailable") {
      projects.get("recipe-box")!.public = {
        state: "unavailable",
        reason: { code: "not_registered", message: "This project isn't linked to your account yet. Try again in a minute." },
      };
    }
  }

  const GB = 1024 ** 3;
  interface Node { kind: "file" | "folder"; size: number; modified: number }
  const trees = new Map<string, Map<string, Node>>();
  const hoursAgo = (n: number) => nowSec() - n * 3600;

  function tree(id: string): Map<string, Node> {
    let t = trees.get(id);
    if (!t) {
      t = new Map();
      trees.set(id, t);
    }
    return t;
  }

  function put(id: string, path: string, node: Node): void {
    const t = tree(id);
    for (let dir = parentOf(path); dir !== ""; dir = parentOf(dir)) {
      if (!t.has(dir)) t.set(dir, { kind: "folder", size: 0, modified: node.modified });
    }
    t.set(path, node);
  }

  const seedFile = (id: string, path: string, size: number, modified: number) => put(id, path, { kind: "file", size, modified });
  if (projects.has("recipe-box")) {
    seedFile("recipe-box", "recipes-seed.csv", 2.1 * 1024 ** 2, hoursAgo(26));
    seedFile("recipe-box", "README.md", 4 * 1024, hoursAgo(72));
    seedFile("recipe-box", "package.json", 2 * 1024, nowSec() - 11 * 60);
    for (const name of ["orders.csv", "users.csv", "notes.txt"]) seedFile("recipe-box", `data/${name}`, 40 * 1024, hoursAgo(26));
    for (let i = 1; i <= 48; i += 1) seedFile("recipe-box", `public/img-${i}.png`, 90 * 1024, hoursAgo(2));
    for (let i = 1; i <= 112; i += 1) seedFile("recipe-box", `src/module-${i}.ts`, 3 * 1024, nowSec() - 11 * 60);
  }
  const contents = new Map<string, { body: string; type: string }>();
  const seedText = (id: string, path: string, body: string, type = "text/markdown") => {
    seedFile(id, path, body.length, nowSec() - 5 * 60);
    contents.set(`${id}/${path}`, { body, type });
  };
  if (scenario === "docs" && projects.has("recipe-box")) {
    seedText("recipe-box", ".eggie/docs/index.md", [
      "# Try it on your phone",
      "",
      "Open **Expo Go** and scan this code. Your phone must be on the same Wi-Fi.",
      "",
      "```qr",
      "exp://192.168.1.5:8081",
      "```",
      "",
      "![The app's home screen](home.svg)",
      "",
      "When you're happy with it, follow [Publish to the stores](stores.md).",
      "",
      "<script>alert('this shows as text')</script>",
      "",
      "| Account | Login |",
      "|:--|:--|",
      "| Admin | `admin@example.com` |",
    ].join("\n"));
    seedText("recipe-box", ".eggie/docs/stores.md", [
      "# Publish to the stores",
      "",
      "1. Create an [Apple developer account](https://developer.apple.com/programs/).",
      "2. Ask me to run the store build — it takes about 20 minutes.",
      "",
      "- [x] App icon",
      "- [ ] Screenshots",
      "",
      "> Google Play asks for a privacy policy link.",
      "",
      "Paste your Stripe key:",
      "",
      "```secret",
      "name: STRIPE_KEY",
      "```",
      "",
      "Upload your App Store Connect key file:",
      "",
      "```secret",
      "name: ASC_API_KEY",
      "file: true",
      "```",
    ].join("\n"));
    for (const title of ["Get the LinkedIn video", "Login page egg", "Logo candidates", "Particle hero", "QR test", "Take a lab result live", "Weekly report"]) {
      seedText("recipe-box", `.eggie/docs/${title.toLowerCase().replaceAll(" ", "-")}.md`, `# ${title}\n\nNotes for ${title.toLowerCase()}.`);
    }
    seedText("recipe-box", ".eggie/docs/home.svg",
      '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120"><rect width="240" height="120" rx="12" fill="#f3e9d2"/><text x="120" y="66" font-size="16" text-anchor="middle" font-family="sans-serif">Recipe Box</text></svg>',
      "image/svg+xml");
  }
  for (const p of projects.values()) {
    if (p.id === "recipe-box" || p.empty) continue;
    seedFile(p.id, "docker-compose.yml", 1024, hoursAgo(30));
    seedFile(p.id, "README.md", 2048, hoursAgo(30));
  }

  if (scenario === "instance-waiting-secrets") {
    const shop = projects.get("weekend-shop");
    if (shop) shop.secrets_requested = secretsOf("weekend-shop").requested.size;
  }
  if (scenario === "secrets") {
    const box = projects.get("recipe-box");
    if (box) box.secrets_requested = secretsOf("recipe-box").requested.size;
  }

  const disk = { free: scenario === "full" ? 2.1 * GB : 40 * GB, total: 64 * GB };

  interface MockUpload {
    id: string; project_id: string; path: string; size: number; offset: number;
    fingerprint: string; replace: boolean; updated_at: number; chunks: number; busyLeft: number;
  }
  const uploads = new Map<string, MockUpload>();
  const newUpload = (over: Omit<MockUpload, "id" | "updated_at" | "chunks" | "busyLeft">): MockUpload => {
    const id = Math.random().toString(16).slice(2).padEnd(32, "0").slice(0, 32);
    const up = { id, updated_at: nowSec(), chunks: 0, busyLeft: scenario === "busy" ? 2 : 0, ...over };
    uploads.set(id, up);
    return up;
  };
  if (scenario === "uploads" && projects.has("recipe-box")) {
    const media = Math.round(4.4 * GB);
    const photos = Math.round(1.2 * GB);
    newUpload({ project_id: "recipe-box", path: "data/media-library.zip", size: media, offset: Math.round(media * 0.38), fingerprint: `media-library.zip:${media}:0`, replace: false });
    newUpload({ project_id: "recipe-box", path: "data/studio-photos.zip", size: photos, offset: Math.round(photos * 0.71), fingerprint: `studio-photos.zip:${photos}:0`, replace: false });
  }
  const shown = ({ chunks: _c, busyLeft: _b, ...rest }: MockUpload) => rest;
  const noUpload = () => refuse("upload_not_found", "no such upload", 404);
  const traversal = (path: string) => path.startsWith("/") || path.split("/").includes("..");

  const WEB_APP = "https://app.eggie.io";
  const instance = (id: string, name: string, over: Partial<TargetInstance> = {}): TargetInstance => ({
    id, display_name: name, console_hostname: `${id}.eggie.io`, site_hostname: `${id}.eggie.space`, readiness: "ready",
    is_owner: true, open_console_url: `${WEB_APP}/kitchens/open?host=${id}.eggie.io`, manage_url: `${WEB_APP}/kitchens/${id}`, ...over,
  });
  const instances: TargetInstance[] =
    scenario === "push-no-instances" ? []
    : scenario === "push-instances" ? [
      instance("shop", "Shop"),
      instance("spare", "Spare"),
      instance("new", "Fresh one", { readiness: "starting" }),
      instance("broken", "Broken", { readiness: "failed" }),
      instance("lost", "Lost login", { readiness: "signed_out" }),
      instance("team", "Team box", { is_owner: false }),
      instance("odd", "Odd one", { readiness: "maintenance" }),
    ]
    : [instance("shop", "Shop"), instance("spare", "Spare")];
  const pushed = new Map<string, Record<string, PushRecord>>();
  const pushedOf = (id: string) => {
    let entry = pushed.get(id);
    if (!entry) pushed.set(id, (entry = {}));
    return entry;
  };
  let freshReadyAt = 0;
  // Spare already holds recipe-box although this computer has no record of it.
  let spareHasIt = scenario === "push-instances";

  function recordPush(target: Project, k: TargetInstance, record: Omit<PushRecord, "console_hostname">) {
    pushedOf(target.id)[k.id] = { ...record, console_hostname: k.console_hostname };
    target.push = { ...target.push, last: { instance_id: k.id, console_hostname: k.console_hostname, pushed_at: record.pushed_at } };
  }

  // `midway` starts the job 40% into sending, as if it had been running a while.
  // Only recipe-box has volumes in the mock, so only it carries data and stops while packing.
  const hasVolumes = (target: Project) => target.id === "recipe-box";

  function startPush(target: Project, k: TargetInstance, midway = false): Job {
    const id = Math.random().toString(16).slice(2, 14);
    const data = hasVolumes(target);
    const total = data ? 180 * 1024 ** 2 : 24 * 1024 ** 2;
    const local = data && target.status === "started_ok" ? ["preparing", "stopping", "packing", "starting"] : ["preparing", "packing"];
    const remote = data ? ["waiting", "unpacking", "restoring data", "completing"] : ["waiting", "unpacking", "completing"];
    const quick = scenario === "push-done-secrets";
    const stepMs = quick ? 400 : scenario === "push-running" ? 4000 : 1500;
    const job: Job = { job_id: id, kind: "push", phase: local[0], state: "running", detail: "", progress: null, result: null, started_at: nowSec(), finished_at: null };
    jobs.set(id, job);
    target.job = { id, kind: "push", phase: job.phase, started_at: job.started_at };
    const phase = (name: string) => {
      job.phase = name;
      if (target.job) target.job = { ...target.job, phase: name };
    };
    const fail = (code: string, detail: string, retryAfter: number | null = null) => {
      target.job = null;
      job.state = "failed";
      job.detail = detail;
      job.result = { code, retry_after: retryAfter };
      job.finished_at = nowSec();
    };
    const steps: (() => void)[] = [
      ...local.slice(1).map((name) => () => phase(name)),
      () => {
        if (scenario === "push-rate-limited") return fail("transfer_rate_limited", "Too many pushes. Try again in 2 minutes.", 120);
        if (k.id === "spare" && spareHasIt && target.id === "recipe-box") {
          spareHasIt = false;
          recordPush(target, k, { pushed_at: nowSec(), instance_project: target.id, urls: [], secrets_missing: 0 });
          return fail("already_on_instance", `${target.id} is already on ${k.display_name}. Confirm that it should be replaced, then push again.`);
        }
        phase("sending");
        job.progress = { done: 0, total };
      },
      ...Array.from({ length: quick ? 2 : 6 }, () => () => {
        const p = job.progress!;
        job.progress = { done: Math.min(p.total, p.done + p.total / (quick ? 2 : 6)), total: p.total };
      }),
      ...remote.map((name) => () => phase(name)),
    ];
    let step = 0;
    if (midway) {
      step = local.length;
      phase("sending");
      job.started_at = nowSec() - 42;
      target.job = { id, kind: "push", phase: "sending", started_at: job.started_at };
      job.progress = { done: 0.4 * total, total };
    }
    const tick = () => {
      if (job.state !== "running") return;
      if (step < steps.length) {
        steps[step]();
        step += 1;
        window.setTimeout(tick, stepMs);
        return;
      }
      const missing = quick ? 2 : 0;
      const urls = [`https://${target.id}.${k.site_hostname}`];
      recordPush(target, k, { pushed_at: nowSec(), instance_project: target.id, urls, secrets_missing: missing });
      target.job = null;
      job.state = "done";
      job.finished_at = nowSec();
      job.result = {
        instance_id: k.id, instance_name: k.display_name, instance_project: target.id, urls, secrets_missing: missing,
        open_secrets_url: missing > 0 ? `${k.open_console_url}&return_path=${encodeURIComponent(`/p/${target.id}/secrets`)}` : null,
        local_restart: local.includes("starting") ? "ok" : null,
      };
    };
    window.setTimeout(tick, stepMs);
    return job;
  }

  if (scenario.startsWith("push-") && projects.has("recipe-box")) {
    const box = projects.get("recipe-box")!;
    if (scenario === "push-no-account") {
      for (const p of projects.values()) p.push = { blocked: "signed_out", last: null };
    }
    if (scenario === "push-instances") {
      recordPush(box, instances[0], {
        pushed_at: nowSec() - 3 * 86_400, instance_project: "recipe-box", urls: ["https://recipe-box.shop.eggie.space"], secrets_missing: 2,
      });
    }
    if (scenario === "push-running") startPush(box, instances[0], true);
  }

  // Custom domains, a site only: shop has none, some waiting, all active, or one per problem and warning code.
  const SITE_DOMAIN = "foo.eggie.space";
  const SITE_IP = "198.51.100.7";
  const eggieHost = (id: string) => `${id}.${SITE_DOMAIN}`;
  type MockDomain = Omit<CustomAddress, "kind" | "serving">;
  const recordFor = (id: string, hostname: string): DnsRecord[] => {
    const labels = hostname.split(".");
    return labels.length <= 2
      ? [{ type: "A", name: "@", value: SITE_IP }]
      : [{ type: "CNAME", name: labels.slice(0, -2).join("."), value: eggieHost(id) }];
  };
  const isoIn = (seconds: number) => new Date((nowSec() + seconds) * 1000).toISOString();
  const mockDomain = (id: string, hostname: string, over: Partial<MockDomain> = {}): MockDomain => ({
    hostname, display: hostname, primary: false, status: "waiting_dns", problem: null, warning: null,
    dns: recordFor(id, hostname), checked_at: isoIn(-40), next_check_at: isoIn(60), ...over,
  });
  const problemDomain = (hostname: string, problem: DomainProblem, over: Partial<MockDomain> = {}) =>
    mockDomain("shop", hostname, { status: "problem", problem, ...over });
  const domains = new Map<string, MockDomain[]>();
  const domainsOf = (id: string) => {
    let rows = domains.get(id);
    if (!rows) domains.set(id, (rows = []));
    return rows;
  };
  const activeDomain = (hostname: string, primary = false, over: Partial<MockDomain> = {}) =>
    mockDomain("shop", hostname, { primary, status: "active", next_check_at: null, ...over });
  const seeded: Partial<Record<Scenario, MockDomain[]>> = {
    "domains-waiting": [mockDomain("shop", "example.com", { primary: true }), mockDomain("shop", "www.example.com")],
    "domains-active": [
      activeDomain("example.com", true),
      activeDomain("www.example.com", false, {
        warning: {
          code: "renewal_failing",
          message: "We couldn't renew the certificate for www.example.com. The current one works until 3 January.",
          next_step: "Nothing to do yet: we keep trying by ourselves.",
        },
      }),
    ],
    "domains-problem": [
      problemDomain("example.com", {
        code: "dns_elsewhere",
        message: "example.com points to another server.",
        next_step: "Change its A record to the value below, and delete any other A or AAAA record for @.",
        seen: ["203.0.113.9", "2001:db8::1"],
        expected: [SITE_IP],
      }, { primary: true }),
      problemDomain("www.example.com", {
        code: "proxied",
        message: "Cloudflare's proxy is on for www.example.com, so we can't see your server through it.",
        next_step: "In Cloudflare, switch this record to DNS only (the grey cloud).",
      }),
      problemDomain("shop.example.org", {
        code: "caa_forbids",
        message: "A CAA record on example.org doesn't allow the certificate authority we use.",
        next_step: "Add a CAA record that allows letsencrypt.org, or delete the CAA records you don't need.",
      }),
      problemDomain("store.example.net", {
        code: "dns_stopped",
        message: "store.example.net stopped pointing here, so it doesn't open this project any more.",
        next_step: "Create the record below again where you bought the domain.",
      }),
      problemDomain("xn--bcher-kva.example", {
        code: "certificate_failed",
        message: "We couldn't get a certificate for bücher.example.",
        next_step: "Nothing to do yet: we try again by ourselves within the hour.",
      }, { display: "bücher.example", next_check_at: isoIn(3600) }),
      activeDomain("example.net", false, {
        warning: {
          code: "dns_moved",
          message: "example.net no longer points here. It still opens this project for now.",
          next_step: "Change its A record back to the value below where you bought the domain.",
          seen: ["203.0.113.40"],
          expected: [SITE_IP],
        },
      }),
    ],
  };
  const reflect = (id: string) => {
    const target = projects.get(id);
    if (!target) return;
    const rows = domainsOf(id);
    target.domains = rows.map(({ hostname, display, status, primary }) => ({ hostname, display, status, primary }));
    const serving = rows.find((r) => r.primary && r.status === "active");
    const url = `https://${serving ? serving.hostname : eggieHost(id)}`;
    target.urls = [url];
    target.web = [{ url, service: "web", primary: true }];
  };
  if (scenario.startsWith("domains-")) {
    projects.set("shop", project("shop", { status: "started_ok", domain: SITE_DOMAIN }));
    domains.set("shop", seeded[scenario] ?? []);
    reflect("shop");
  }
  const addressList = (id: string): AddressList => {
    const rows = [...domainsOf(id)].sort((a, b) => Number(b.primary) - Number(a.primary));
    const redirect = rows.some((r) => r.primary && r.status === "active");
    return {
      addresses: [
        ...rows.map((r): CustomAddress => ({
          ...r, kind: "custom", serving: r.status !== "active" ? "none" : redirect && !r.primary ? "redirects" : "direct",
        })),
        { kind: "eggie", hostname: eggieHost(id), url: `https://${eggieHost(id)}`, serving: redirect ? "redirects" : "direct" },
      ],
    };
  };
  // Check now moves a waiting domain on; the certificate then arrives by itself a few seconds later.
  const advance = (id: string, row: MockDomain) => {
    row.checked_at = isoIn(0);
    if (row.status !== "waiting_dns") return;
    row.status = "issuing";
    window.setTimeout(() => {
      row.status = "active";
      row.next_check_at = null;
      reflect(id);
    }, 6000);
  };
  const checks = new Map<string, number>();
  const domainRoute = (handler: (id: string, hostname: string, request: Request) => Response | Promise<Response>) =>
    async ({ params, request }: { params: Record<string, string | readonly string[] | undefined>; request: Request }) => {
      const denied = guard();
      if (denied) return denied;
      if (!onSite) return refuse("not_found", "Not Found", 404);
      const id = String(params.id);
      if (!find(id)) return notFound(id);
      if (scenario === "domains-unavailable") {
        return refuse("domains_unavailable", "Custom domains are not available on this kitchen yet.", 503);
      }
      return handler(id, decodeURIComponent(String(params.hostname ?? "")), request);
    };
  const ownRow = (id: string, hostname: string) => domainsOf(id).find((r) => r.hostname === hostname) ?? null;
  const notAttached = () => refuse("domain_not_found", "That domain is not attached to this project.", 404);

  const guard = () => (signedIn ? null : notSignedIn());
  const find = (id: string) => projects.get(id) ?? null;

  const lifecycle = (action: "up" | "down" | "restart") =>
    http.post(`/api/projects/:id/${action}`, ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      if (target.job) return busy();
      if (action !== "down" && target.empty) return refuse(NO_COMPOSE.code, NO_COMPOSE.message, 400);
      target.start_when_ready = false;
      return HttpResponse.json({ job_id: startJob(target, action).job_id }, { status: 202 });
    });

  const upAt = Date.now() + 5000;
  const offered = scenario === "update-available" || scenario === "update-failed" || scenario === "updating";
  let runtimeUpdate = {
    installed: "0.2.0",
    available: offered ? "0.3.0" : (null as string | null),
    state: scenario === "updating" ? "running" : scenario === "update-failed" ? "failed" : "idle",
    error: scenario === "update-failed" ? "could not pull the new images" : (null as string | null),
  };

  return [
    http.post("/api/desktop-events", () => HttpResponse.json({}, { status: 202 })),
    http.get("/api/runtime/update", () => HttpResponse.json(runtimeUpdate)),
    http.post("/api/runtime/update", () => {
      if (runtimeUpdate.state === "running") return refuse("update_running", "an update is already running", 409);
      if (runtimeUpdate.available === null) return refuse("update_not_available", "there is nothing newer to install", 409);
      runtimeUpdate = { ...runtimeUpdate, state: "running", error: null };
      setTimeout(() => {
        runtimeUpdate = { installed: "0.3.0", available: null, state: "idle", error: null };
      }, 8000);
      return HttpResponse.json(runtimeUpdate);
    }),
    http.get("/api/health", () => {
      if (scenario === "down") return HttpResponse.error();
      // What nginx answers for /api while Traefik has no route to the API.
      if (scenario === "starting" && Date.now() < upAt) return HttpResponse.html("<!doctype html>");
      if (scenario === "wrong-host") return refuse("forbidden_host", "this address isn't allowed", 403);
      return HttpResponse.json({
        status: "ok",
        version: "0.2.0",
        api: scenario === "old-api" ? 2 : 1,
        site: onSite ? "foo.eggie.io" : null,
        web_app: "https://app.eggie.io",
        docker: { reachable: true, version: "29.0.0", detail: "" },
      });
    }),
    http.get("/api/instances", () => {
      if (scenario === "instances-down") {
        return refuse("cloud_unavailable", "The Eggie service can't be reached. Check the internet connection and try again.", 503);
      }
      if (scenario === "no-instances") return HttpResponse.json({ instances: [] });
      const row = (id: string, name: string, over: Record<string, unknown> = {}) => ({
        id, display_name: name, console_hostname: `${id}.eggie.io`, status: "running",
        signed_out: false, is_owner: true, current: false, ...over,
      });
      return HttpResponse.json({
        instances: [
          row("foo", "Foo", { current: onSite && scenario !== "site-signed-out" }),
          row("bar", "Bar"),
          row("team", "Team box", { is_owner: false }),
          row("new", "Fresh one", { status: "provisioning" }),
          row("broken", "Broken", { status: "failed" }),
          row("lost", "Lost login", { signed_out: true }),
        ],
      });
    }),
    http.post("/api/session", () => {
      if (scenario === "handoff-spent") {
        return refuse("handoff_invalid", "that sign-in link has already been used or has run out; open Eggie from the desktop app again", 401);
      }
      signedIn = true;
      return HttpResponse.json({ signed_in: true });
    }),
    http.get("/api/session", () => {
      if (signedIn) return HttpResponse.json({ signed_in: true });
      return scenario === "expired" ? expired() : notSignedIn();
    }),
    http.delete("/api/session", () => {
      signedIn = false;
      return HttpResponse.json({ signed_in: false });
    }),
    http.get("/api/account", () => {
      if (account.state === "pending" && pressed && approveAt === 0) approveAt = Date.now() + 6000;
      if (account.state === "pending" && approveAt !== 0 && Date.now() >= approveAt) {
        pressed = false;
        account =
          scenario === "account-denied"
            ? { state: "signed_out", error: "access_denied" }
            : { state: "signed_in", email: "ada@example.com", sync: { last_ok_at: nowSec(), last_error: null } };
      }
      return HttpResponse.json(account);
    }),
    http.post("/api/account/sign-in", () => {
      if (scenario === "account-unreachable") {
        return refuse("cloud_unavailable", "The Eggie service can't be reached. Check the internet connection and try again.", 503);
      }
      account = pendingAccount();
      approveAt = 0;
      return HttpResponse.json(account);
    }),
    http.post("/api/account/sign-out", () => {
      account = { state: "signed_out", error: null };
      return HttpResponse.json(account);
    }),
    http.post("/api/sessions/handoff", () => HttpResponse.json({ code: "mock-code", expires_in: 60 })),

    http.get("/api/agents/status", () => {
      if (scenario === "agents-connected") return HttpResponse.json({ agents: { "claude-code": { connected: true, setup: null }, codex: { connected: true, setup: "ready" } } });
      if (scenario === "handoff-new" || scenario === "handoff-github") return HttpResponse.json({ agents: { "claude-code": { connected: true, setup: null } } });
      if (scenario === "agents-installing") return HttpResponse.json({ agents: { codex: { connected: false, setup: "installing" } } });
      if (scenario === "agents-failed") return HttpResponse.json({ agents: { codex: { connected: false, setup: "failed" } } });
      return HttpResponse.json({ agents: {} });
    }),
    http.post("/api/agents/:id/setup", () => HttpResponse.json({ requested: true })),
    http.get("/api/github", () => {
      if ((github.state === "pending" || github.setup === "applying") && ghSettleAt === 0) ghSettleAt = Date.now() + 5000;
      if (ghSettleAt && Date.now() >= ghSettleAt) {
        ghSettleAt = 0;
        github =
          github.state === "connected" ? ghConnected("ready")
          : scenario === "github-denied" ? { state: "disconnected", error: "access_denied" }
          : scenario === "github-expired" ? { state: "disconnected", error: "expired_token" }
          : ghConnected("applying");
      }
      return HttpResponse.json(github);
    }),
    http.post("/api/github/connect", () => {
      github = ghPending();
      return HttpResponse.json(github);
    }),
    http.post("/api/github/disconnect", () => {
      github = { state: "disconnected", error: null };
      return HttpResponse.json(github);
    }),
    http.post("/api/github/reapply", () => {
      github = ghConnected("applying");
      return HttpResponse.json(github);
    }),
    http.get("/api/github/repos", ({ request }) => {
      const page = Number(new URL(request.url).searchParams.get("page") ?? "1");
      const names = page === 1 ? ["ada/recipe-box", "ada/garden-log", "kitchen-co/tiny-crm"] : ["ada/old-notes"];
      return HttpResponse.json({
        has_more: page === 1,
        repos: names.map((full_name, i) => {
          const base = slugify(full_name.split("/")[1] ?? "");
          let suggested = base;
          for (let n = 2; projects.has(suggested); n++) suggested = `${base}-${n}`;
          const linked = linkedRepos.get(full_name);
          return {
            full_name, private: i % 2 === 0, description: null, updated_at: nowSec() - (i + page) * 86400,
            project: linked && projects.has(linked) ? linked : null,
            name_taken: projects.has(base),
            suggested_id: base ? suggested : null,
          };
        }),
      });
    }),
    http.post("/api/github/clone", async ({ request }) => {
      const denied = guard();
      if (denied) return denied;
      const { repo, id } = (await request.json()) as { repo: string; id?: string };
      const created = makeProject(id ?? repo.split("/")[1] ?? repo);
      if (created instanceof Response) return created;
      linkedRepos.set(repo, created.id);
      const job = startJob(created, "clone");
      return HttpResponse.json({ job_id: job.job_id, id: created.id }, { status: 202 });
    }),

    http.get("/api/projects/:id/github", ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const typed = new URL(request.url).searchParams.get("name");
      return HttpResponse.json({ suggested_name: typed ? `${typed}-2` : String(params.id), existing: null });
    }),
    http.post("/api/projects/:id/github", async ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      const { name } = (await request.json()) as { name: string };
      // "taken" walks the name-taken path.
      if (name === "taken") return refuse("github_name_taken", "You already have a repository called taken on GitHub. Try taken-2.", 409);
      const job = startJob(target, "github");
      return HttpResponse.json({ job_id: job.job_id }, { status: 202 });
    }),
    http.get("/api/projects", async () => {
      if (scenario === "lost-mid-use") return expired();
      const denied = guard();
      if (denied) return denied;
      await delay(200);
      return HttpResponse.json({ projects: [...projects.values()], discovered });
    }),
    http.post("/api/projects", async ({ request }) => {
      const denied = guard();
      if (denied) return denied;
      const { id: raw, origin } = (await request.json()) as { id: string; origin?: Project["origin"] };
      const created = makeProject(raw, origin);
      return created instanceof Response ? created : HttpResponse.json(created, { status: 201 });
    }),
    http.post("/api/projects/:id/files", async ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      const body = await request.arrayBuffer();
      // Long enough to watch the bar move; the archive itself is thrown away.
      await delay(Math.min(4000, 500 + body.byteLength / 500));
      return HttpResponse.json({ id: target.id, files: [] });
    }),
    http.get("/api/projects/:id", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      return target ? HttpResponse.json(target) : notFound(String(params.id));
    }),
    http.get("/api/projects/:id/addresses", domainRoute((id) => HttpResponse.json(addressList(id)))),
    http.post("/api/projects/:id/addresses", domainRoute(async (id, _hostname, request) => {
      const raw = String(((await request.json().catch(() => ({}))) as { hostname?: unknown }).hostname ?? "");
      const hostname = raw.trim().replace(/^[a-z]+:\/\//i, "").split(/[/?#:]/)[0].replace(/\.$/, "").toLowerCase();
      if (!/^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$/.test(hostname)) {
        return refuse("invalid_domain", "That doesn't look like a domain name. Use something like example.com.", 422);
      }
      if (hostname.endsWith(".eggie.space") || hostname.endsWith(".eggie.io")) {
        return refuse("eggie_domain", "That is an Eggie address already. Add a domain you bought yourself.", 422);
      }
      if ([...domains.values()].some((rows) => rows.some((r) => r.hostname === hostname))) {
        return refuse("domain_taken", `${hostname} is already attached to a project.`, 409);
      }
      const rows = domainsOf(id);
      if (rows.length >= 5) return refuse("too_many_domains", "A project can have up to 5 domains. Remove one first.", 409);
      rows.push(mockDomain(id, hostname, { primary: rows.length === 0 }));
      reflect(id);
      const www = `www.${hostname}`;
      const suggested = hostname.split(".").length === 2 && !rows.some((r) => r.hostname === www) ? www : null;
      return HttpResponse.json({ ...addressList(id), suggested }, { status: 201 });
    })),
    http.delete("/api/projects/:id/addresses/:hostname", domainRoute((id, hostname) => {
      const rows = domainsOf(id);
      const index = rows.findIndex((r) => r.hostname === hostname);
      if (index === -1) return notAttached();
      const [gone] = rows.splice(index, 1);
      if (gone.primary && rows.length > 0) rows[0].primary = true;
      reflect(id);
      return HttpResponse.json(addressList(id));
    })),
    http.post("/api/projects/:id/addresses/:hostname/primary", domainRoute((id, hostname) => {
      if (!ownRow(id, hostname)) return notAttached();
      for (const r of domainsOf(id)) r.primary = r.hostname === hostname;
      reflect(id);
      return HttpResponse.json(addressList(id));
    })),
    http.post("/api/projects/:id/addresses/:hostname/check", domainRoute((id, hostname) => {
      const row = ownRow(id, hostname);
      if (!row) return notAttached();
      const count = (checks.get(hostname) ?? 0) + 1;
      checks.set(hostname, count);
      if (count > 3) return refuse("too_many_checks", "That's a lot of checks in a row. Wait a few minutes; we keep checking by ourselves.", 429);
      advance(id, row);
      return HttpResponse.json(addressList(id));
    })),
    http.get("/api/projects/:id/secrets", ({ params }) => {
      const target = projects.get(String(params.id));
      if (!target) return notFound(String(params.id));
      const entry = secretsOf(target.id);
      return HttpResponse.json({
        secrets: [...entry.names].sort().map(([name, updated_at]) => ({
          name, kind: entry.files.has(name) ? "file" : "text", filename: entry.files.get(name) ?? null, updated_at, unused: entry.unused.has(name),
        })),
        requested: [...entry.requested].map(([name, hint]) => ({ name, hint, kind: entry.fileRequests.has(name) ? "file" : "text" })),
        restart_needed: target.restart_needed,
      });
    }),
    http.put("/api/projects/:id/secrets/:name", async ({ params, request }) => {
      const target = projects.get(String(params.id));
      if (!target) return notFound(String(params.id));
      const name = String(params.name);
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) return refuse("secret_name_invalid", `'${name}' can't be a secret name`, 400);
      if (RESERVED.test(name)) return refuse("secret_name_reserved", `'${name}' is reserved`, 400);
      const body = (await request.json().catch(() => ({}))) as { value?: unknown; kind?: string; filename?: string };
      if (body.value === "") return refuse("secret_invalid_value", "a secret needs a value", 400);
      const entry = secretsOf(target.id);
      entry.names.set(name, nowSec());
      if (body.kind === "file" && body.filename) entry.files.set(name, body.filename);
      else entry.files.delete(name);
      entry.unused.delete(name);
      const savedKind = body.kind === "file" ? "file" : "text";
      const hadRequest = entry.requested.has(name) && entry.fileRequests.has(name) === (savedKind === "file");
      if (hadRequest) {
        entry.requested.delete(name);
        entry.fileRequests.delete(name);
      }
      target.secrets_requested = entry.requested.size;
      touched(target);
      if (hadRequest && entry.requested.size === 0 && target.start_when_ready && !target.job) {
        target.start_when_ready = false;
        startJob(target, "up");
      }
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete("/api/projects/:id/secrets/:name", ({ params }) => {
      const target = projects.get(String(params.id));
      if (!target) return notFound(String(params.id));
      const entry = secretsOf(target.id);
      const name = String(params.name);
      entry.files.delete(name);
      const hadValue = entry.names.delete(name);
      entry.unused.delete(name);
      if (!hadValue) return refuse("secret_not_found", "no such secret", 404);
      touched(target);
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete("/api/projects/:id/secret-requests/:name", ({ params }) => {
      const target = projects.get(String(params.id));
      if (!target) return notFound(String(params.id));
      const entry = secretsOf(target.id);
      const name = String(params.name);
      if (!entry.requested.delete(name)) return refuse("secret_request_not_found", "no such request", 404);
      entry.fileRequests.delete(name);
      target.secrets_requested = entry.requested.size;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/projects/:id/adopt", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const name = String(params.id);
      const index = discovered.findIndex((folder) => folder.name === name);
      if (projects.has(name)) return refuse("project_exists", `a project called ${name} already exists`, 409);
      if (index === -1) return refuse("folder_not_found", `there's no folder called ${name}`, 404);
      if (!discovered[index].adoptable) return refuse("not_adoptable", `${name} can't be adopted yet`, 409);
      discovered.splice(index, 1);
      const adopted = project(name, { first_run: true });
      projects.set(name, adopted);
      return HttpResponse.json(adopted, { status: 201 });
    }),
    http.get("/api/projects/:id/push", async ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      await delay(300);
      if (target.push.blocked === "signed_out") return refuse("not_signed_in", "Push needs an Eggie account. Sign in to use it.", 409);
      if (scenario === "push-offline") return refuse("cloud_unavailable", "The Eggie service couldn't be reached. Check the internet connection.", 503);
      if (freshReadyAt === 0) freshReadyAt = Date.now() + 12_000;
      const shown = instances.map((k) => (k.readiness === "starting" && Date.now() >= freshReadyAt ? { ...k, readiness: "ready" } : k));
      return HttpResponse.json({
        instances: shown,
        create_instance_url: `${WEB_APP}/kitchens/new`,
        pushed: pushedOf(target.id),
        floating: hasVolumes(target) ? [{ service: "db", image: "postgres:latest" }] : [],
        stops: hasVolumes(target) && target.status === "started_ok",
      });
    }),
    http.post("/api/projects/:id/push", async ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      if (target.job) return busy();
      const body = (await request.json()) as { instance_id: string; replace: boolean };
      const k = instances.find((each) => each.id === body.instance_id);
      if (!k) return refuse("instance_not_found", "That kitchen is gone.", 404);
      if (pushedOf(target.id)[k.id] && !body.replace) {
        return refuse("already_on_instance", `${target.id} is already on that kitchen. Confirm that its files and data there should be replaced.`, 409);
      }
      return HttpResponse.json({ job_id: startPush(target, k).job_id }, { status: 202 });
    }),
    http.post("/api/projects/:id/start-when-ready", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      if (target.job) return busy();
      if (target.secrets_requested === 0) return HttpResponse.json({ job_id: startJob(target, "up").job_id }, { status: 202 });
      target.start_when_ready = true;
      return HttpResponse.json({ waiting: target.secrets_requested });
    }),
    lifecycle("up"),
    lifecycle("down"),
    lifecycle("restart"),
    http.get("/api/jobs/:id", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const job = jobs.get(String(params.id));
      return job ? HttpResponse.json(job) : refuse("job_not_found", "no such job", 404);
    }),
    http.get("/api/projects/:id/logs", async ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      await delay(300);
      if (target.empty) return refuse("logs_unavailable", "there are no logs for this project yet", 409);
      const text = target.id === "photo-sorter" ? LOGS : `${target.id}_web  ready\n`;
      return new HttpResponse(text, { headers: { "Content-Type": "text/plain; charset=utf-8" } });
    }),
    http.get("/api/projects/:id/delete-preview", async ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      await delay(400);
      if (target.empty) return HttpResponse.json({ files: 0, bytes: 0, containers: [], volumes: [] });
      return HttpResponse.json({
        files: 412,
        bytes: 38 * 1024 * 1024,
        containers: [`${target.id}-web-1`, `${target.id}-db-1`],
        volumes: [`${target.id}_db-data`],
      });
    }),
    http.delete("/api/projects/:id", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = find(String(params.id));
      if (!target) return notFound(String(params.id));
      if (target.job) return busy();
      projects.delete(target.id);
      trees.delete(target.id);
      for (const u of [...uploads.values()]) if (u.project_id === target.id) uploads.delete(u.id);
      // photo-sorter shows the "may still be running" outcome.
      const stopped = target.id !== "photo-sorter";
      return HttpResponse.json({ id: target.id, stopped, detail: stopped ? "" : "a container didn't stop in time" });
    }),
    http.post("/api/projects/:id/public", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = projects.get(String(params.id));
      if (!target) return notFound(String(params.id));
      if (scenario === "public-unavailable")
        return refuse("not_registered", "This project isn't linked to your account yet. Try again in a minute.", 409);
      target.public = { state: "enabling" };
      window.setTimeout(() => {
        target.public =
          scenario === "public-active-elsewhere"
            ? { state: "failed", reason: { code: "public_url_active", message: "One is already on for another project or computer. Turn it off there first." } }
            : { state: "on", urls: target.web.map((w, i) => ({ url: i === 0 ? "https://k3x9m2p7qa.eggie.io" : `https://${w.service.toLowerCase().replace(/[_.]/g, "-")}--k3x9m2p7qa.eggie.io`, service: w.service, local_url: w.url })), expires_at: nowSec() + 60 * 60 };
      }, 2000);
      return HttpResponse.json(target.public, { status: 202 });
    }),
    http.delete("/api/projects/:id/public", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const target = projects.get(String(params.id));
      if (!target) return notFound(String(params.id));
      target.public = { state: "off", note: null };
      return HttpResponse.json(target.public);
    }),
    http.get("/api/connect", () => {
      const denied = guard();
      if (denied) return denied;
      if (onSite) return HttpResponse.json({ vm: "site", ssh: { host: "foo.eggie.io", port: 22, user: "ada", key_file: null } });
      return HttpResponse.json({ vm: "lima", ssh: { host: "127.0.0.1", port: 39022, user: "ada", key_file: "~/.lima/_config/user" } });
    }),
    http.get("/api/local-address", () => {
      const denied = guard();
      if (denied) return denied;
      if (onSite) return refuse("not_found", "Not Found", 404);
      return HttpResponse.json({ mode: "auto", in_use: scenario === "no-dns" ? "localhost" : "dns" });
    }),
    http.get("/api/disk", () => {
      const denied = guard();
      if (denied) return denied;
      return HttpResponse.json({ free_bytes: disk.free, total_bytes: disk.total });
    }),
    http.get("/api/projects/:id/files", async ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const id = String(params.id);
      if (!find(id)) return notFound(id);
      const dir = joinPath(new URL(request.url).searchParams.get("dir") ?? "");
      await delay(250);
      if (scenario === "locked" && dir === "data") {
        return refuse("permission_denied", "Eggie can't look inside that folder; a program in the project owns it.", 409);
      }
      const t = tree(id);
      if (dir !== "" && t.get(dir)?.kind !== "folder") return refuse("folder_not_found", `no folder '${dir}' in project '${id}'`, 404);
      const entries = [...t.entries()]
        .filter(([path]) => parentOf(path) === dir)
        .map(([path, node]) => ({
          name: baseName(path),
          kind: node.kind,
          size: node.kind === "file" ? node.size : null,
          items: node.kind === "folder" ? [...t.keys()].filter((p) => parentOf(p) === path).length : null,
          modified: node.modified,
        }))
        .sort((a, b) => (a.kind === b.kind ? a.name.toLowerCase().localeCompare(b.name.toLowerCase()) : a.kind === "folder" ? -1 : 1));
      return HttpResponse.json({ dir, entries });
    }),
    http.get("/api/projects/:id/files/*", ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const id = String(params.id);
      if (!find(id)) return notFound(id);
      const path = decodeURIComponent(new URL(request.url).pathname.split("/files/")[1] ?? "");
      if (tree(id).get(path)?.kind !== "file") return refuse("file_not_found", `no file '${path}' in project '${id}'`, 404);
      const seeded = contents.get(`${id}/${path}`);
      if (seeded) return new HttpResponse(seeded.body, { headers: { "Content-Type": seeded.type } });
      return new HttpResponse(`mock contents of ${path}\n`, {
        headers: { "Content-Type": "application/octet-stream", "Content-Disposition": `attachment; filename="${baseName(path)}"` },
      });
    }),
    http.get("/api/projects/:id/uploads", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const id = String(params.id);
      if (!find(id)) return notFound(id);
      return HttpResponse.json({ uploads: [...uploads.values()].filter((u) => u.project_id === id).map(shown) });
    }),
    http.post("/api/projects/:id/uploads", async ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const id = String(params.id);
      if (!find(id)) return notFound(id);
      const body = (await request.json()) as { path: string; size: number; fingerprint?: string; replace?: boolean };
      if (traversal(body.path)) return refuse("path_traversal", `'${body.path}' escapes the project directory`, 400);
      const existing = tree(id).get(joinPath(body.path));
      if (existing?.kind === "folder") return refuse("path_is_folder", `'${body.path}' is a folder in the project`, 409);
      if (existing && !body.replace) return refuse("file_exists", `'${body.path}' is already in the project`, 409);
      if (body.size + GB > disk.free) {
        return HttpResponse.json({ error: { code: "not_enough_space", message: "this file is bigger than the room Eggie has left", free_bytes: disk.free } }, { status: 507 });
      }
      if (body.size === 0) {
        put(id, joinPath(body.path), { kind: "file", size: 0, modified: nowSec() });
        return HttpResponse.json({ upload_id: "0".repeat(32), offset: 0, size: 0, done: true }, { status: 201 });
      }
      const up = newUpload({ project_id: id, path: joinPath(body.path), size: body.size, offset: 0, fingerprint: body.fingerprint ?? "", replace: body.replace ?? false });
      return HttpResponse.json({ upload_id: up.id, offset: 0, size: up.size, chunk_size: 8 * 1024 * 1024, done: false }, { status: 201 });
    }),
    http.get("/api/uploads/:uploadId", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      const up = uploads.get(String(params.uploadId));
      return up ? HttpResponse.json(shown(up)) : noUpload();
    }),
    http.patch("/api/uploads/:uploadId", async ({ params, request }) => {
      const denied = guard();
      if (denied) return denied;
      const up = uploads.get(String(params.uploadId));
      if (!up) return noUpload();
      const offset = Number(request.headers.get("Upload-Offset"));
      // Only the length is kept; the bytes are dropped on the floor.
      const length = (await request.arrayBuffer()).byteLength;
      await delay(350);
      if (offset !== up.offset) {
        return HttpResponse.json({ error: { code: "offset_mismatch", message: "the upload is at a different offset", offset: up.offset } }, { status: 409 });
      }
      up.chunks += 1;
      if (scenario === "fills-up" && up.size > 20 * 1024 ** 2 && up.chunks === 3 && disk.free > 0) {
        disk.free = 0;
        // One-shot: the next /disk read reports room again, as if the user freed some.
        window.setTimeout(() => { disk.free = 40 * GB; }, 0);
        return HttpResponse.json({ error: { code: "disk_full", message: "Eggie ran out of room", offset: up.offset } }, { status: 507 });
      }
      up.offset += length;
      up.updated_at = nowSec();
      if (up.offset < up.size) return HttpResponse.json({ upload_id: up.id, offset: up.offset, size: up.size, done: false });
      if (up.busyLeft > 0) {
        up.busyLeft -= 1;
        return busy();
      }
      if (!find(up.project_id)) {
        uploads.delete(up.id);
        return notFound(up.project_id);
      }
      put(up.project_id, up.path, { kind: "file", size: up.size, modified: nowSec() });
      uploads.delete(up.id);
      return HttpResponse.json({ upload_id: up.id, offset: up.size, size: up.size, done: true });
    }),
    http.delete("/api/uploads/:uploadId", ({ params }) => {
      const denied = guard();
      if (denied) return denied;
      if (!uploads.delete(String(params.uploadId))) return noUpload();
      return HttpResponse.json({ upload_id: String(params.uploadId), cancelled: true });
    }),
  ];
}
