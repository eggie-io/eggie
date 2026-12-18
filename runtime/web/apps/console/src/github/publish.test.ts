import { describe, expect, it } from "vitest";
import type { Job, Project } from "../projects/types";
import { repoLine, repoUrl } from "./publish";

const base = { repo: null, remote_elsewhere: false, job: null } satisfies Partial<Project>;
const finished = (state: Job["state"], detail = ""): Job => ({
  job_id: "j1", kind: "github", phase: "uploading", state, detail, result: null, started_at: 1, finished_at: 2,
});

describe("repoLine", () => {
  it("shows the badge once the project is on GitHub, whatever the last job did", () => {
    expect(repoLine({ ...base, repo: "ada/shop" }, finished("failed", "x"))).toEqual({ kind: "badge", repo: "ada/shop" });
  });

  it("offers nothing for a project connected somewhere other than GitHub", () => {
    expect(repoLine({ ...base, remote_elsewhere: true }, null)).toBeNull();
  });

  it("shows the running job's phase while Eggie uploads", () => {
    const job = { id: "j1", kind: "github" as const, phase: "creating", started_at: 1 };
    expect(repoLine({ ...base, job }, null)).toEqual({ kind: "working", label: "Making the repository…" });
  });

  it("is not busy while a different job runs", () => {
    const job = { id: "j1", kind: "up" as const, phase: "starting", started_at: 1 };
    expect(repoLine({ ...base, job }, null)).toEqual({ kind: "button" });
  });

  it("shows the API's message after a failed attempt, and the button otherwise", () => {
    expect(repoLine(base, finished("failed", "GitHub can't be reached."))).toEqual({ kind: "failed", message: "GitHub can't be reached." });
    expect(repoLine(base, finished("done"))).toEqual({ kind: "button" });
    expect(repoLine(base, null)).toEqual({ kind: "button" });
  });
});

it("links the repository on GitHub", () => {
  expect(repoUrl("ada/shop")).toBe("https://github.com/ada/shop");
});
