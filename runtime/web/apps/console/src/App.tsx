import { useCallback, useEffect, useRef, useState } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { createQueryClient } from "./api/queryClient";
import { createBoot, type BootResult } from "./boot/boot";
import { AgentGuide } from "./screens/agents/AgentGuide";
import { AgentPicker } from "./screens/agents/AgentPicker";
import { Kit } from "./screens/Kit";
import { DocsPage } from "./screens/docs/DocsPage";
import { FilesPage } from "./screens/files/FilesPage";
import { SecretsPage } from "./screens/secrets/SecretsPage";
import { NeedsUpdate } from "./screens/NeedsUpdate";
import { NotAnswering } from "./screens/NotAnswering";
import { ProjectList } from "./screens/list/ProjectList";
import { AnalyzePage } from "./screens/project/AnalyzePage";
import { DomainPage } from "./screens/project/DomainPage";
import { ProjectLayout } from "./screens/project/ProjectLayout";
import { ProjectPage } from "./screens/project/ProjectPage";
import { SignIn } from "./screens/account/SignIn";
import { SignedOut } from "./screens/SignedOut";
import { Starting } from "./screens/Starting";
import { WrongHost } from "./screens/WrongHost";
import { DesktopHome } from "./desktop/DesktopContext";
import { AccountMenu } from "./shell/AccountMenu";
import { UpdateButton } from "./shell/UpdateButton";
import { Shell } from "./shell/Shell";
import { Tabs } from "./shell/Tabs";
import { OnboardingProvider, Progress, useOnboarding } from "./screens/onboarding/Onboarding";
import { isLocalHost, nextSite, nextWebApp, SiteContext, useSite, WebAppContext } from "./site/SiteContext";
import { QueueProvider } from "./uploads/QueueProvider";

export function App({
  handoff,
  home = null,
}: {
  handoff: string | null;
  home?: string | null;
}) {
  return (
    <DesktopHome.Provider value={home}>
      <Screens handoff={handoff} />
    </DesktopHome.Provider>
  );
}

function Screens({ handoff }: { handoff: string | null }) {
  const [result, setResult] = useState<BootResult | null>(null);
  // A local address starts as null so localhost doesn't shift layout while
  // health is pending.
  const [site, setSite] = useState<string | null | undefined>(
    isLocalHost(window.location.hostname) ? null : undefined,
  );
  const [webApp, setWebApp] = useState<string | null | undefined>(undefined);
  const [boot] = useState(() => createBoot({ fetch: (input, init) => fetch(input, init), handoff }));
  const running = useRef(false);

  const run = useCallback(async () => {
    // The handoff code is single-use, and StrictMode runs this effect twice in
    // development.
    if (running.current) return;
    running.current = true;
    try {
      const next = await boot();
      // Once, before BrowserRouter mounts: a render-time replace would undo later navigation.
      if (next.kind === "signedIn" && next.landing !== null) {
        window.history.replaceState(null, "", next.landing);
      }
      setSite((prev) => nextSite(prev, next));
      setWebApp((prev) => nextWebApp(prev, next));
      setResult(next);
    } finally {
      running.current = false;
    }
  }, [boot]);

  useEffect(() => {
    void run();
  }, [run]);

  const [queryClient] = useState(() =>
    createQueryClient((reason) => setResult({ kind: "signedOut", reason })),
  );

  const needAccount = useCallback(() => setResult({ kind: "needsAccount" }), []);

  return (
    <SiteContext.Provider value={site}>
      <WebAppContext.Provider value={webApp}>{screen()}</WebAppContext.Provider>
    </SiteContext.Provider>
  );

  function screen() {
    if (result === null) return <Shell />;
    return renderResult(result);
  }

  function renderResult(result: BootResult) {
    switch (result.kind) {
      case "signedIn":
        return (
          <QueryClientProvider client={queryClient}>
            <QueueProvider onSessionLost={(reason) => setResult({ kind: "signedOut", reason })}>
              <BrowserRouter>
                <OnboardingProvider>
                  <Console onSignedOut={needAccount} />
                </OnboardingProvider>
              </BrowserRouter>
            </QueueProvider>
          </QueryClientProvider>
        );
      case "needsAccount":
        return <SignIn onSignedIn={run} onSessionLost={(reason) => setResult({ kind: "signedOut", reason })} />;
      case "signedOut":
        return <SignedOut reason={result.reason} onRetry={run} />;
      case "needsUpdate":
        return <NeedsUpdate apiVersion={result.apiVersion} onRetry={run} />;
      case "starting":
        return <Starting onRetry={run} />;
      case "notAnswering":
        return <NotAnswering onRetry={run} />;
      case "wrongHost":
        return <WrongHost onRetry={run} />;
    }
  }
}

function Console({ onSignedOut }: { onSignedOut: () => void }) {
  const { phase } = useOnboarding();
  // The desktop app has its own agent picker; the guides are for browsers on a cloud kitchen.
  const onSite = typeof useSite() === "string";
  const welcome = phase === "onboarding";
  return (
    <Shell
      signedIn
      nav={welcome ? <Progress /> : <Tabs />}
      trailing={
        <>
          <UpdateButton />
          <AccountMenu onSignedOut={onSignedOut} />
        </>
      }
    >
      {phase === "deciding" ? null : welcome ? (
        <Routes>
          <Route path="/welcome" element={<AgentPicker base="/welcome" />} />
          <Route path="/welcome/:id" element={<AgentGuide base="/welcome" />} />
          <Route path="*" element={<Navigate to="/welcome" replace />} />
        </Routes>
      ) : (
        <Routes>
          <Route path="/" element={<ProjectList />} />
          <Route path="/p/:id" element={<ProjectLayout />}>
            <Route index element={<ProjectPage />} />
            <Route path="analyze" element={<AnalyzePage />} />
            <Route path="files/*" element={<FilesPage />} />
            <Route path="secrets" element={<SecretsPage />} />
            <Route path="domain" element={<DomainPage />} />
            <Route path="docs" element={<DocsPage />} />
            <Route path="docs/:page" element={<DocsPage />} />
          </Route>
          {onSite && <Route path="/agents" element={<AgentPicker base="/agents" />} />}
          {onSite && <Route path="/agents/:id" element={<AgentGuide base="/agents" />} />}
          <Route path="/kit" element={<Kit />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      )}
    </Shell>
  );
}
