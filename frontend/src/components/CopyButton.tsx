import { useEffect, useState } from "react";

export function CopyButton({ text, primary = false }: { text: string; primary?: boolean }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed"); // Clipboard access needs HTTPS or localhost
    }
  }

  return (
    <button
      type="button"
      className={`button button-small copy-button ${primary ? "button-primary" : ""}`}
      onClick={copy}
      aria-label={state === "idle" ? `Copy ${text}` : undefined}
    >
      <span aria-live="polite">
        {{ idle: "Copy", copied: "Copied", failed: "Can't copy" }[state]}
      </span>
    </button>
  );
}
