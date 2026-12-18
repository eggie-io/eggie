import type { Job, Project } from "../projects/types";

export type RepoLine =
  | { kind: "badge"; repo: string }
  | { kind: "button" }
  | { kind: "working"; label: string }
  | { kind: "failed"; message: string };

const PHASES: Record<string, string> = {
  preparing: "Getting it ready…",
  creating: "Making the repository…",
  uploading: "Uploading…",
};

export const repoUrl = (repo: string) => `https://github.com/${repo}`;

// `last` is the attempt started from this page; its message outlives the job on the project.
export function repoLine(project: Pick<Project, "repo" | "remote_elsewhere" | "job">, last: Job | null): RepoLine | null {
  if (project.repo) return { kind: "badge", repo: project.repo };
  if (project.remote_elsewhere) return null;
  if (project.job?.kind === "github") return { kind: "working", label: PHASES[project.job.phase] ?? "Putting it on GitHub…" };
  if (last?.state === "failed") return { kind: "failed", message: last.detail };
  return { kind: "button" };
}
