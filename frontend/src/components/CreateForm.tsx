import { useState, type FormEvent } from "react";
import { api, ApiError, type ShortUrl } from "../api";
import { formatDateTime } from "../format";
import { CopyButton } from "./CopyButton";
import { ErrorNotice, useRetryCountdown } from "./ErrorNotice";
import { Field } from "./Field";

const DAY = 86_400_000;
// "" leaves expiry to the API, which applies its own 30-minute default.
const EXPIRY_OPTIONS = [
  { value: "", label: "30 minutes (default)" },
  { value: String(DAY), label: "1 day" },
  { value: String(7 * DAY), label: "7 days" },
  { value: String(30 * DAY), label: "30 days" },
  { value: String(365 * DAY), label: "1 year" },
];

const withScheme = (url: string) => (/^[a-z][a-z\d+.-]*:/i.test(url) ? url : `https://${url}`);

export function CreateForm({ onCreated }: { onCreated: () => void }) {
  const [longUrl, setLongUrl] = useState("");
  const [alias, setAlias] = useState("");
  const [title, setTitle] = useState("");
  const [expiry, setExpiry] = useState("");
  const [showOptions, setShowOptions] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [created, setCreated] = useState<{ url: ShortUrl; existing: boolean } | null>(null);
  const wait = useRetryCountdown(error);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setCreated(null);
    try {
      const url = await api.createUrl({
        long_url: withScheme(longUrl.trim()),
        custom_alias: alias.trim() || undefined,
        title: title.trim() || undefined,
        expires_at: expiry ? new Date(Date.now() + Number(expiry)).toISOString() : undefined,
      });
      // The API answers a repeated URL with the link that already exists. The
      // margin allows for clock differences between browser and server.
      const existing = Date.now() - new Date(url.created_at).getTime() > 60_000;
      setCreated({ url, existing });
      setLongUrl("");
      setAlias("");
      setTitle("");
      onCreated();
    } catch (cause) {
      const failure = cause as ApiError;
      setError(failure);
      if (failure.status === 409 || failure.fields.custom_alias || failure.fields.title) {
        setShowOptions(true);
      }
    } finally {
      setBusy(false);
    }
  }

  const fields = error?.fields ?? {};
  const aliasError = fields.custom_alias ?? (error?.status === 409 ? error.message : undefined);
  const shownInline = Boolean(aliasError || fields.long_url || fields.title);

  return (
    <section className="panel" aria-labelledby="create-heading">
      <form className="create-form" onSubmit={submit}>
        <h1 id="create-heading">Shorten a link</h1>
        <div className="create-row">
          <Field
            label="Destination URL"
            value={longUrl}
            onChange={(event) => setLongUrl(event.target.value)}
            placeholder="example.com/a/very/long/path"
            inputMode="url"
            autoCapitalize="none"
            autoComplete="off"
            spellCheck={false}
            required
            error={fields.long_url}
          />
          <button className="button button-primary" disabled={busy || wait > 0}>
            {busy ? "Shortening…" : "Shorten"}
          </button>
        </div>

        <button
          type="button"
          className="text-button"
          aria-expanded={showOptions}
          onClick={() => setShowOptions(!showOptions)}
        >
          {showOptions ? "Hide options" : "Alias, title and expiry"}
        </button>

        {showOptions && (
          <div className="create-options">
            <Field
              label="Custom alias"
              value={alias}
              onChange={(event) => setAlias(event.target.value)}
              placeholder="spring-launch"
              pattern="[a-zA-Z0-9_\-]+"
              title="Letters, numbers, hyphens and underscores"
              minLength={3}
              maxLength={50}
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
              hint="Optional. Letters, numbers, - and _"
              error={aliasError}
            />
            <Field
              label="Title"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="Spring launch page"
              maxLength={255}
              hint="Optional. Only you can see it"
              error={fields.title}
            />
            <div className="field">
              <label htmlFor="expiry">Expires after</label>
              <select id="expiry" value={expiry} onChange={(event) => setExpiry(event.target.value)}>
                {EXPIRY_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
        )}
        {!shownInline && <ErrorNotice error={error} />}
      </form>

      {created && (
        <div className="created" role="status">
          <div>
            <a href={created.url.short_url} target="_blank" rel="noreferrer" className="mono">
              {created.url.short_url}
            </a>
            <p className="muted">
              {created.existing ? "You already had a link for this URL. " : ""}
              {created.url.expires_at && `Expires ${formatDateTime(created.url.expires_at)}`}
            </p>
          </div>
          <CopyButton text={created.url.short_url} primary />
        </div>
      )}
    </section>
  );
}
