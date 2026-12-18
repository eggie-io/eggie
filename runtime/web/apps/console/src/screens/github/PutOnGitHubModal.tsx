import { useEffect, useId, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button, Modal, Notice, TextField } from "@eggie/ui";
import { ApiError } from "../../api/client";
import { invalidateGitHub, useGitHub, useGitHubName, usePutOnGitHub } from "../../github/github";
import { githubView } from "../../github/view";
import { useConnectSteps } from "./ConnectSteps";
import s from "./GitHubModal.module.css";

export function PutOnGitHubModal({ projectId, open, onClose, onStarted }: {
  projectId: string;
  open: boolean;
  onClose: () => void;
  onStarted: (jobId: string) => void;
}) {
  const status = useGitHub();
  const steps = useConnectSteps();
  const put = usePutOnGitHub(projectId);
  const form = useId();
  const view = status.data ? githubView(status.data) : null;
  const ready = open && view?.kind === "ready";
  // A taken name asks again from the typed name, so the suggestion follows it.
  const [basis, setBasis] = useState<string | null>(null);
  const suggestion = useGitHubName(projectId, basis, ready);
  const client = useQueryClient();
  const lost = suggestion.error instanceof ApiError && ["github_reconnect", "github_not_connected"].includes(suggestion.error.code);
  // The API has already marked the connection; refetch so the connect steps show.
  useEffect(() => {
    if (lost) void invalidateGitHub(client);
  }, [lost, client]);
  const existing = suggestion.data?.existing ?? null;
  // null until the user types: the field then follows the latest suggestion.
  const [typed, setTyped] = useState<string | null>(null);
  const name = typed ?? suggestion.data?.suggested_name ?? null;

  useEffect(() => {
    if (!open) {
      setBasis(null);
      setTyped(null);
      put.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const submit = () => {
    if (!name) return;
    put.mutate(name.trim(), {
      onSuccess: ({ job_id }) => {
        onStarted(job_id);
        onClose();
      },
      onError: (error) => {
        if (error instanceof ApiError && error.code === "github_name_taken") {
          setBasis(name.trim());
          setTyped(null);
        }
      },
    });
  };

  let body: ReactNode;
  let footer: ReactNode;
  if (!view) {
    body = <p>{status.isError ? status.error.message : "Checking GitHub…"}</p>;
  } else if (view.kind !== "ready") {
    ({ body, footer } = steps(view, "Connect your GitHub account first. Then Eggie carries on from here.")!);
  } else {
    body = (
      <form
        id={form}
        className={s.body}
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        {existing ? (
          <p>This project already points at <strong>{existing}</strong>. Eggie uploads it there.</p>
        ) : (
          <p>Eggie makes a private repository on your GitHub and uploads this project to it.</p>
        )}
        {suggestion.isError ? (
          <Notice tone="danger">{suggestion.error.message}</Notice>
        ) : existing ? null : (
          <TextField
            label="Repository name"
            value={name ?? ""}
            onChange={setTyped}
            placeholder={name === null ? "Finding a free name…" : undefined}
            hint={`github.com/${view.login}/${name ?? ""}`}
            autoFocus
          />
        )}
        {put.error && <Notice tone="danger">{put.error.message}</Notice>}
      </form>
    );
    footer = (
      <>
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button variant="primary" icon="github" type="submit" form={form} disabled={!name?.trim() || put.isPending}>
          Put on GitHub
        </Button>
      </>
    );
  }

  return (
    <Modal open={open} onClose={onClose} title="Put on GitHub" footer={open ? footer : undefined}>
      <div className={s.body}>{open && body}</div>
    </Modal>
  );
}
