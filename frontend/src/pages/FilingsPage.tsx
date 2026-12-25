import { useEffect, useState } from "react";
import { BellRing, CheckCheck, ExternalLink, Plus, Search, Trash2 } from "lucide-react";
import { api } from "../api/client";
import type { EntityMatch, Filing, FilingAlert, TrackedFiler } from "../api/types";
import { useApi } from "../lib/useApi";
import { relativeTime } from "../lib/format";
import { ALERTS_CHANGED, notificationsSupported } from "../lib/useFilingAlerts";
import { AskAssistant, Card, ErrorBanner, PageHeader, Skeleton } from "../components/ui";

const REFRESH_MS = 60_000;

function FilingCard({ filing, isNew }: { filing: Filing; isNew?: boolean }) {
  const company = filing.issuer_name + (filing.issuer_ticker ? ` (${filing.issuer_ticker})` : "");
  return (
    <article className={`filing${isNew ? " filing-new" : ""}`}>
      <div className="filing-head">
        <span className="chip">{filing.form.replace("SCHEDULE ", "Schedule ")}</span>
        {isNew && <span className="chip filing-new-chip">New</span>}
        <span className="muted small">{filing.filed_on ? `Filed ${filing.filed_on}` : relativeTime(filing.detected_at)}</span>
      </div>
      <div className="filing-title">
        {filing.filer_name || "Unknown filer"}
        {company && <span className="muted"> · {company}</span>}
      </div>
      {filing.facts.length ? (
        <ul className="filing-facts">
          {filing.facts.slice(1).map((fact) => (
            <li key={fact}>{fact}</li>
          ))}
        </ul>
      ) : (
        <p className="muted small">Reading the filing…</p>
      )}
      <a className="small" href={filing.url} target="_blank" rel="noreferrer">
        View on SEC EDGAR <ExternalLink size={12} style={{ verticalAlign: -1 }} />
      </a>
    </article>
  );
}

export default function FilingsPage() {
  const tracked = useApi<TrackedFiler[]>("/api/filings/tracked/");
  const alerts = useApi<FilingAlert[]>("/api/filings/alerts/");
  const filings = useApi<Filing[]>("/api/filings/filings/");
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<EntityMatch[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [permission, setPermission] = useState(notificationsSupported() ? Notification.permission : "denied");

  const { reload: reloadAlerts } = alerts;
  const { reload: reloadFilings } = filings;
  useEffect(() => {
    const timer = window.setInterval(() => {
      reloadAlerts();
      reloadFilings();
    }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [reloadAlerts, reloadFilings]);

  const search = async (event: React.FormEvent) => {
    event.preventDefault();
    if (query.trim().length < 2) return;
    setSearching(true);
    setFormError(null);
    try {
      setMatches(await api<EntityMatch[]>(`/api/filings/tracked/search/?q=${encodeURIComponent(query.trim())}`));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Search failed.");
    } finally {
      setSearching(false);
    }
  };

  const track = async (match: EntityMatch) => {
    setFormError(null);
    try {
      await api("/api/filings/tracked/", { method: "POST", body: match });
      setMatches(null);
      setQuery("");
      tracked.reload();
      // Their latest filings load in the background; pick them up shortly.
      window.setTimeout(reloadFilings, 8000);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Couldn't track that filer.");
    }
  };

  const untrack = async (filer: TrackedFiler) => {
    await api(`/api/filings/tracked/${filer.id}/`, { method: "DELETE" });
    tracked.reload();
    reloadFilings();
  };

  const markRead = async (alert: FilingAlert) => {
    if (alert.read_at) return;
    await api(`/api/filings/alerts/${alert.id}/read/`, { method: "POST" });
    reloadAlerts();
    window.dispatchEvent(new Event(ALERTS_CHANGED));
  };

  const markAllRead = async () => {
    await api("/api/filings/alerts/read_all/", { method: "POST" });
    reloadAlerts();
    window.dispatchEvent(new Event(ALERTS_CHANGED));
  };

  const enableNotifications = async () => setPermission(await Notification.requestPermission());

  const alertList = alerts.data ?? [];
  const unread = alertList.filter((a) => !a.read_at).length;
  const trackedList = tracked.data ?? [];
  const firstName = trackedList[0]?.name;

  return (
    <div className="page">
      <div className="page-inner">
        <PageHeader
          title="SEC filings"
          subtitle="Alerts within minutes when a billionaire or fund you track files a Form 4 (insider trade) or Schedule 13D (5%+ stake)."
          actions={
            <form className="form-row" onSubmit={search} style={{ flexWrap: "nowrap" }}>
              <input
                className="input"
                placeholder="Person or fund, e.g. Carl Icahn"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                style={{ width: 240 }}
                aria-label="Search SEC filers"
              />
              <button className="btn btn-primary" disabled={searching || query.trim().length < 2}>
                <Search size={16} /> {searching ? "Searching…" : "Search"}
              </button>
            </form>
          }
        />
        {formError && <ErrorBanner message={formError} />}

        {matches && (
          <Card title="Pick who to track" subtitle="Names as the SEC lists them">
            {matches.length === 0 ? (
              <div className="empty small">No SEC filer matches “{query}”. Try a last name or the fund's name.</div>
            ) : (
              <div className="list">
                {matches.map((m) => (
                  <div className="list-row" key={m.cik}>
                    <div className="grow">
                      <div className="truncate">{m.name}</div>
                      <div className="muted small">CIK {Number(m.cik)}</div>
                    </div>
                    <button className="btn btn-sm" onClick={() => void track(m)}>
                      <Plus size={14} /> Track
                    </button>
                  </div>
                ))}
              </div>
            )}
          </Card>
        )}

        <div className="grid grid-main-side">
          <Card
            title="Alerts"
            subtitle={unread ? `${unread} new` : "New filings by the people and funds you track"}
            actions={
              <div style={{ display: "flex", gap: 8 }}>
                {permission === "default" && (
                  <button className="btn btn-sm btn-ghost" onClick={() => void enableNotifications()}>
                    <BellRing size={14} /> Desktop alerts
                  </button>
                )}
                {unread > 0 && (
                  <button className="btn btn-sm btn-ghost" onClick={() => void markAllRead()}>
                    <CheckCheck size={14} /> Mark all read
                  </button>
                )}
              </div>
            }
          >
            {alerts.error && <ErrorBanner message={alerts.error} />}
            {alerts.loading && !alerts.data ? (
              <Skeleton height={180} />
            ) : alertList.length ? (
              <div className="list">
                {alertList.map((a) => (
                  <div key={a.id} onClick={() => void markRead(a)}>
                    <FilingCard filing={a.filing} isNew={!a.read_at} />
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty small">
                No alerts yet. New filings are checked every couple of minutes; anything filed after you start
                tracking someone shows up here.
              </div>
            )}
          </Card>

          <Card title="Tracking" subtitle="Search above to add a person or fund">
            {tracked.loading && !tracked.data ? (
              <Skeleton height={120} />
            ) : trackedList.length ? (
              <div className="list">
                {trackedList.map((t) => (
                  <div className="list-row" key={t.id}>
                    <div className="grow">
                      <div className="truncate">{t.name}</div>
                      <div className="muted small">CIK {Number(t.cik)}</div>
                    </div>
                    <button className="icon-btn" title="Stop tracking" aria-label={`Stop tracking ${t.name}`} onClick={() => void untrack(t)}>
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty small">You aren't tracking anyone yet. Try Carl Icahn, Bill Ackman or Berkshire Hathaway.</div>
            )}
          </Card>
        </div>

        <Card title="Latest filings" subtitle="Most recent Form 4 and 13D filings by everyone you track">
          {filings.loading && !filings.data ? (
            <Skeleton height={200} />
          ) : filings.data?.length ? (
            <div className="list">
              {filings.data.slice(0, 10).map((f) => (
                <FilingCard key={f.id} filing={f} />
              ))}
            </div>
          ) : (
            <div className="empty small">Filings appear here a few seconds after you track someone.</div>
          )}
        </Card>

        <AskAssistant
          questions={[
            firstName ? `What did ${firstName} file recently?` : "What are the latest 13D filings by people I track?",
            "Summarize the newest Form 4 insider trades I'm tracking",
            "Any insider selling at $NVDA?",
          ]}
        />
      </div>
    </div>
  );
}
