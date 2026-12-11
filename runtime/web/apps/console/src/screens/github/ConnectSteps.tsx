import { useState, type ReactNode } from "react";
import { Button, Notice } from "@eggie/ui";
import { openExternal } from "../../desktop/desktop";
import { DEVICE_URL, useConnectGitHub, useReapplyGitHub } from "../../github/github";
import type { GitHubView } from "../../github/view";
import { useNow } from "../../projects/useNow";
import s from "./GitHubModal.module.css";

export type Steps = { body: ReactNode; footer?: ReactNode };

// Every GitHub state short of "ready", shared by the dialogs that need a connection first.
export function useConnectSteps() {
  const connect = useConnectGitHub();
  const reapply = useReapplyGitHub();
  // Opened inside the click so no popup blocker trips; the URL never varies.
  const start = () => {
    openExternal(DEVICE_URL);
    connect.mutate();
  };

  return (view: GitHubView, intro: string): Steps | null => {
    switch (view.kind) {
      case "ready":
        return null;
      case "connect":
        return {
          body: (
            <>
              {view.problem && <Notice tone="danger">{view.problem}</Notice>}
              <p>{intro}</p>
              {connect.error && <Notice tone="danger">{connect.error.message}</Notice>}
            </>
          ),
          footer: <Button variant="primary" icon="branch" onClick={start} disabled={connect.isPending}>{view.action}</Button>,
        };
      case "code":
        return {
          body: <Code code={view.code} expiresAt={view.expiresAt} />,
          footer: (
            <>
              <Button variant="ghost" iconRight="external" onClick={() => openExternal(DEVICE_URL)}>Open GitHub again</Button>
              <CopyCode key={view.code} code={view.code} />
            </>
          ),
        };
      case "applying":
        return { body: <p>Connected as @{view.login}. Setting up GitHub inside Eggie…</p> };
      case "setupFailed":
        return {
          body: <Notice tone="danger">{view.message}</Notice>,
          footer: view.canRetry
            ? <Button icon="refresh" onClick={() => reapply.mutate()} disabled={reapply.isPending}>Try again</Button>
            : undefined,
        };
      case "reconnect":
        return {
          body: <p>GitHub stopped accepting Eggie's access for @{view.login}.</p>,
          footer: <Button variant="primary" icon="branch" onClick={start} disabled={connect.isPending}>Reconnect GitHub</Button>,
        };
    }
  };
}

function Code({ code, expiresAt }: { code: string; expiresAt: number }) {
  const now = useNow(1000);
  const left = Math.max(0, Math.round(expiresAt - now / 1000));
  return (
    <>
      <p>On the GitHub page that just opened, enter this code and click Authorize:</p>
      <p className={s.code}>{code}</p>
      <p>
        {left > 0 ? `This code works for ${Math.ceil(left / 60)} more minute${left > 60 ? "s" : ""}.` : "This code has run out."}
      </p>
    </>
  );
}

function CopyCode({ code }: { code: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      variant="primary"
      icon={copied ? "check" : "copy"}
      onClick={() => void navigator.clipboard.writeText(code).then(() => setCopied(true))}
    >
      {copied ? "Copied" : "Copy code"}
    </Button>
  );
}
