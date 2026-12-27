import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError, type ShortUrl, type UrlPage } from "../api";
import { CopyButton } from "../components/CopyButton";
import { CreateForm } from "../components/CreateForm";
import { DeleteDialog } from "../components/DeleteDialog";
import { ErrorNotice } from "../components/ErrorNotice";
import { displayUrl, formatDateTime, formatNumber, isExpired, plural, timeFromNow } from "../format";

export function DashboardPage() {
  const [page, setPage] = useState(1);
  const [data, setData] = useState<UrlPage | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [deleting, setDeleting] = useState<ShortUrl | null>(null);

  const load = useCallback(async (target: number) => {
    setError(null);
    try {
      const result = await api.listUrls(target);
      if (result.items.length === 0 && target > 1) {
        setPage(target - 1); // The last link on this page was deleted
        return;
      }
      setData(result);
    } catch (cause) {
      setError(cause as ApiError);
    }
  }, []);

  useEffect(() => {
    void load(page);
  }, [load, page]);

  function reloadFromStart() {
    if (page === 1) void load(1);
    else setPage(1);
  }

  return (
    <main className="page">
      <CreateForm onCreated={reloadFromStart} />

      <section aria-labelledby="links-heading">
        <div className="section-heading">
          <h2 id="links-heading">Your links</h2>
          {data && data.total > 0 && <span className="muted">{plural(data.total, "link")}</span>}
        </div>
        <ErrorNotice error={error} onRetry={() => void load(page)} />
        {!data && !error && <ListSkeleton />}
        {data?.total === 0 && (
          <div className="empty">
            <h3>No links yet</h3>
            <p>Paste a URL above and your short link will show up here with its click count.</p>
          </div>
        )}
        {data && data.items.length > 0 && (
          <table className="links">
            <thead>
              <tr>
                <th scope="col">Link</th>
                <th scope="col" className="numeric">Clicks</th>
                <th scope="col">Expires</th>
                <th scope="col"><span className="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((url) => (
                <LinkRow key={url.id} url={url} onDelete={() => setDeleting(url)} />
              ))}
            </tbody>
          </table>
        )}
        {data && data.pages > 1 && (
          <nav className="pagination" aria-label="Pages of links">
            <button
              type="button"
              className="button button-small"
              disabled={page <= 1}
              onClick={() => setPage(page - 1)}
            >
              Previous
            </button>
            <span className="muted">Page {data.page} of {data.pages}</span>
            <button
              type="button"
              className="button button-small"
              disabled={page >= data.pages}
              onClick={() => setPage(page + 1)}
            >
              Next
            </button>
          </nav>
        )}
      </section>

      {deleting && (
        <DeleteDialog
          url={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            void load(page);
          }}
        />
      )}
    </main>
  );
}

function LinkRow({ url, onDelete }: { url: ShortUrl; onDelete: () => void }) {
  const expired = isExpired(url.expires_at);
  return (
    <tr className={expired ? "is-expired" : undefined}>
      <td className="link-cell">
        <a href={url.short_url} target="_blank" rel="noreferrer" className="mono">
          {displayUrl(url.short_url)}
        </a>
        <span className="destination" title={url.long_url}>
          {url.title && <span className="link-title">{url.title}</span>}
          {displayUrl(url.long_url)}
        </span>
      </td>
      <td className="numeric" data-label="Clicks">{formatNumber(url.click_count)}</td>
      <td data-label="Expires">
        {url.expires_at ? (
          <time dateTime={url.expires_at} title={formatDateTime(url.expires_at)}>
            {expired ? <span className="tag">Expired</span> : timeFromNow(url.expires_at)}
          </time>
        ) : (
          "Never"
        )}
      </td>
      <td className="actions">
        {!expired && <CopyButton text={url.short_url} />}
        <Link
          className="button button-small"
          to={`/links/${url.slug}`}
          aria-label={`Analytics for ${url.slug}`}
        >
          Analytics
        </Link>
        <button
          type="button"
          className="button button-small button-quiet-danger"
          onClick={onDelete}
          aria-label={`Delete ${url.slug}`}
        >
          Delete
        </button>
      </td>
    </tr>
  );
}

function ListSkeleton() {
  return (
    <div className="skeleton-list" role="status" aria-label="Loading links">
      {[0, 1, 2].map((key) => (
        <div key={key} className="skeleton" />
      ))}
    </div>
  );
}
