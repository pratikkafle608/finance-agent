import { useEffect, useState } from "react";
import { ArrowDownRight, ArrowUpRight, ExternalLink, Plus, RefreshCw, Trash2 } from "lucide-react";
import { api } from "../api/client";
import type { HistoryRange, NewsItem, PriceHistory, WatchlistItem } from "../api/types";
import { useApi } from "../lib/useApi";
import { money, percent, relativeTime } from "../lib/format";
import { AskAssistant, Card, ErrorBanner, PageHeader, Skeleton } from "../components/ui";
import { PriceChart } from "../components/charts";
import { StockAnalysisCard } from "../components/StockAnalysisCard";

const RANGES: HistoryRange[] = ["5d", "1mo", "6mo", "1y"];

function Change({ pct }: { pct: string | null }) {
  if (pct === null) return <span className="muted small">No quote yet</span>;
  const up = Number(pct) >= 0;
  return (
    <span className={`small ${up ? "status-good" : "status-bad"}`} style={{ display: "inline-flex", alignItems: "center", gap: 2 }}>
      {up ? <ArrowUpRight size={15} /> : <ArrowDownRight size={15} />}
      {up ? "up" : "down"} {percent(pct)} today
    </span>
  );
}

export default function MarketPage() {
  const watchlist = useApi<WatchlistItem[]>("/api/market/watchlist/");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [range, setRange] = useState<HistoryRange>("1mo");
  const [ticker, setTicker] = useState("");
  const [adding, setAdding] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const items = watchlist.data ?? [];
  const selected = items.find((i) => i.symbol.id === selectedId) ?? items[0];
  const symbolId = selected?.symbol.id;

  useEffect(() => {
    if (!selectedId && items.length) setSelectedId(items[0].symbol.id);
  }, [items, selectedId]);

  const history = useApi<PriceHistory>(symbolId ? `/api/market/symbols/${symbolId}/history/?range=${range}` : null);
  const news = useApi<NewsItem[]>(symbolId ? `/api/market/symbols/${symbolId}/news/` : null);

  // News summaries are written in the background (~30s each); poll while any are pending.
  const pendingSummaries = (news.data ?? []).some((n) => !n.summary);
  useEffect(() => {
    if (!pendingSummaries) return;
    const timer = window.setInterval(news.reload, 15000);
    return () => window.clearInterval(timer);
  }, [pendingSummaries, news.reload]);

  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!ticker.trim()) return;
    setAdding(true);
    setFormError(null);
    try {
      const item = await api<WatchlistItem>("/api/market/watchlist/", { method: "POST", body: { ticker: ticker.trim() } });
      setTicker("");
      setSelectedId(item.symbol.id);
      watchlist.reload();
      // The backend fetches price + news in the background; pick them up shortly.
      window.setTimeout(() => {
        watchlist.reload();
        news.reload();
      }, 6000);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Couldn't add that ticker.");
    } finally {
      setAdding(false);
    }
  };

  const remove = async (item: WatchlistItem) => {
    await api(`/api/market/watchlist/${item.id}/`, { method: "DELETE" });
    if (item.symbol.id === selectedId) setSelectedId(null);
    watchlist.reload();
  };

  const refresh = async () => {
    if (!symbolId) return;
    setRefreshing(true);
    try {
      await api(`/api/market/symbols/${symbolId}/refresh/`, { method: "POST" });
      watchlist.reload();
      news.reload();
      history.reload();
    } finally {
      setRefreshing(false);
    }
  };

  const points = history.data?.points ?? [];
  const up = points.length > 1 ? points[points.length - 1].close >= points[0].close : true;
  const rangeChange = points.length > 1 ? ((points[points.length - 1].close - points[0].close) / points[0].close) * 100 : null;

  return (
    <div className="page">
      <div className="page-inner">
        <PageHeader
          title="Market"
          subtitle="Your watchlist with live prices and AI-summarized headlines."
          actions={
            <form className="form-row" onSubmit={add} style={{ flexWrap: "nowrap" }}>
              <input
                className="input"
                placeholder="Add ticker, e.g. NVDA"
                value={ticker}
                onChange={(e) => setTicker(e.target.value.toUpperCase())}
                style={{ width: 200 }}
                aria-label="Ticker symbol"
              />
              <button className="btn btn-primary" disabled={adding || !ticker.trim()}>
                <Plus size={16} /> {adding ? "Adding…" : "Add"}
              </button>
            </form>
          }
        />
        {formError && <ErrorBanner message={formError} />}
        {watchlist.error && <ErrorBanner message={watchlist.error} />}

        {watchlist.loading ? (
          <div className="watch-grid">
            {[0, 1, 2].map((i) => (
              <div className="card" key={i}>
                <Skeleton width={60} />
                <div style={{ height: 12 }} />
                <Skeleton height={26} width={110} />
              </div>
            ))}
          </div>
        ) : items.length === 0 ? (
          <Card>
            <div className="empty">Your watchlist is empty. Add a ticker above (try AAPL, MSFT or SPY).</div>
          </Card>
        ) : (
          <div className="watch-grid">
            {items.map((item) => {
              const isSelected = item.symbol.id === selected?.symbol.id;
              return (
                <div key={item.id} className={`watch-card${isSelected ? " selected" : ""}`}>
                  <button className="watch-select" aria-pressed={isSelected} onClick={() => setSelectedId(item.symbol.id)}>
                    <span className="ticker">{item.symbol.ticker}</span>
                    <div className="muted small truncate">{item.symbol.name || item.symbol.asset_type}</div>
                    <div className="price tabular">
                      {item.symbol.last_price ? money(item.symbol.last_price, item.symbol.currency) : "—"}
                    </div>
                    <Change pct={item.symbol.last_price_change_percent} />
                  </button>
                  <button
                    className="icon-btn watch-remove"
                    aria-label={`Remove ${item.symbol.ticker} from watchlist`}
                    title="Remove"
                    onClick={() => void remove(item)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              );
            })}
          </div>
        )}

        {selected && (
          <div className="grid grid-main-side">
            <Card
              title={`${selected.symbol.ticker} · ${selected.symbol.name}`}
              subtitle={
                rangeChange === null
                  ? "Price history"
                  : `${rangeChange >= 0 ? "Up" : "Down"} ${percent(rangeChange)} over ${range}`
              }
              actions={
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <div className="tabs" role="tablist" aria-label="Chart range">
                    {RANGES.map((r) => (
                      <button key={r} role="tab" aria-selected={r === range} className={r === range ? "active" : ""} onClick={() => setRange(r)}>
                        {r}
                      </button>
                    ))}
                  </div>
                  <button className="icon-btn" onClick={() => void refresh()} disabled={refreshing} title="Refresh price & news" aria-label="Refresh">
                    <RefreshCw size={16} className={refreshing ? "spin" : ""} />
                  </button>
                </div>
              }
            >
              {history.loading && !history.data ? (
                <Skeleton height={260} />
              ) : points.length ? (
                <PriceChart points={points} currency={selected.symbol.currency} up={up} />
              ) : (
                <div className="empty">No price history available right now.</div>
              )}
            </Card>

            <Card title="Latest news" subtitle="One-line summaries by your local model">
              {news.loading && !news.data ? (
                <Skeleton height={220} />
              ) : !news.data?.length ? (
                <div className="empty small">No headlines yet. They appear shortly after adding a ticker.</div>
              ) : (
                <div className="list" style={{ maxHeight: 420, overflowY: "auto" }}>
                  {news.data.map((n) => (
                    <article className="news-item" key={n.id}>
                      <a className="headline" href={n.url} target="_blank" rel="noreferrer">
                        {n.summary || n.title} <ExternalLink size={12} style={{ verticalAlign: -1 }} />
                      </a>
                      {n.summary ? (
                        <span className="original truncate" title={n.title}>
                          {n.title}
                        </span>
                      ) : (
                        <span className="original">Summarizing…</span>
                      )}
                      <span className="muted small">
                        {[n.source, relativeTime(n.published_at)].filter(Boolean).join(" · ")}
                      </span>
                    </article>
                  ))}
                </div>
              )}
            </Card>
          </div>
        )}

        {selected && <StockAnalysisCard symbolId={selected.symbol.id} currency={selected.symbol.currency} />}

        <AskAssistant
          questions={[
            "What's the latest news on my watchlist and how does it affect me?",
            selected ? `Should I invest in ${selected.symbol.ticker} given my finances?` : "Should I start investing?",
            "How is the market doing today?",
          ]}
        />
      </div>
    </div>
  );
}
