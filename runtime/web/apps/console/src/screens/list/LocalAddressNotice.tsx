import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button, Notice } from "@eggie/ui";
import { api } from "../../api/client";
import { openExternal } from "../../desktop/desktop";
import { type LocalAddress, showsNotice } from "../../projects/localAddress";
import { useSite } from "../../site/SiteContext";
import s from "./ProjectList.module.css";

const HELP = "https://eggie.io/docs/troubleshooting#the-address-doesnt-open";
const KEY = "eggie.noDnsNotice";

// Storage can be blocked; the notice then comes back on the next visit.
function wasDismissed(): boolean {
  try {
    return window.localStorage.getItem(KEY) !== null;
  } catch {
    return false;
  }
}

export function LocalAddressNotice() {
  const site = useSite();
  const [dismissed, setDismissed] = useState(wasDismissed);
  const { data } = useQuery({
    queryKey: ["local-address"],
    enabled: site === null && !dismissed,
    queryFn: () => api.get<LocalAddress>("/api/local-address"),
    refetchInterval: 15_000,
    retry: false,
  });
  if (!showsNotice(data, dismissed)) return null;

  const dismiss = () => {
    setDismissed(true);
    try {
      window.localStorage.setItem(KEY, "1");
    } catch {
      // Gone for this visit only.
    }
  };

  return (
    <Notice>
      <p className={s.noticeText}>
        Your network blocks Eggie's usual project addresses, so projects open at .localhost instead. You may need to
        sign in to them again.{" "}
        <a href={HELP} onClick={(e) => { e.preventDefault(); openExternal(HELP); }}>Why this happens</a>
      </p>
      <Button size="sm" onClick={dismiss}>Got it</Button>
    </Notice>
  );
}
