import { useEffect, useState } from "react";
import { ApiError } from "../api";

/** Seconds left until a rate-limited request may be retried. */
export function useRetryCountdown(error: ApiError | null): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const wait = error?.retryAfter ?? 0;
    const end = Date.now() + wait * 1000;
    setSeconds(wait);
    if (!wait) return;
    const timer = setInterval(() => {
      const left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
      setSeconds(left);
      if (left === 0) clearInterval(timer);
    }, 500);
    return () => clearInterval(timer);
  }, [error]);
  return seconds;
}

function formatWait(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
}

export function ErrorNotice({ error, onRetry }: { error: ApiError | null; onRetry?: () => void }) {
  const wait = useRetryCountdown(error);
  if (!error) return null;
  return (
    <div className="notice notice-error" role="alert">
      <div>
        <p>{error.message}</p>
        {error.retryAfter !== null && (
          // Not announced: a screen reader would otherwise read every tick.
          <p className="notice-detail" aria-live="off">
            {wait > 0 ? `You can try again in ${formatWait(wait)}.` : "You can try again now."}
          </p>
        )}
      </div>
      {onRetry && (
        <button type="button" className="button button-small" onClick={onRetry} disabled={wait > 0}>
          Try again
        </button>
      )}
    </div>
  );
}
