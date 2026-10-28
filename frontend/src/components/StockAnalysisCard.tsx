import type { StockAnalysis } from "../api/types";
import { useApi } from "../lib/useApi";
import { Card, ErrorBanner, Skeleton } from "./ui";
import { INDICATOR_LINES, IndicatorChart } from "./charts";

/** Signed percent from a fraction: 0.1234 -> "+12.3%". */
function pct(value: number | null, digits = 1) {
  if (value === null) return "—";
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value * 100).toFixed(digits)}%`;
}

const shortDate = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });

const TONE_CLASS = { good: "status-good", bad: "status-bad", warn: "status-warn", neutral: "muted" } as const;

function Stat({ label, value, hint, tone }: { label: string; value: string; hint: string; tone?: string }) {
  return (
    <div className="analysis-stat" title={hint}>
      <div className="stat-label">{label}</div>
      <div className={`analysis-value tabular ${tone ?? ""}`}>{value}</div>
      <div className="muted small">{hint}</div>
    </div>
  );
}

export function StockAnalysisCard({ symbolId, currency }: { symbolId: number; currency: string }) {
  const analysis = useApi<StockAnalysis>(`/api/market/symbols/${symbolId}/analysis/`);
  const a = analysis.data;
  const stale = a !== null && analysis.loading;

  return (
    <Card
      title="Analysis · past year"
      subtitle={
        a
          ? `${shortDate(a.risk.start)} – ${shortDate(a.risk.end)} · daily prices · compared with ${a.benchmark} · educational, not investment advice`
          : "Risk, return and technical indicators from daily prices"
      }
    >
      {analysis.error ? (
        <ErrorBanner message={analysis.error} />
      ) : !a ? (
        <Skeleton height={380} />
      ) : (
        <div style={{ opacity: stale ? 0.6 : 1 }}>
          <div className="analysis-stats">
            <Stat
              label="Return"
              value={pct(a.risk.total_return)}
              tone={a.risk.total_return >= 0 ? "status-good" : "status-bad"}
              hint="Price change over the period"
            />
            <Stat label="Volatility" value={pct(a.risk.volatility).replace("+", "")} hint="Annualized swing of daily returns" />
            <Stat
              label="Max drawdown"
              value={pct(a.risk.max_drawdown)}
              tone="status-bad"
              hint={`Worst drop: ${shortDate(a.risk.max_drawdown_peak)} → ${shortDate(a.risk.max_drawdown_trough)}`}
            />
            <Stat
              label="Sharpe ratio"
              value={a.risk.sharpe === null ? "—" : a.risk.sharpe.toFixed(2)}
              hint={`Return per unit of risk, above ${pct(a.risk.risk_free_rate).replace("+", "")} T-bills`}
            />
            <Stat
              label={`Beta vs ${a.benchmark}`}
              value={a.risk.beta === null ? "—" : a.risk.beta.toFixed(2)}
              hint={a.risk.beta === null ? "Not enough overlap" : `Moves ~${a.risk.beta.toFixed(1)}× the market`}
            />
          </div>

          <div className="analysis-legend">
            {INDICATOR_LINES.filter((l) => l.key !== "bb_lower").map((l) => (
              <span key={l.key} className="small muted">
                <span className={`legend-swatch${l.dashed ? " dashed" : ""}`} style={{ borderColor: l.color }} />
                {l.key === "bb_upper" ? "Bollinger Bands" : l.label}
              </span>
            ))}
          </div>
          <IndicatorChart series={a.series} currency={currency} />

          <div className="list analysis-signals">
            {a.signals.map((s) => (
              <div key={s.name} className="analysis-signal">
                <span className="stat-label">{s.name}</span>
                <span className={`small ${TONE_CLASS[s.tone]}`}>{s.reading}</span>
              </div>
            ))}
          </div>
          <p className="muted small" style={{ marginTop: 12 }}>
            Indicators describe how the price has moved; they don't predict where it goes next.
          </p>
        </div>
      )}
    </Card>
  );
}
