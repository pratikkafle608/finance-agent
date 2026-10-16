const currencyFormatters = new Map<string, Intl.NumberFormat>();

export function money(value: string | number | null | undefined, currency = "USD", compact = false): string {
  const number = typeof value === "string" ? Number(value) : value ?? 0;
  const key = `${currency}|${compact}`;
  if (!currencyFormatters.has(key)) {
    currencyFormatters.set(
      key,
      new Intl.NumberFormat("en-US", {
        style: "currency",
        currency,
        notation: compact ? "compact" : "standard",
        maximumFractionDigits: compact ? 1 : 2,
      }),
    );
  }
  return currencyFormatters.get(key)!.format(Number.isFinite(number) ? number : 0);
}

export function percent(value: string | number | null | undefined, digits = 2): string {
  const number = Number(value ?? 0);
  return `${Math.abs(number).toFixed(digits)}%`;
}

export function monthLabel(month: string): string {
  const [year, m] = month.split("-").map(Number);
  return new Date(year, m - 1, 1).toLocaleDateString("en-US", { month: "long", year: "numeric" });
}

export function shortMonth(month: string): string {
  const [year, m] = month.split("-").map(Number);
  return new Date(year, m - 1, 1).toLocaleDateString("en-US", { month: "short" });
}

export function shiftMonth(month: string, delta: number): string {
  const [year, m] = month.split("-").map(Number);
  const date = new Date(year, m - 1 + delta, 1);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

export function currentMonth(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

export function relativeTime(iso: string | null): string {
  if (!iso) return "";
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export const INTENT_LABELS: Record<string, string> = {
  financial_advice: "Your full financial picture",
  market: "Market data",
  budget_status: "Budgets",
  account_balance: "Account balances",
  spending_summary: "Spending",
  transaction_search: "Recent transactions",
  add_transaction: "Adding a transaction",
  update_transaction: "Updating a transaction",
};
