import { useEffect, useState, type ReactNode } from "react";
import { Button, Modal } from "@eggie/ui";
import { useGitHub } from "../../github/github";
import { githubView } from "../../github/view";
import { useJob } from "../../projects/queries";
import { useConnectSteps } from "./ConnectSteps";
import { Cloning, RepoPicker, useRepoPick, type Started } from "./RepoPicker";
import s from "./GitHubModal.module.css";

export function GitHubModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const status = useGitHub();
  const steps = useConnectSteps();
  // Held here rather than in RepoPicker so a failed clone's "Pick another" can sit in the footer.
  const [started, setStarted] = useState<Started | null>(null);
  const job = useJob(started?.job_id ?? null).data;
  const pick = useRepoPick(setStarted);

  const view = status.data ? githubView(status.data) : null;
  // A clone is forgotten with the dialog or the connection it ran under.
  if (started && (!open || view?.kind !== "ready")) setStarted(null);
  const picking = open && view?.kind === "ready";
  useEffect(() => {
    if (!picking) pick.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picking]);

  let body: ReactNode;
  let footer: ReactNode;
  if (!view) {
    body = <p>{status.isError ? status.error.message : "Checking GitHub…"}</p>;
  } else if (view.kind !== "ready") {
    ({ body, footer } = steps(view, "Connect once and your coding agent can pull and push your GitHub repositories.")!);
  } else if (started) {
    body = <Cloning key={started.job_id} id={started.id} job={job} onDone={onClose} />;
    if (job?.state === "failed") footer = <Button onClick={() => setStarted(null)}>Pick another</Button>;
  } else {
    body = <RepoPicker login={view.login} pick={pick} onDone={onClose} />;
    footer = (
      <>
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button variant="primary" icon="download" disabled={!pick.selected || pick.clone.isPending} {...pick.bringIn}>
          Bring it in
        </Button>
      </>
    );
  }

  // Rendered only while open: with it always mounted (from ProjectList and
  // the account menu), an always-rendered RepoPicker would poll GitHub and
  // keep its clone state alive even with the dialog closed.
  return (
    <Modal open={open} onClose={onClose} title="Bring in from GitHub" footer={open ? footer : undefined}>
      <div className={s.body}>{open && body}</div>
    </Modal>
  );
}
