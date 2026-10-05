import { useState } from "react";
import { Check, Pencil, Plus, Trash2, TriangleAlert, X } from "lucide-react";
import { api } from "../api/client";
import type { Budget, Category, Goal, Insights } from "../api/types";
import { useApi } from "../lib/useApi";
import { currentMonth, money, monthLabel } from "../lib/format";
import { AskAssistant, Card, ErrorBanner, Meter, PageHeader, Skeleton, StatTile } from "../components/ui";

function monthsUntil(isoDate: string): number {
  const target = new Date(`${isoDate}T00:00:00`);
  const now = new Date();
  return (target.getFullYear() - now.getFullYear()) * 12 + (target.getMonth() - now.getMonth());
}

function addMonths(months: number): string {
  const date = new Date();
  date.setMonth(date.getMonth() + months);
  return date.toLocaleDateString("en-US", { month: "short", year: "numeric" });
}

/** Average net of recent months that had any activity. */
function averageMonthlyNet(insights: Insights | null): number | null {
  const active = (insights?.trend ?? []).filter((m) => Number(m.income) > 0 || Number(m.expenses) > 0).slice(-3);
  if (!active.length) return null;
  return active.reduce((sum, m) => sum + Number(m.income) - Number(m.expenses), 0) / active.length;
}

function GoalCard({ goal, pace, onChange }: { goal: Goal; pace: number | null; onChange: () => void }) {
  const [editing, setEditing] = useState(false);
  const [contribution, setContribution] = useState("");
  const [error, setError] = useState<string | null>(null);
  const target = Number(goal.target_amount);
  const saved = Number(goal.saved_amount);
  const remaining = Math.max(target - saved, 0);
  const done = remaining === 0;

  let plan: string | null = null;
  if (!done && goal.target_date) {
    const months = monthsUntil(goal.target_date);
    plan = months > 0 ? `Save ${money(remaining / months)}/month to hit your date` : "Target date has passed";
  }
  let projection: string | null = null;
  if (!done && pace !== null) {
    // Each goal is projected alone; say so, since goals share the same surplus.
    projection =
      pace > 0
        ? `If your whole surplus (${money(pace)}/mo) went here: ~${addMonths(Math.ceil(remaining / pace))}`
        : "Your recent net cash flow is negative, so there's nothing left over to save";
  }

  const contribute = async () => {
    const amount = Number(contribution);
    if (!amount) return;
    try {
      await api(`/api/budget/goals/${goal.id}/`, { method: "PATCH", body: { saved_amount: (saved + amount).toFixed(2) } });
      setContribution("");
      setEditing(false);
      onChange();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't update the goal.");
    }
  };

  const remove = async () => {
    if (!window.confirm(`Delete the goal "${goal.name}"?`)) return;
    await api(`/api/budget/goals/${goal.id}/`, { method: "DELETE" });
    onChange();
  };

  return (
    <div className="card">
      <div className="card-header" style={{ marginBottom: 10 }}>
        <div>
          <h3 className="card-title">{goal.name}</h3>
          <p className="card-sub">
            {goal.target_date
              ? `By ${new Date(`${goal.target_date}T00:00:00`).toLocaleDateString("en-US", { month: "long", year: "numeric" })}`
              : "No deadline"}
          </p>
        </div>
        <div style={{ display: "flex" }}>
          <button className="icon-btn" onClick={() => setEditing((v) => !v)} aria-label={`Add money to ${goal.name}`} title="Add money">
            {editing ? <X size={16} /> : <Plus size={16} />}
          </button>
          <button className="icon-btn" onClick={() => void remove()} aria-label={`Delete ${goal.name}`} title="Delete">
            <Trash2 size={16} />
          </button>
        </div>
      </div>
      <div style={{ display: "flex", alignItems: "baseline", gap: 8, marginBottom: 8 }}>
        <span className="stat-value" style={{ margin: 0 }}>
          {money(saved)}
        </span>
        <span className="muted">of {money(target)}</span>
        <strong style={{ marginLeft: "auto" }} className={done ? "status-good" : ""}>
          {done ? (
            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <Check size={15} /> Reached
            </span>
          ) : (
            `${goal.progress_percent}%`
          )}
        </strong>
      </div>
      <Meter value={saved} max={target} label={`${goal.name} progress`} />
      <div className="small" style={{ marginTop: 10, display: "grid", gap: 2 }}>
        {plan && <span className="muted">{plan}</span>}
        {projection && <span className="muted">{projection}</span>}
      </div>
      {editing && (
        <form
          className="form-row"
          style={{ marginTop: 12 }}
          onSubmit={(e) => {
            e.preventDefault();
            void contribute();
          }}
        >
          <input
            className="input"
            type="number"
            step="0.01"
            placeholder="Amount (negative to withdraw)"
            value={contribution}
            onChange={(e) => setContribution(e.target.value)}
            autoFocus
            aria-label="Contribution amount"
          />
          <button className="btn btn-primary btn-sm" disabled={!Number(contribution)}>
            Update
          </button>
        </form>
      )}
      {error && <div style={{ marginTop: 10 }}><ErrorBanner message={error} /></div>}
    </div>
  );
}

export default function GoalsPage() {
  const month = currentMonth();
  const goals = useApi<Goal[]>("/api/budget/goals/");
  const budgets = useApi<Budget[]>("/api/budget/budgets/");
  const categories = useApi<Category[]>("/api/budget/categories/");
  const insights = useApi<Insights>(`/api/budget/insights/?month=${month}`);

  const [goalForm, setGoalForm] = useState({ name: "", target_amount: "", saved_amount: "", target_date: "" });
  const [budgetForm, setBudgetForm] = useState({ category: "", amount: "" });
  const [editingBudget, setEditingBudget] = useState<{ id: number; amount: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const pace = averageMonthlyNet(insights.data);
  const monthBudgets = (budgets.data ?? []).filter((b) => b.month.startsWith(month));
  const spent = new Map((insights.data?.by_category ?? []).map((c) => [c.category_id, Number(c.total)]));
  const categoryName = new Map((categories.data ?? []).map((c) => [c.id, c.name]));
  const unbudgeted = (categories.data ?? []).filter((c) => c.kind === "expense" && !monthBudgets.some((b) => b.category === c.id));

  const totalSaved = (goals.data ?? []).reduce((s, g) => s + Number(g.saved_amount), 0);
  const totalTarget = (goals.data ?? []).reduce((s, g) => s + Number(g.target_amount), 0);
  const totalBudgeted = monthBudgets.reduce((s, b) => s + Number(b.amount), 0);

  const run = async (action: () => Promise<unknown>, after: () => void) => {
    setError(null);
    try {
      await action();
      after();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const addGoal = (e: React.FormEvent) => {
    e.preventDefault();
    void run(
      () =>
        api("/api/budget/goals/", {
          method: "POST",
          body: {
            name: goalForm.name,
            target_amount: goalForm.target_amount,
            saved_amount: goalForm.saved_amount || "0",
            target_date: goalForm.target_date || null,
          },
        }),
      () => {
        setGoalForm({ name: "", target_amount: "", saved_amount: "", target_date: "" });
        goals.reload();
      },
    );
  };

  const addBudget = (e: React.FormEvent) => {
    e.preventDefault();
    void run(
      () => api("/api/budget/budgets/", { method: "POST", body: { category: Number(budgetForm.category), month: `${month}-01`, amount: budgetForm.amount } }),
      () => {
        setBudgetForm({ category: "", amount: "" });
        budgets.reload();
        insights.reload();
      },
    );
  };

  const saveBudget = () => {
    if (!editingBudget) return;
    void run(
      () => api(`/api/budget/budgets/${editingBudget.id}/`, { method: "PATCH", body: { amount: editingBudget.amount } }),
      () => {
        setEditingBudget(null);
        budgets.reload();
      },
    );
  };

  const deleteBudget = (budget: Budget) =>
    void run(() => api(`/api/budget/budgets/${budget.id}/`, { method: "DELETE" }), budgets.reload);

  return (
    <div className="page">
      <div className="page-inner">
        <PageHeader title="Plans & goals" subtitle="Set budgets, track savings goals, and see when you'll get there." />
        {error && <ErrorBanner message={error} />}

        <div className="grid grid-3">
          <StatTile label="Saved toward goals" value={money(totalSaved)} />
          <StatTile label="Still to save" value={money(Math.max(totalTarget - totalSaved, 0))} />
          <StatTile label="Average monthly net (recent)" value={pace === null ? "—" : money(pace)} />
        </div>

        <div className="grid grid-main-side">
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <Card title="Savings goals" subtitle="Progress and projections">
              {goals.loading ? (
                <Skeleton height={120} />
              ) : !goals.data?.length ? (
                <div className="empty small">No goals yet. Add one on the right, like an emergency fund or a trip.</div>
              ) : (
                <div className="grid grid-2">
                  {goals.data.map((g) => (
                    <GoalCard key={g.id} goal={g} pace={pace} onChange={goals.reload} />
                  ))}
                </div>
              )}
            </Card>

            <Card
              title={`Budgets · ${monthLabel(month)}`}
              subtitle={monthBudgets.length ? `${money(totalBudgeted)} budgeted across ${monthBudgets.length} categories` : "Cap your spending per category"}
            >
              {budgets.loading ? (
                <Skeleton height={120} />
              ) : !monthBudgets.length ? (
                <div className="empty small">No budgets for this month yet.</div>
              ) : (
                <div className="list">
                  {monthBudgets.map((b) => {
                    const used = spent.get(b.category) ?? 0;
                    const over = used > Number(b.amount);
                    const isEditing = editingBudget?.id === b.id;
                    return (
                      <div key={b.id} className="list-row" style={{ flexDirection: "column", alignItems: "stretch", gap: 6 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                          <span className="grow" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                            {over && <TriangleAlert size={14} color="var(--critical)" aria-label="Over budget" />}
                            {categoryName.get(b.category) ?? "Category"}
                          </span>
                          {isEditing ? (
                            <>
                              <input
                                className="input"
                                type="number"
                                step="0.01"
                                style={{ width: 120, padding: "5px 8px" }}
                                value={editingBudget.amount}
                                onChange={(e) => setEditingBudget({ id: b.id, amount: e.target.value })}
                                aria-label="Budget amount"
                                autoFocus
                              />
                              <button className="icon-btn" onClick={saveBudget} aria-label="Save budget">
                                <Check size={16} />
                              </button>
                            </>
                          ) : (
                            <>
                              <span className="small tabular">
                                <span className={over ? "status-bad" : ""}>{money(used)}</span>
                                <span className="muted"> / {money(b.amount)}</span>
                              </span>
                              <button className="icon-btn" onClick={() => setEditingBudget({ id: b.id, amount: b.amount })} aria-label="Edit budget">
                                <Pencil size={14} />
                              </button>
                            </>
                          )}
                          <button className="icon-btn" onClick={() => deleteBudget(b)} aria-label="Delete budget">
                            <Trash2 size={14} />
                          </button>
                        </div>
                        <Meter value={used} max={Number(b.amount)} label="Budget used" />
                      </div>
                    );
                  })}
                </div>
              )}
            </Card>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <Card title="New savings goal">
              <form onSubmit={addGoal} style={{ display: "grid", gap: 12 }}>
                <label className="field">
                  Name
                  <input className="input" required placeholder="Emergency fund" value={goalForm.name} onChange={(e) => setGoalForm({ ...goalForm, name: e.target.value })} />
                </label>
                <div className="form-row">
                  <label className="field">
                    Target
                    <input className="input" required type="number" min="1" step="0.01" placeholder="6000" value={goalForm.target_amount} onChange={(e) => setGoalForm({ ...goalForm, target_amount: e.target.value })} />
                  </label>
                  <label className="field">
                    Saved so far
                    <input className="input" type="number" min="0" step="0.01" placeholder="0" value={goalForm.saved_amount} onChange={(e) => setGoalForm({ ...goalForm, saved_amount: e.target.value })} />
                  </label>
                </div>
                <label className="field">
                  Target date (optional)
                  <input className="input" type="date" value={goalForm.target_date} onChange={(e) => setGoalForm({ ...goalForm, target_date: e.target.value })} />
                </label>
                <button className="btn btn-primary">
                  <Plus size={16} /> Add goal
                </button>
              </form>
            </Card>

            <Card title="New budget" subtitle={monthLabel(month)}>
              {!categories.data?.length ? (
                <div className="empty small">Create spending categories under Personal finance first.</div>
              ) : (
                <form onSubmit={addBudget} style={{ display: "grid", gap: 12 }}>
                  <label className="field">
                    Category
                    <select className="select" required value={budgetForm.category} onChange={(e) => setBudgetForm({ ...budgetForm, category: e.target.value })}>
                      <option value="">Choose…</option>
                      {unbudgeted.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    Monthly limit
                    <input className="input" required type="number" min="1" step="0.01" placeholder="300" value={budgetForm.amount} onChange={(e) => setBudgetForm({ ...budgetForm, amount: e.target.value })} />
                  </label>
                  <button className="btn btn-primary" disabled={!unbudgeted.length}>
                    <Plus size={16} /> Add budget
                  </button>
                </form>
              )}
            </Card>
          </div>
        </div>

        <AskAssistant
          questions={[
            "How can I reach my savings goals faster?",
            "Is my emergency fund big enough?",
            "Suggest a realistic monthly budget for me",
          ]}
        />
      </div>
    </div>
  );
}
