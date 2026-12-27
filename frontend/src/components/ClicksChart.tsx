import { formatNumber, plural } from "../format";

const DAYS = 30;
const shortDate = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", timeZone: "UTC" });

/** The API omits days without clicks; fill them in so gaps read as zero. */
export function lastDays(rows: { date: string; clicks: number }[], now = new Date()) {
  const clicks = new Map(rows.map((row) => [row.date, row.clicks]));
  return Array.from({ length: DAYS }, (_, index) => {
    const day = new Date(
      Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - (DAYS - 1 - index)),
    );
    const date = day.toISOString().slice(0, 10);
    return { date, label: shortDate.format(day), clicks: clicks.get(date) ?? 0 };
  });
}

export function ClicksChart({ rows }: { rows: { date: string; clicks: number }[] }) {
  const days = lastDays(rows);
  const max = Math.max(1, ...days.map((day) => day.clicks));
  return (
    <figure className="chart">
      <figcaption>
        <h2>Clicks per day</h2>
        <span className="muted">Last {DAYS} days, UTC</span>
      </figcaption>
      <div className="chart-plot" aria-hidden="true">
        <span className="chart-max">{formatNumber(max)}</span>
        {days.map((day) => (
          <div key={day.date} className="chart-day">
            {day.clicks > 0 && (
              <div className="chart-bar" style={{ height: `${(day.clicks / max) * 100}%` }} />
            )}
            <span className="chart-tooltip">
              <strong>{plural(day.clicks, "click")}</strong> {day.label}
            </span>
          </div>
        ))}
      </div>
      <div className="chart-axis" aria-hidden="true">
        <span>{days[0].label}</span>
        <span>{days[DAYS - 1].label}</span>
      </div>
      <details>
        <summary>View as table</summary>
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">Date</th>
              <th scope="col">Clicks</th>
            </tr>
          </thead>
          <tbody>
            {[...rows].reverse().map((row) => (
              <tr key={row.date}>
                <td>{row.date}</td>
                <td>{formatNumber(row.clicks)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
