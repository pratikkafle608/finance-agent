export type User = { id: number; username: string; first_name: string; is_staff: boolean };

export type AccountType = "checking" | "savings" | "credit_card" | "investment" | "cash" | "other";

export type Account = {
  id: number;
  name: string;
  institution: string;
  account_type: AccountType;
  currency: string;
  current_balance: string;
  is_active: boolean;
};

export type Category = { id: number; name: string; kind: "income" | "expense"; parent: number | null };

export type Rule = {
  id: number;
  category: number;
  match_type: "contains" | "regex";
  pattern: string;
  priority: number;
  is_active: boolean;
};

export type Transaction = {
  id: number;
  account: number;
  date: string;
  time: string | null;
  description: string;
  merchant: string;
  amount: string;
  category: number | null;
  /** how the category was chosen; "" when uncategorized */
  category_source: "" | "manual" | "rule" | "history" | "keyword" | "model";
  source: "manual" | "csv_import" | "recurring";
  /** fixed = same every period (rent); variable = changes (groceries); "" for income */
  cost_type: "" | "fixed" | "variable";
  /** id of the recurring payment that produced it, if any */
  recurring: number | null;
};

export type Budget = { id: number; category: number; month: string; amount: string };

export type Goal = {
  id: number;
  name: string;
  target_amount: string;
  saved_amount: string;
  target_date: string | null;
  progress_percent: number;
};

export type ImportResult = {
  created: number;
  duplicates: number;
  categorized: number;
  skipped: number;
  errors: string[];
  /** role ("date", "amount", ...) -> the CSV header it was read from */
  columns: Record<string, string>;
};

export type Insights = {
  month: string;
  income: string;
  expenses: string;
  net: string;
  previous_month_expenses: string;
  by_category: { category_id: number | null; name: string; total: string; count: number; budget: string | null }[];
  budgets: { category_id: number; name: string; budgeted: string; spent: string; over: boolean }[];
  daily: { date: string; expenses: string }[];
  trend: { month: string; income: string; expenses: string }[];
  top_merchants: { description: string; total: string; count: number }[];
};

export type SymbolQuote = {
  id: number;
  ticker: string;
  name: string;
  asset_type: "stock" | "etf" | "crypto" | "index";
  currency: string;
  last_price: string | null;
  last_price_change: string | null;
  last_price_change_percent: string | null;
  last_quote_at: string | null;
};

export type WatchlistItem = { id: number; symbol: SymbolQuote; notes: string; added_at: string };

export type NewsItem = {
  id: number;
  title: string;
  url: string;
  source: string;
  published_at: string | null;
  summary: string;
};

export type HistoryRange = "5d" | "1mo" | "6mo" | "1y";

export type PriceHistory = { ticker: string; range: HistoryRange; points: { t: string; close: number }[] };

/** Rates are fractions (0.12 = 12%); null when there's too little history. */
export type StockAnalysis = {
  ticker: string;
  as_of: string;
  benchmark: string;
  risk: {
    start: string;
    end: string;
    total_return: number;
    annualized_return: number;
    volatility: number;
    max_drawdown: number;
    max_drawdown_peak: string;
    max_drawdown_trough: string;
    sharpe: number | null;
    beta: number | null;
    correlation: number | null;
    risk_free_rate: number;
  };
  indicators: Record<"close" | "sma50" | "sma200" | "rsi" | "macd" | "macd_signal" | "macd_hist" | "bb_upper" | "bb_middle" | "bb_lower", number | null>;
  signals: { name: string; reading: string; tone: "good" | "bad" | "warn" | "neutral" }[];
  series: { t: string; close: number; sma50: number | null; sma200: number | null; bb_upper: number | null; bb_lower: number | null }[];
};

/** A person or fund (by SEC CIK) the user gets filing alerts for. */
export type TrackedFiler = { id: number; cik: string; name: string; added_at: string };

export type EntityMatch = { cik: string; name: string };

/** A Form 4 (insider trade) or Schedule 13D (5%+ stake), parsed from EDGAR. */
export type Filing = {
  id: number;
  accession_no: string;
  form: string;
  filed_on: string | null;
  filer_name: string;
  issuer_name: string;
  issuer_ticker: string;
  url: string;
  facts: string[];
  parsed_at: string | null;
  detected_at: string;
};

export type FilingAlert = { id: number; filing: Filing; created_at: string; read_at: string | null };
