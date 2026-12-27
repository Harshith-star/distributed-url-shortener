import { useEffect, useRef, useState } from "react";
import { api, ApiError, type ShortUrl } from "../api";
import { displayUrl } from "../format";
import { ErrorNotice } from "./ErrorNotice";

interface Props {
  url: ShortUrl;
  onClose: () => void;
  onDeleted: () => void;
}

export function DeleteDialog({ url, onClose, onDeleted }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => dialog.current?.showModal(), []);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await api.deleteUrl(url.slug);
      onDeleted();
    } catch (cause) {
      setError(cause as ApiError);
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="delete-heading">
      <h2 id="delete-heading">Delete this link?</h2>
      <p>
        <span className="mono">{displayUrl(url.short_url)}</span> will stop working for everyone who
        has it. This can't be undone, and the alias can't be reused.
      </p>
      <ErrorNotice error={error} />
      <div className="dialog-actions">
        <button type="button" className="button" onClick={() => dialog.current?.close()}>
          Keep link
        </button>
        <button type="button" className="button button-danger" onClick={remove} disabled={busy}>
          {busy ? "Deleting…" : "Delete link"}
        </button>
      </div>
    </dialog>
  );
}
