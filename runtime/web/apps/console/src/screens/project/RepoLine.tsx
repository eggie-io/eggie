import { useState } from "react";
import { Button, Notice } from "@eggie/ui";
import { repoLine } from "../../github/publish";
import { useJob } from "../../projects/queries";
import type { Project } from "../../projects/types";
import { PutOnGitHubModal } from "../github/PutOnGitHubModal";
import { RepoBadge } from "../github/RepoBadge";
import s from "./ProjectPage.module.css";

export function RepoLine({ project }: { project: Project }) {
  const [open, setOpen] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(jobId).data ?? null;
  const line = repoLine(project, job);
  if (line === null) return null;

  let shown;
  switch (line.kind) {
    case "badge":
      shown = <RepoBadge repo={line.repo} />;
      break;
    case "working":
      shown = <Button variant="ghost" size="sm" icon="github" className={s.repoButton} disabled>{line.label}</Button>;
      break;
    case "button":
      shown = <Button variant="ghost" size="sm" icon="github" className={s.repoButton} onClick={() => setOpen(true)}>Put on GitHub</Button>;
      break;
    case "failed":
      shown = (
        <Notice tone="danger" className={s.repoNotice}>
          {line.message}{" "}
          <Button variant="ghost" size="sm" icon="refresh" onClick={() => setOpen(true)}>Try again</Button>
        </Notice>
      );
      break;
  }
  return (
    <div className={s.repoLine}>
      {shown}
      <PutOnGitHubModal projectId={project.id} open={open} onClose={() => setOpen(false)} onStarted={setJobId} />
    </div>
  );
}
