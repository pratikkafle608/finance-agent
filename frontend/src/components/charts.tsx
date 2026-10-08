import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipContentProps,
  type TooltipValueType,
} from "recharts";
import { money, shortMonth } from "../lib/format";
import { ChartTooltip } from "./ui";

const AXIS = { stroke: "var(--axis)", tick: { fill: "var(--muted)", fontSize: 12 }, tickLine: false };
const GRID = { stroke: "var(--grid)", vertical: false };

type TipProps = TooltipContentProps<TooltipValueType, string | number>;

const dayLabel = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });

export function DailySpendChart({ data }: { data: { date: string; expenses: string }[] }) {
  // Columns, not a curve: each day's spending is a separate amount, and a
  // smoothed line would imply spending between days.
  const rows = data.map((d) => ({ date: d.date, expenses: Number(d.expenses) }));
  return (
    <ResponsiveContainer width="100%" height={240}>
      <BarChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 0 }} barCategoryGap="20%">
        <CartesianGrid {...GRID} />
        <XAxis dataKey="date" {...AXIS} tickFormatter={dayLabel} minTickGap={24} />
        <YAxis {...AXIS} axisLine={false} width={56} tickFormatter={(v: number) => money(v, "USD", true)} />
        <Tooltip
          cursor={{ fill: "rgba(var(--accent-rgb), 0.07)" }}
          content={({ active, payload, label }: TipProps) =>
            active && payload?.length ? (
              <ChartTooltip
                title={dayLabel(String(label))}
                rows={[{ label: "Spent", value: money(Number(payload[0].value)), color: "var(--chart-1)" }]}
              />
            ) : null
          }
        />
        <Bar dataKey="expenses" fill="var(--chart-1)" maxBarSize={24} radius={[4, 4, 0, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

export function CategoryBars({ data }: { data: { name: string; total: string; budget: string | null }[] }) {
  const rows = data.slice(0, 8).map((d) => ({ ...d, total: Number(d.total) }));
  const height = Math.max(120, rows.length * 38 + 16);
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 72, bottom: 4, left: 0 }} barCategoryGap={10}>
        <XAxis type="number" hide />
        <YAxis type="category" dataKey="name" {...AXIS} axisLine={false} width={110} tick={{ fill: "var(--text-2)", fontSize: 13 }} />
        <Tooltip
          cursor={{ fill: "rgba(var(--accent-rgb), 0.07)" }}
          content={({ active, payload }: TipProps) => {
            const row = payload?.[0]?.payload as { name: string; total: number; budget: string | null } | undefined;
            if (!active || !row) return null;
            return (
              <ChartTooltip
                title={row.name}
                rows={[
                  { label: "Spent", value: money(row.total), color: "var(--chart-1)" },
                  ...(row.budget ? [{ label: "Budget", value: money(row.budget) }] : []),
                ]}
              />
            );
          }}
        />
        <Bar dataKey="total" fill="var(--chart-1)" barSize={16} radius={[0, 4, 4, 0]}>
          <LabelList
            dataKey="total"
            position="right"
            formatter={(v: unknown) => money(Number(v))}
            style={{ fill: "var(--text-2)", fontSize: 12 }}
          />
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

export function IncomeExpenseChart({ data }: { data: { month: string; income: string; expenses: string }[] }) {
  const rows = data.map((d) => ({ month: d.month, income: Number(d.income), expenses: Number(d.expenses) }));
  return (
    <>
      <div className="legend" style={{ marginBottom: 8 }}>
        <span>
          <span className="swatch" style={{ background: "var(--chart-1)" }} /> Income
        </span>
        <span>
          <span className="swatch" style={{ background: "var(--chart-2)" }} /> Expenses
        </span>
      </div>
      <ResponsiveContainer width="100%" height={230}>
        <BarChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 0 }} barGap={2} barCategoryGap="28%">
          <CartesianGrid {...GRID} />
          <XAxis dataKey="month" {...AXIS} tickFormatter={shortMonth} />
          <YAxis {...AXIS} axisLine={false} width={56} tickFormatter={(v: number) => money(v, "USD", true)} />
          <Tooltip
            cursor={{ fill: "rgba(var(--accent-rgb), 0.07)" }}
            content={({ active, payload, label }: TipProps) => {
              const row = payload?.[0]?.payload as { income: number; expenses: number } | undefined;
              if (!active || !row) return null;
              return (
                <ChartTooltip
                  title={shortMonth(String(label))}
                  rows={[
                    { label: "Income", value: money(row.income), color: "var(--chart-1)" },
                    { label: "Expenses", value: money(row.expenses), color: "var(--chart-2)" },
                    { label: "Net", value: money(row.income - row.expenses) },
                  ]}
                />
              );
            }}
          />
          <Bar dataKey="income" fill="var(--chart-1)" barSize={16} radius={[4, 4, 0, 0]} />
          <Bar dataKey="expenses" fill="var(--chart-2)" barSize={16} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </>
  );
}

export function PriceChart({ points, currency, up }: { points: { t: string; close: number }[]; currency: string; up: boolean }) {
  const rows = points.map((p) => ({ t: p.t, close: p.close }));
  const intraday = rows.length > 1 && new Date(rows[1].t).getTime() - new Date(rows[0].t).getTime() < 86_400_000;
  const fmt = (iso: string) =>
    new Date(iso).toLocaleString("en-US", intraday ? { month: "short", day: "numeric", hour: "numeric" } : { month: "short", day: "numeric" });
  const color = up ? "var(--good)" : "var(--critical)";
  return (
    <ResponsiveContainer width="100%" height={260}>
      <LineChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
        <CartesianGrid {...GRID} />
        <XAxis dataKey="t" {...AXIS} tickFormatter={fmt} minTickGap={40} />
        <YAxis
          {...AXIS}
          axisLine={false}
          width={64}
          domain={["auto", "auto"]}
          tickFormatter={(v: number) => money(v, currency)}
        />
        <Tooltip
          cursor={{ stroke: "var(--border-strong)", strokeWidth: 1 }}
          content={({ active, payload, label }: TipProps) =>
            active && payload?.length ? (
              <ChartTooltip title={fmt(String(label))} rows={[{ label: "Close", value: money(Number(payload[0].value), currency) }]} />
            ) : null
          }
        />
        <Line
          type="linear"
          dataKey="close"
          stroke={color}
          strokeWidth={2}
          dot={false}
          activeDot={{ r: 5, stroke: "var(--surface)", strokeWidth: 2, fill: color }}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}

export const INDICATOR_LINES = [
  { key: "close", label: "Close", color: "var(--text-2)", dashed: false },
  { key: "sma50", label: "50-day avg", color: "var(--chart-1)", dashed: false },
  { key: "sma200", label: "200-day avg", color: "var(--chart-2)", dashed: false },
  { key: "bb_upper", label: "Upper band", color: "var(--muted)", dashed: true },
  { key: "bb_lower", label: "Lower band", color: "var(--muted)", dashed: true },
] as const;

type IndicatorPoint = { t: string; close: number; sma50: number | null; sma200: number | null; bb_upper: number | null; bb_lower: number | null };

/** Daily closes with moving averages and Bollinger Bands; null values leave gaps. */
export function IndicatorChart({ series, currency }: { series: IndicatorPoint[]; currency: string }) {
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={series} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
        <CartesianGrid {...GRID} />
        <XAxis dataKey="t" {...AXIS} tickFormatter={dayLabel} minTickGap={48} />
        <YAxis {...AXIS} axisLine={false} width={64} domain={["auto", "auto"]} tickFormatter={(v: number) => money(v, currency)} />
        <Tooltip
          cursor={{ stroke: "var(--border-strong)", strokeWidth: 1 }}
          content={({ active, payload, label }: TipProps) =>
            active && payload?.length ? (
              <ChartTooltip
                title={dayLabel(String(label))}
                rows={payload
                  .filter((p) => p.value !== null && p.value !== undefined)
                  .map((p) => ({ label: String(p.name), value: money(Number(p.value), currency), color: String(p.color) }))}
              />
            ) : null
          }
        />
        {INDICATOR_LINES.map((line) => (
          <Line
            key={line.key}
            type="linear"
            dataKey={line.key}
            name={line.label}
            stroke={line.color}
            strokeWidth={line.key === "close" ? 2 : 1.5}
            strokeDasharray={line.dashed ? "4 4" : undefined}
            dot={false}
            activeDot={line.key === "close" ? { r: 4, stroke: "var(--surface)", strokeWidth: 2, fill: line.color } : false}
            isAnimationActive={false}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}
