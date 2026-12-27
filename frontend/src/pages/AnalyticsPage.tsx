import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, type Analytics, type ShortUrl } from "../api";
import { ClicksChart } from "../components/ClicksChart";
import { CopyButton } from "../components/CopyButton";
import { ErrorNotice } from "../components/ErrorNotice";
import { displayUrl, formatDateTime, formatNumber, isExpired } from "../format";

export function AnalyticsPage() {
  const { slug = "" } = useParams();
  const [data, setData] = useState<{ url: ShortUrl; analytics: Analytics } | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [url, analytics] = await Promise.all([api.getUrl(slug), api.analytics(slug)]);
      setData({ url, analytics });
    } catch (cause) {
      setError(cause as ApiError);
    }
  }, [slug]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <main className="page">
      <Link to="/" className="back-link">← Your links</Link>
      <ErrorNotice error={error} onRetry={error?.status === 404 ? undefined : () => void load()} />
      {!data && !error && (
        <div className="skeleton skeleton-tall" role="status" aria-label="Loading analytics" />
      )}
      {data && <Report {...data} />}
    </main>
  );
}

function Report({ url, analytics }: { url: ShortUrl; analytics: Analytics }) {
  const expired = isExpired(url.expires_at);
  // Country is only known behind a CDN that sends CF-IPCountry.
  const countries = analytics.clicks_by_country.filter((row) => row.country_code);
  return (
    <>
      <header className="report-header">
        <div>
          <h1 className="mono">{displayUrl(url.short_url)}</h1>
          <p className="destination">
            {url.title && <span className="link-title">{url.title}</span>}
            <a href={url.long_url} target="_blank" rel="noreferrer">{displayUrl(url.long_url)}</a>
          </p>
          <p className="muted">
            Created {formatDateTime(url.created_at)}
            {url.expires_at &&
              `, ${expired ? "expired" : "expires"} ${formatDateTime(url.expires_at)}`}
          </p>
        </div>
        {!expired && <CopyButton text={url.short_url} primary />}
      </header>

      <dl className="stats">
        <div>
          <dt>Total clicks</dt>
          <dd>{formatNumber(analytics.total_clicks)}</dd>
        </div>
        <div>
          <dt>Unique visitors</dt>
          <dd>{formatNumber(analytics.unique_visitors)}</dd>
        </div>
      </dl>

      {analytics.total_clicks === 0 ? (
        <div className="empty">
          <h3>No clicks yet</h3>
          <p>Share the link. Clicks appear here as soon as someone opens it.</p>
        </div>
      ) : (
        <>
          <ClicksChart rows={analytics.clicks_by_date} />
          <div className="breakdowns">
            <Breakdown
              title="Browsers"
              rows={analytics.clicks_by_browser.map((row) => [row.browser, row.clicks])}
            />
            <Breakdown
              title="Operating systems"
              rows={analytics.clicks_by_os.map((row) => [row.os, row.clicks])}
            />
            <Breakdown
              title="Devices"
              rows={analytics.clicks_by_device.map((row) => [capitalize(row.device_type), row.clicks])}
            />
            {countries.length > 0 && (
              <Breakdown
                title="Countries"
                rows={countries.map((row) => [row.country_code, row.clicks])}
              />
            )}
          </div>
        </>
      )}
    </>
  );
}

const capitalize = (text: string | null) => text && text[0].toUpperCase() + text.slice(1);

function Breakdown({ title, rows }: { title: string; rows: [string | null, number][] }) {
  const total = rows.reduce((sum, [, clicks]) => sum + clicks, 0);
  return (
    <section className="breakdown">
      <h2>{title}</h2>
      <ul>
        {rows.map(([name, clicks]) => (
          <li key={name ?? "unknown"}>
            <span className="breakdown-name">{name ?? "Unknown"}</span>
            <span>{formatNumber(clicks)}</span>
            <span className="breakdown-track" aria-hidden="true">
              <span style={{ width: `${(clicks / total) * 100}%` }} />
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
