import { useEffect } from "react";
import { Egg } from "@eggie/ui";
import { StatusScreen } from "./StatusScreen";
import s from "./StatusScreen.module.css";

const RETRY_MS = 1000;

export function Starting({ onRetry }: { onRetry: () => void }) {
  useEffect(() => {
    const timer = window.setInterval(onRetry, RETRY_MS);
    return () => window.clearInterval(timer);
  }, [onRetry]);

  return (
    <StatusScreen tone="yolk" art={<Egg size={96} bob />} title="Starting Eggie…" actions={null}>
      <p className={s.lead} role="status">
        This usually takes a few seconds. Your projects open here by themselves.
      </p>
    </StatusScreen>
  );
}
