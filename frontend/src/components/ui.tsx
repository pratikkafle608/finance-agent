import type { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowDownRight, ArrowUpRight, Sparkles, TriangleAlert } from "lucide-react";

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}

export function Card({
  title,
  subtitle,
  actions,
  children,
  className = "",
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-header">
          <div>
            {title && <h2 className="card-title">{title}</h2>}
            {subtitle && <p className="card-sub">{subtitle}</p>}
          </div>
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

/**
 * label · value · optional delta. `upIsGood` decides the delta's color; the
 * arrow and wording carry direction too, so color is never the only cue.
 */
export function StatTile({
  label,
  value,
  delta,
  deltaLabel,
  upIsGood = true,
}: {
  label: string;
  value: string;
  delta?: number | null;
  deltaLabel?: string;
  upIsGood?: boolean;
}) {
  const hasDelta = delta !== undefined && delta !== null && Number.isFinite(delta);
  const up = hasDelta && delta! > 0;
  const good = hasDelta && (delta === 0 || up === upIsGood);
  return (
    <div className="card">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {hasDelta && (
        <div className={`stat-delta ${delta === 0 ? "" : good ? "status-good" : "status-bad"}`}>
          {up ? <ArrowUpRight size={15} /> : <ArrowDownRight size={15} />}
          {Math.abs(delta!).toFixed(1)}% {up ? "more" : "less"}
          <span className="muted">{deltaLabel}</span>
        </div>
      )}
    </div>
  );
}

export function Skeleton({ height = 16, width = "100%" }: { height?: number; width?: number | string }) {
  return <div className="skeleton" style={{ height, width }} />;
}

export function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="error-banner" role="alert">
      <TriangleAlert size={16} style={{ flex: "none", marginTop: 2 }} />
      <span>{message}</span>
    </div>
  );
}

export function Meter({ value, max, label }: { value: number; max: number; label: string }) {
  const ratio = max > 0 ? value / max : 0;
  const state = ratio > 1 ? "over" : ratio > 0.85 ? "warn" : "";
  return (
    <div
      className={`meter ${state}`}
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={max}
      aria-valuenow={value}
    >
      <div style={{ width: `${Math.min(ratio, 1) * 100}%` }} />
    </div>
  );
}

/** Question chips that open the assistant with the question already asked. */
export function AskAssistant({ questions }: { questions: string[] }) {
  const navigate = useNavigate();
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
      <span className="muted small" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
        <Sparkles size={14} color="var(--accent)" /> Ask the assistant:
      </span>
      {questions.map((q) => (
        <button key={q} className="chip chip-button" onClick={() => navigate("/", { state: { ask: q } })}>
          {q}
        </button>
      ))}
    </div>
  );
}

type TooltipRow = { label: string; value: string; color?: string };

export function ChartTooltip({ title, rows }: { title: string; rows: TooltipRow[] }) {
  return (
    <div className="chart-tooltip">
      <div className="t-label">{title}</div>
      {rows.map((row) => (
        <div className="t-row" key={row.label}>
          {row.color && <span className="swatch" style={{ background: row.color }} />}
          <span>{row.label}</span>
          <strong style={{ marginLeft: "auto", paddingLeft: 12 }} className="tabular">
            {row.value}
          </strong>
        </div>
      ))}
    </div>
  );
}
