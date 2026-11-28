import { useEffect, useRef } from "react";

type LandingPageProps = {
  onOpenWorkspace: () => void;
  onStartAnalysis: () => void;
};

type LandingActionMessage = {
  type: "fieldnotes:landing-action";
  action: "workspace" | "start";
};

/**
 * Hosts the adapted 8B landing page as an isolated document so its original
 * layout, GSAP scenes, scroll choreography, and template styles remain intact.
 */
export function LandingPage({ onOpenWorkspace, onStartAnalysis }: LandingPageProps) {
  const frameRef = useRef<HTMLIFrameElement>(null);

  useEffect(() => {
    const handleMessage = (event: MessageEvent<LandingActionMessage>) => {
      if (event.origin !== window.location.origin) return;
      if (event.source !== frameRef.current?.contentWindow) return;
      if (event.data?.type !== "fieldnotes:landing-action") return;

      if (event.data.action === "workspace") onOpenWorkspace();
      if (event.data.action === "start") onStartAnalysis();
    };

    window.addEventListener("message", handleMessage);
    return () => window.removeEventListener("message", handleMessage);
  }, [onOpenWorkspace, onStartAnalysis]);

  return (
    <main className="landing-frame-host">
      <iframe
        ref={frameRef}
        className="landing-frame"
        src="/fieldnotes-landing.html"
        title="Fieldnotes — news analysis assistant"
      />
    </main>
  );
}
