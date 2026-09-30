import { useState } from "react";
import { ChevronLeft, ChevronRight, TriangleAlert } from "lucide-react";
import type { Insights } from "../api/types";
import { useApi } from "../lib/useApi";
import { currentMonth, money, monthLabel, shiftMonth } from "../lib/format";
import { AskAssistant, Card, ErrorBanner, Meter, PageHeader, Skeleton, StatTile } from "../components/ui";
import { CategoryBars, DailySpendChart, IncomeExpenseChart } from "../components/charts";

export default function SpendingPage() {
  const [month, setMonth] = useState(currentMonth());
  const { data, error, loading } = useApi<Insights>(`/api/budget/insights/?month=${month}`);
  const isCurrent = month === currentMonth();

  const expenses = Number(data?.expenses ?? 0);
  const previous = Number(data?.previous_month_expenses ?? 0);
  const expenseDelta = previous > 0 ? ((expenses - previous) / previous) * 100 : null;
  const hasActivity = data && (Number(data.income) > 0 || expenses > 0);

  return (
    <div className="page">
      <div className="page-inner">
        <PageHeader
          title="Spending insights"
          subtitle="Where your money went, and how it compares."
          actions={
            <div className="month-picker">
              <button className="icon-btn" onClick={() => setMonth(shiftMonth(month, -1))} aria-label="Previous month">
                <ChevronLeft size={18} />
              </button>
              <span>{monthLabel(month)}</span>
              <button
                className="icon-btn"
                onClick={() => setMonth(shiftMonth(month, 1))}
                disabled={isCurrent}
                aria-label="Next month"
              >
                <ChevronRight size={18} />
              </button>
            </div>
          }
        />

        {error && <ErrorBanner message={error} />}

        <div className="grid grid-3">
          {loading || !data ? (
            [0, 1, 2].map((i) => (
              <div className="card" key={i}>
                <Skeleton width={90} />
                <div style={{ height: 10 }} />
                <Skeleton height={28} width={140} />
              </div>
            ))
          ) : (
            <>
              <StatTile label="Income" value={money(data.income)} />
              <StatTile
                label="Expenses"
                value={money(data.expenses)}
                delta={expenseDelta}
                deltaLabel="vs last month"
                upIsGood={false}
              />
              <StatTile label="Net cash flow" value={money(data.net)} />
            </>
          )}
        </div>

        {data && !hasActivity && !loading ? (
          <Card>
            <div className="empty">
              No transactions in {monthLabel(month)} yet. Import a bank CSV under <strong>Personal finance</strong>.
            </div>
          </Card>
        ) : (
          <>
            <div className="grid grid-main-side">
              <Card title="Daily spending" subtitle={`Total spent each day in ${monthLabel(month)}`}>
                {data ? <DailySpendChart data={data.daily} /> : <Skeleton height={240} />}
              </Card>
              <Card title="Budgets" subtitle="Spent vs. budgeted this month">
                {!data ? (
                  <Skeleton height={200} />
                ) : data.budgets.length === 0 ? (
                  <div className="empty small">No budgets for this month. Add some under Plans &amp; goals.</div>
                ) : (
                  <div className="list">
                    {data.budgets.map((b) => (
                      <div key={b.category_id} style={{ padding: "10px 0" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                            {b.over && <TriangleAlert size={14} color="var(--critical)" aria-label="Over budget" />}
                            {b.name}
                          </span>
                          <span className="small tabular">
                            <span className={b.over ? "status-bad" : ""}>{money(b.spent)}</span>
                            <span className="muted"> / {money(b.budgeted)}</span>
                          </span>
                        </div>
                        <Meter value={Number(b.spent)} max={Number(b.budgeted)} label={`${b.name} budget used`} />
                      </div>
                    ))}
                  </div>
                )}
              </Card>
            </div>

            <div className="grid grid-2">
              <Card title="By category" subtitle="Largest spending categories">
                {!data ? (
                  <Skeleton height={220} />
                ) : data.by_category.length ? (
                  <CategoryBars data={data.by_category} />
                ) : (
                  <div className="empty small">No expenses this month.</div>
                )}
              </Card>
              <Card title="Income vs. expenses" subtitle="Last 6 months">
                {data ? <IncomeExpenseChart data={data.trend} /> : <Skeleton height={230} />}
              </Card>
            </div>

            <Card title="Top merchants" subtitle="Where you spent the most">
              {!data ? (
                <Skeleton height={150} />
              ) : data.top_merchants.length === 0 ? (
                <div className="empty small">Nothing yet.</div>
              ) : (
                <div className="list">
                  {data.top_merchants.map((m) => (
                    <div className="list-row" key={m.description}>
                      <div className="grow truncate">{m.description}</div>
                      <span className="muted small">
                        {m.count} {m.count === 1 ? "purchase" : "purchases"}
                      </span>
                      <strong className="tabular" style={{ minWidth: 90, textAlign: "right" }}>
                        {money(m.total)}
                      </strong>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </>
        )}

        <AskAssistant
          questions={[
            "Where can I cut back this month?",
            "Am I over budget anywhere?",
            "How does my spending compare to last month?",
          ]}
        />
      </div>
    </div>
  );
}
