import { useMemo, useRef, useState } from "react";
import { Check, Pencil, Plus, Search, Sparkles, Trash2, Upload, X } from "lucide-react";
import { api } from "../api/client";
import type { Account, AccountType, Category, ImportResult, Rule, Transaction } from "../api/types";
import { useApi } from "../lib/useApi";
import { currentMonth, money, monthLabel, shiftMonth } from "../lib/format";
import { AskAssistant, Card, ErrorBanner, PageHeader, Skeleton } from "../components/ui";

// Shown under automatically chosen categories so they're easy to spot and correct.
const CATEGORY_SOURCE_LABEL: Record<Transaction["category_source"], string> = {
  "": "",
  manual: "",
  rule: "by your rule",
  history: "same merchant as before",
  keyword: "recognized merchant",
  model: "predicted · check me",
};

const ACCOUNT_TYPES: { value: AccountType; label: string }[] = [
  { value: "checking", label: "Checking" },
  { value: "savings", label: "Savings" },
  { value: "credit_card", label: "Credit card" },
  { value: "investment", label: "Investment" },
  { value: "cash", label: "Cash" },
  { value: "other", label: "Other" },
];
const typeLabel = (t: AccountType) => ACCOUNT_TYPES.find((a) => a.value === t)?.label ?? t;

/** Credit card balances are amounts owed. */
const isLiability = (a: Account) => a.account_type === "credit_card";

function monthRange(month: string) {
  const [y, m] = month.split("-").map(Number);
  const last = new Date(y, m, 0).getDate();
  return { from: `${month}-01`, to: `${month}-${String(last).padStart(2, "0")}` };
}

function CsvImport({ accounts, onImported }: { accounts: Account[]; onImported: () => void }) {
  const [accountId, setAccountId] = useState<string>("");
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const target = accountId || String(accounts[0]?.id ?? "");

  const upload = async (file: File) => {
    if (!target) return;
    setBusy(true);
    setError(null);
    setResult(null);
    const form = new FormData();
    form.append("account", target);
    form.append("file", file);
    try {
      setResult(await api<ImportResult>("/api/budget/transactions/import_csv/", { method: "POST", body: form }));
      onImported();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed.");
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };

  return (
    <Card title="Import bank CSV" subtitle="Any bank export: columns, date formats and signs are detected automatically">
      {!accounts.length ? (
        <div className="empty small">Add an account first.</div>
      ) : (
        <div style={{ display: "grid", gap: 12 }}>
          <label className="field">
            Into account
            <select className="select" value={target} onChange={(e) => setAccountId(e.target.value)}>
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <div
            className={`dropzone${drag ? " drag" : ""}`}
            role="button"
            tabIndex={0}
            onClick={() => input.current?.click()}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setDrag(true);
            }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDrag(false);
              const file = e.dataTransfer.files[0];
              if (file) void upload(file);
            }}
          >
            <Upload size={22} color="var(--accent)" />
            <div style={{ marginTop: 6, fontWeight: 600 }}>{busy ? "Importing…" : "Drop a CSV here or click to choose"}</div>
            <div className="small muted">Re-importing the same file is safe: duplicates are skipped.</div>
            <input
              ref={input}
              type="file"
              accept=".csv,.tsv,.txt,text/csv"
              hidden
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void upload(file);
              }}
            />
          </div>
          {error && <ErrorBanner message={error} />}
          {result && (
            <div className="small" role="status">
              <div>
                <strong className="status-good">{result.created} imported</strong> · {result.categorized} auto-categorized ·{" "}
                {result.duplicates} duplicates skipped
              </div>
              {Object.keys(result.columns).length > 0 && (
                <div className="muted" style={{ marginTop: 4 }}>
                  Read{" "}
                  {Object.entries(result.columns)
                    .map(([role, header]) => `${role} from "${header}"`)
                    .join(", ")}
                </div>
              )}
              {result.errors.length > 0 && (
                <details style={{ marginTop: 6 }}>
                  <summary className="status-warn" style={{ cursor: "pointer" }}>
                    {result.created || result.skipped ? `${result.skipped} rows skipped` : "Could not import this file"}
                  </summary>
                  <ul className="muted" style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                    {result.errors.map((err) => (
                      <li key={err}>{err}</li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

const REPEAT_OPTIONS = [
  { value: "once", label: "One time" },
  { value: "", label: "Auto (by type of cost)" },
  { value: "weekly", label: "Weekly" },
  { value: "biweekly", label: "Every two weeks" },
  { value: "monthly", label: "Monthly" },
  { value: "yearly", label: "Yearly" },
];

function todayISO() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function AddTransactionForm({
  accounts,
  categories,
  onSaved,
  onCancel,
}: {
  accounts: Account[];
  categories: Category[];
  onSaved: () => void;
  onCancel: () => void;
}) {
  const blank = { kind: "expense", description: "", amount: "", date: todayISO(), account: "", category: "", frequency: "once", cost_type: "" };
  const [form, setForm] = useState(blank);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (patch: Partial<typeof blank>) => setForm((f) => ({ ...f, ...patch }));
  const account = form.account || String(accounts[0]?.id ?? "");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const amount = Math.abs(Number(form.amount));
      await api("/api/budget/transactions/", {
        method: "POST",
        body: {
          account: Number(account),
          date: form.date,
          description: form.description.trim(),
          amount: (form.kind === "expense" ? -amount : amount).toFixed(2),
          category: form.category ? Number(form.category) : null,
          frequency: form.frequency,
          cost_type: form.kind === "expense" ? form.cost_type : "",
        },
      });
      setForm({ ...blank, date: form.date, account });
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't save the transaction.");
    } finally {
      setSaving(false);
    }
  };

  if (!accounts.length) {
    return <div className="empty">Add an account above before adding transactions.</div>;
  }

  return (
    <form onSubmit={submit} style={{ marginBottom: 16 }} aria-label="Add transaction">
      {error && <ErrorBanner message={error} />}
      <div className="form-row" style={{ flexWrap: "wrap" }}>
        <label className="field" style={{ flex: "0 1 130px" }}>
          Type
          <select className="select" value={form.kind} onChange={(e) => set({ kind: e.target.value })}>
            <option value="expense">Expense</option>
            <option value="income">Income</option>
          </select>
        </label>
        <label className="field" style={{ flex: "2 1 220px" }}>
          Description
          <input className="input" required maxLength={255} placeholder="e.g. Netflix subscription" value={form.description} onChange={(e) => set({ description: e.target.value })} />
        </label>
        <label className="field" style={{ flex: "0 1 120px" }}>
          Amount
          <input className="input" required type="number" min="0.01" step="0.01" placeholder="0.00" value={form.amount} onChange={(e) => set({ amount: e.target.value })} />
        </label>
        <label className="field" style={{ flex: "0 1 150px" }}>
          Date
          <input className="input" required type="date" value={form.date} onChange={(e) => set({ date: e.target.value })} />
        </label>
      </div>
      <div className="form-row" style={{ flexWrap: "wrap", marginTop: 10 }}>
        <label className="field" style={{ flex: "1 1 160px" }}>
          Account
          <select className="select" value={account} onChange={(e) => set({ account: e.target.value })}>
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field" style={{ flex: "1 1 160px" }}>
          Category
          <select className="select" value={form.category} onChange={(e) => set({ category: e.target.value })}>
            <option value="">Auto-detect</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field" style={{ flex: "1 1 170px" }}>
          Repeats
          <select className="select" value={form.frequency} onChange={(e) => set({ frequency: e.target.value })}>
            {REPEAT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        {form.kind === "expense" && (
          <label className="field" style={{ flex: "1 1 140px" }}>
            Cost type
            <select className="select" value={form.cost_type} onChange={(e) => set({ cost_type: e.target.value })}>
              <option value="">Auto</option>
              <option value="fixed">Fixed</option>
              <option value="variable">Variable</option>
            </select>
          </label>
        )}
        <button className="btn btn-primary" disabled={saving}>
          <Plus size={16} /> {saving ? "Saving…" : "Save"}
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          Close
        </button>
      </div>
    </form>
  );
}

export default function FinancePage() {
  const accounts = useApi<Account[]>("/api/accounts/");
  const categories = useApi<Category[]>("/api/budget/categories/");
  const rules = useApi<Rule[]>("/api/budget/rules/");
  const [month, setMonth] = useState(currentMonth());
  const [accountFilter, setAccountFilter] = useState("");
  const [query, setQuery] = useState("");
  const { from, to } = monthRange(month);
  const txPath = `/api/budget/transactions/?date_from=${from}&date_to=${to}${accountFilter ? `&account=${accountFilter}` : ""}`;
  const transactions = useApi<Transaction[]>(txPath);

  const [accountForm, setAccountForm] = useState({ name: "", account_type: "checking" as AccountType, current_balance: "" });
  const [editing, setEditing] = useState<{ id: number; balance: string } | null>(null);
  const [newCategory, setNewCategory] = useState("");
  const [ruleForm, setRuleForm] = useState({ pattern: "", category: "" });
  const [error, setError] = useState<string | null>(null);

  const accountList = accounts.data ?? [];
  const active = accountList.filter((a) => a.is_active);
  const assets = active.filter((a) => !isLiability(a)).reduce((s, a) => s + Number(a.current_balance), 0);
  const liabilities = active.filter(isLiability).reduce((s, a) => s + Math.abs(Number(a.current_balance)), 0);
  const accountName = new Map(accountList.map((a) => [a.id, a.name]));

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (transactions.data ?? []).filter((t) => !q || t.description.toLowerCase().includes(q));
  }, [transactions.data, query]);

  const run = async (action: () => Promise<unknown>, after?: () => void) => {
    setError(null);
    try {
      await action();
      after?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const addAccount = (e: React.FormEvent) => {
    e.preventDefault();
    void run(
      () => api("/api/accounts/", { method: "POST", body: { ...accountForm, current_balance: accountForm.current_balance || "0" } }),
      () => {
        setAccountForm({ name: "", account_type: "checking", current_balance: "" });
        accounts.reload();
      },
    );
  };

  const saveBalance = () =>
    editing &&
    void run(() => api(`/api/accounts/${editing.id}/`, { method: "PATCH", body: { current_balance: editing.balance } }), () => {
      setEditing(null);
      accounts.reload();
    });

  const [adding, setAdding] = useState(false);
  const [autoStatus, setAutoStatus] = useState<string | null>(null);
  const autoCategorize = () =>
    void run(
      async () => {
        setAutoStatus("Categorizing…");
        const r = await api<{ checked: number; categorized: number }>("/api/budget/transactions/auto_categorize/", {
          method: "POST",
          body: {},
        });
        setAutoStatus(r.checked ? `Categorized ${r.categorized} of ${r.checked} uncategorized` : "Nothing left to categorize");
      },
      () => {
        transactions.reload();
        categories.reload();
      },
    );

  const recategorize = (tx: Transaction, category: string) =>
    void run(
      () => api(`/api/budget/transactions/${tx.id}/`, { method: "PATCH", body: { category: category ? Number(category) : null } }),
      transactions.reload,
    );

  const addCategory = (e: React.FormEvent) => {
    e.preventDefault();
    void run(() => api("/api/budget/categories/", { method: "POST", body: { name: newCategory.trim() } }), () => {
      setNewCategory("");
      categories.reload();
    });
  };

  const addRule = (e: React.FormEvent) => {
    e.preventDefault();
    void run(
      () => api("/api/budget/rules/", { method: "POST", body: { pattern: ruleForm.pattern.trim(), category: Number(ruleForm.category) } }),
      () => {
        setRuleForm({ pattern: "", category: "" });
        rules.reload();
      },
    );
  };

  return (
    <div className="page">
      <div className="page-inner">
        <PageHeader title="Personal finance" subtitle="Accounts, transactions and how they're categorized." />
        {error && <ErrorBanner message={error} />}

        <div className="grid grid-main-side">
          <Card title="Net worth" subtitle="Assets minus credit card balances">
            {accounts.loading ? (
              <Skeleton height={56} width={260} />
            ) : (
              <>
                <div className="hero-value">{money(assets - liabilities)}</div>
                <div style={{ display: "flex", gap: 24, marginTop: 10 }} className="small">
                  <span>
                    <span className="muted">Assets </span>
                    <strong className="tabular">{money(assets)}</strong>
                  </span>
                  <span>
                    <span className="muted">Owed </span>
                    <strong className="tabular">{money(liabilities)}</strong>
                  </span>
                </div>
              </>
            )}
            <div className="list" style={{ marginTop: 16 }}>
              {accountList.map((a) => (
                <div className="list-row" key={a.id}>
                  <div className="grow">
                    <div className="truncate" style={{ fontWeight: 600 }}>
                      {a.name}
                    </div>
                    <div className="muted small">
                      {typeLabel(a.account_type)}
                      {a.institution ? ` · ${a.institution}` : ""}
                    </div>
                  </div>
                  {editing?.id === a.id ? (
                    <>
                      <input
                        className="input"
                        type="number"
                        step="0.01"
                        style={{ width: 130, padding: "5px 8px" }}
                        value={editing.balance}
                        onChange={(e) => setEditing({ id: a.id, balance: e.target.value })}
                        onKeyDown={(e) => e.key === "Enter" && saveBalance()}
                        aria-label={`${a.name} balance`}
                        autoFocus
                      />
                      <button className="icon-btn" onClick={() => saveBalance()} aria-label="Save balance">
                        <Check size={16} />
                      </button>
                      <button className="icon-btn" onClick={() => setEditing(null)} aria-label="Cancel">
                        <X size={16} />
                      </button>
                    </>
                  ) : (
                    <>
                      <strong className="tabular">{money(a.current_balance, a.currency)}</strong>
                      <button className="icon-btn" onClick={() => setEditing({ id: a.id, balance: a.current_balance })} aria-label={`Edit ${a.name} balance`}>
                        <Pencil size={14} />
                      </button>
                    </>
                  )}
                </div>
              ))}
            </div>
            <form className="form-row" onSubmit={addAccount} style={{ marginTop: 14 }}>
              <label className="field">
                New account
                <input className="input" required placeholder="e.g. Chase Checking" value={accountForm.name} onChange={(e) => setAccountForm({ ...accountForm, name: e.target.value })} />
              </label>
              <label className="field" style={{ flex: "0 1 150px" }}>
                Type
                <select className="select" value={accountForm.account_type} onChange={(e) => setAccountForm({ ...accountForm, account_type: e.target.value as AccountType })}>
                  {ACCOUNT_TYPES.map((t) => (
                    <option key={t.value} value={t.value}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field" style={{ flex: "0 1 130px" }}>
                Balance
                <input className="input" type="number" step="0.01" placeholder="0.00" value={accountForm.current_balance} onChange={(e) => setAccountForm({ ...accountForm, current_balance: e.target.value })} />
              </label>
              <button className="btn btn-primary">
                <Plus size={16} /> Add
              </button>
            </form>
          </Card>

          <CsvImport
            accounts={active}
            onImported={() => {
              transactions.reload();
              categories.reload();
            }}
          />
        </div>

        <Card
          title="Transactions"
          subtitle={`${visible.length} in ${monthLabel(month)}`}
          actions={
            <div className="form-row" style={{ flexWrap: "wrap", justifyContent: "flex-end" }}>
              <div style={{ position: "relative" }}>
                <Search size={15} style={{ position: "absolute", left: 10, top: 11, color: "var(--muted)" }} />
                <input className="input" style={{ paddingLeft: 32, width: 190 }} placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search transactions" />
              </div>
              <select className="select" style={{ width: 170 }} value={accountFilter} onChange={(e) => setAccountFilter(e.target.value)} aria-label="Filter by account">
                <option value="">All accounts</option>
                {accountList.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
              <button className="btn btn-primary" onClick={() => setAdding((v) => !v)} aria-expanded={adding} aria-label="Add transaction">
                <Plus size={16} /> Add
              </button>
              <button className="btn" onClick={autoCategorize} title="Categorize uncategorized transactions from their descriptions">
                <Sparkles size={15} /> Auto-categorize
              </button>
              <div className="month-picker">
                <button className="icon-btn" onClick={() => setMonth(shiftMonth(month, -1))} aria-label="Previous month">
                  ‹
                </button>
                <span style={{ minWidth: 110 }}>{monthLabel(month)}</span>
                <button className="icon-btn" onClick={() => setMonth(shiftMonth(month, 1))} disabled={month === currentMonth()} aria-label="Next month">
                  ›
                </button>
              </div>
            </div>
          }
        >
          {adding && (
            <AddTransactionForm
              accounts={active}
              categories={categories.data ?? []}
              onSaved={() => {
                transactions.reload();
                categories.reload();
              }}
              onCancel={() => setAdding(false)}
            />
          )}
          {autoStatus && (
            <div className="small muted" role="status" style={{ marginBottom: 8 }}>
              {autoStatus}
            </div>
          )}
          {transactions.loading && !transactions.data ? (
            <Skeleton height={200} />
          ) : !visible.length ? (
            <div className="empty">No transactions{query ? " match your search" : " this month"}.</div>
          ) : (
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Description</th>
                    <th>Account</th>
                    <th>Category</th>
                    <th className="num">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((t) => {
                    const amount = Number(t.amount);
                    return (
                      <tr key={t.id}>
                        <td className="tabular muted">
                          {new Date(`${t.date}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" })}
                          {t.time && (
                            <div className="small">
                              {new Date(`${t.date}T${t.time}`).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}
                            </div>
                          )}
                        </td>
                        <td>
                          {t.description}
                          {(t.cost_type || t.recurring) && (
                            <div className="small muted">
                              {[t.cost_type && `${t.cost_type} cost`, t.recurring ? "recurring" : ""].filter(Boolean).join(" · ")}
                            </div>
                          )}
                        </td>
                        <td className="muted small">{accountName.get(t.account)}</td>
                        <td>
                          <select
                            className="select"
                            style={{ padding: "4px 8px", minWidth: 140, background: "transparent" }}
                            value={t.category ?? ""}
                            onChange={(e) => recategorize(t, e.target.value)}
                            aria-label={`Category for ${t.description}`}
                          >
                            <option value="">Uncategorized</option>
                            {(categories.data ?? []).map((c) => (
                              <option key={c.id} value={c.id}>
                                {c.name}
                              </option>
                            ))}
                          </select>
                          {t.category && CATEGORY_SOURCE_LABEL[t.category_source] && (
                            <div className="small muted" style={{ marginTop: 2 }}>
                              {CATEGORY_SOURCE_LABEL[t.category_source]}
                            </div>
                          )}
                        </td>
                        <td className={`num ${amount > 0 ? "status-good" : ""}`}>
                          {amount > 0 ? "+" : "−"}
                          {money(Math.abs(amount))}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="Categories & auto-categorization rules" subtitle="Rules run first. Otherwise categories come from merchants you've categorized, known merchants, then a model trained on your choices. Changing one transaction's category applies it to the rest from that merchant.">
          <div className="grid grid-2">
            <div>
              <div className="list">
                {(categories.data ?? []).map((c) => {
                  const own = (rules.data ?? []).filter((r) => r.category === c.id);
                  return (
                    <div className="list-row" key={c.id} style={{ alignItems: "flex-start" }}>
                      <div className="grow">
                        <div style={{ fontWeight: 600 }}>{c.name}</div>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                          {own.length ? (
                            own.map((r) => (
                              <span className="chip" key={r.id}>
                                “{r.pattern}”
                                <button
                                  className="icon-btn"
                                  style={{ width: 18, height: 18 }}
                                  aria-label={`Delete rule ${r.pattern}`}
                                  onClick={() => void run(() => api(`/api/budget/rules/${r.id}/`, { method: "DELETE" }), rules.reload)}
                                >
                                  <X size={12} />
                                </button>
                              </span>
                            ))
                          ) : (
                            <span className="muted small">No rules</span>
                          )}
                        </div>
                      </div>
                      <button
                        className="icon-btn"
                        aria-label={`Delete category ${c.name}`}
                        onClick={() =>
                          window.confirm(`Delete "${c.name}"? Its transactions become uncategorized.`) &&
                          void run(() => api(`/api/budget/categories/${c.id}/`, { method: "DELETE" }), () => {
                            categories.reload();
                            rules.reload();
                            transactions.reload();
                          })
                        }
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  );
                })}
                {!categories.data?.length && <div className="empty small">No categories yet.</div>}
              </div>
            </div>
            <div style={{ display: "grid", gap: 16, alignContent: "start" }}>
              <form className="form-row" onSubmit={addCategory}>
                <label className="field">
                  New category
                  <input className="input" required placeholder="Groceries" value={newCategory} onChange={(e) => setNewCategory(e.target.value)} />
                </label>
                <button className="btn">
                  <Plus size={16} /> Add
                </button>
              </form>
              <form className="form-row" onSubmit={addRule}>
                <label className="field">
                  When description contains
                  <input className="input" required placeholder="whole foods" value={ruleForm.pattern} onChange={(e) => setRuleForm({ ...ruleForm, pattern: e.target.value })} />
                </label>
                <label className="field">
                  Categorize as
                  <select className="select" required value={ruleForm.category} onChange={(e) => setRuleForm({ ...ruleForm, category: e.target.value })}>
                    <option value="">Choose…</option>
                    {(categories.data ?? []).map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </label>
                <button className="btn">
                  <Plus size={16} /> Add rule
                </button>
              </form>
              <p className="muted small" style={{ margin: 0 }}>
                Rules apply to future imports. Fix past transactions with the category dropdown in the table above.
              </p>
            </div>
          </div>
        </Card>

        <AskAssistant questions={["Am I saving enough of my income?", "Should I pay down my credit card or save first?", "Show my recent transactions"]} />
      </div>
    </div>
  );
}
