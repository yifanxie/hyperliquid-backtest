export type UiRunStatus =
  | "queued"
  | "running"
  | "completed"
  | "completed_with_warnings"
  | "failed"
  | "interrupted"
  | "deleted";

export type BacktestConfig = {
  version: number;
  run_name: string;
  data: {
    mode: "synthetic" | "csv" | "jsonl" | "hyperliquid";
    instruments: string[];
    interval: "1m" | "3m" | "5m" | "15m" | "1h" | "4h" | "1d";
    start: string;
    end: string;
    candles_path?: string | null;
    funding_path?: string | null;
    synthetic?: { start_price: string; bars: number; step: string } | null;
    strict: boolean;
  };
  account: {
    initial_balance: string;
    account_mode: "standard";
    margin_mode: "cross" | "isolated";
    leverage: number;
  };
  strategy: { name: string; params: Record<string, unknown> };
  sizing: { mode: string; value: string; risk_pct?: string | null };
  execution: {
    order_type: "market" | "limit";
    fill_timing: "next_bar_open" | "same_bar_close";
    intrabar_policy: "pessimistic" | "optimistic" | "nearest" | "reject";
    slippage_bps: string;
    end_of_run: "force_close" | "mark_to_market";
    allow_partial_fills: false;
  };
  costs: { maker_fee_bps: string; taker_fee_bps: string; funding: boolean };
  risk: {
    take_profit_pct?: string | null;
    stop_loss_pct?: string | null;
    trailing_stop_pct?: string | null;
    liquidation: boolean;
  };
  outputs: { root: string; formats: string[] };
  seed: number;
};

export type RunDraft = {
  name: string;
  prompt?: string | null;
  strategy_notes?: string | null;
  benchmarks: Array<"BTC" | "ETH">;
  config: BacktestConfig;
};

export type StrategyDefinition = {
  name: string;
  display_name: string;
  description: string;
  documentation: string;
  parameter_schema: {
    properties?: Record<string, { title?: string; type?: string; default?: unknown; enum?: string[]; ui_hidden?: boolean }>;
    required?: string[];
  };
  source_file?: string | null;
  source_file_sha256?: string | null;
  git_revision?: string | null;
  git_dirty: boolean;
};

export type Capabilities = {
  strategies: StrategyDefinition[];
  supported_options: Record<string, unknown>;
  disabled_features: Record<string, unknown>;
  decimal_display_places: number;
};

export type ValidationResponse = {
  ok: boolean;
  canonical_yaml: string;
  display_command: string;
  prompt: string;
  prompt_source: "user" | "generated";
  errors: string[];
  warnings: string[];
};

export type RunRecord = {
  execution_id: string;
  name: string;
  status: UiRunStatus;
  created_at_ms: number;
  started_at_ms?: number | null;
  completed_at_ms?: number | null;
  prompt: string;
  prompt_source: "user" | "generated";
  strategy_notes?: string | null;
  benchmarks: string[];
  config: BacktestConfig;
  command: string[];
  display_command: string;
  engine_run_id?: string | null;
  runtime_root: string;
  artifact_root?: string | null;
  summary?: Record<string, unknown> | null;
  warnings: string[];
  errors: string[];
  artifacts?: Array<{ name: string; path: string; content_type: string }>;
  comment?: { body: string; updated_at_ms: number } | null;
  series?: Array<{ series_id: string; name: string; unit: string; columns: string[] }>;
};

export type LegacyCandidate = {
  source_key: string;
  engine_run_id: string;
  name: string;
  status: string;
  created_at_ms: number;
  completed_at_ms?: number | null;
  source_folder: string;
  artifact_count: number;
  has_config: boolean;
  has_prompt: boolean;
  imported: boolean;
  execution_id?: string | null;
  ui_name?: string | null;
};

export type LegacyFolder = {
  name: string;
  path: string;
  run_count: number;
};

export type LegacyImportResponse = {
  imported: number;
  already_imported: number;
  not_found?: string[];
  runs: Array<{
    execution_id: string;
    name: string;
    engine_run_id: string;
    source_key?: string;
    already_imported: boolean;
  }>;
  message?: string;
};

export type ChartResponse = {
  execution_id: string;
  start_ms: number | null;
  end_ms: number | null;
  timezone: "UTC";
  max_points: number;
  series: Array<{
    id: string;
    label: string;
    unit: string;
    render: "line" | "step-end";
    carry_forward: boolean;
    downsampled: boolean;
    points: Array<{ timestamp: number; value: string | number | null }>;
  }>;
};
