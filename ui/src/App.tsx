import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import * as echarts from "echarts";
import { Copy, Download, FolderOpen, Play, RefreshCw, Save, Trash2, Upload } from "lucide-react";
import {
  bootstrapSession,
  createDeleteIntent,
  createRun,
  deleteRun,
  formatDecimal,
  getLegacyCandidates,
  getChart,
  getCloneDraft,
  getRun,
  importLegacyRuns,
  listRuns,
  saveComment,
  uploadSeries,
  utc,
  validateRun
} from "./api";
import type { BacktestConfig, ChartResponse, LegacyCandidate, LegacyFolder, RunDraft, RunRecord, StrategyDefinition, ValidationResponse } from "./types";

const btc = "hyperliquid:mainnet:perp:default:BTC";
const eth = "hyperliquid:mainnet:perp:default:ETH";

const defaultConfig: BacktestConfig = {
  version: 1,
  run_name: "",
  data: {
    mode: "synthetic",
    instruments: [btc],
    interval: "1m",
    start: "2026-01-01T00:00:00Z",
    end: "2026-01-01T01:00:00Z",
    candles_path: null,
    funding_path: null,
    synthetic: { start_price: "100", bars: 60, step: "0" },
    strict: false
  },
  account: { initial_balance: "10000", account_mode: "standard", margin_mode: "cross", leverage: 1 },
  strategy: { name: "buy_and_hold", params: { side: "long" } },
  sizing: { mode: "fixed_notional", value: "100", risk_pct: null },
  execution: {
    order_type: "market",
    fill_timing: "next_bar_open",
    intrabar_policy: "pessimistic",
    slippage_bps: "0",
    end_of_run: "force_close",
    allow_partial_fills: false
  },
  costs: { maker_fee_bps: "1.5", taker_fee_bps: "4.5", funding: true },
  risk: { take_profit_pct: null, stop_loss_pct: null, trailing_stop_pct: null, liquidation: true },
  outputs: { root: "server-managed", formats: ["jsonl"] },
  seed: 1
};

const defaultDraft: RunDraft = {
  name: "",
  prompt: "",
  strategy_notes: "",
  benchmarks: ["BTC", "ETH"],
  config: defaultConfig
};

export default function App() {
  const queryClient = useQueryClient();
  const session = useQuery({ queryKey: ["session"], queryFn: bootstrapSession });
  const runs = useQuery({ queryKey: ["runs"], queryFn: listRuns, refetchInterval: 3000 });
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [view, setView] = useState<"new" | "history">("new");
  const [selectedLegacyFolder, setSelectedLegacyFolder] = useState("");
  const [selectedLegacyKeys, setSelectedLegacyKeys] = useState<string[]>([]);
  const legacyCandidates = useQuery({
    queryKey: ["legacy-candidates", selectedLegacyFolder],
    queryFn: () => getLegacyCandidates(selectedLegacyFolder),
    enabled: view === "history"
  });
  const capabilities = session.data?.capabilities;

  const form = useForm<RunDraft>({ defaultValues: defaultDraft });
  const registerAny = form.register as any;
  const [instrumentText, setInstrumentText] = useState(defaultConfig.data.instruments.join("\n"));
  const [validation, setValidation] = useState<Awaited<ReturnType<typeof validateRun>> | null>(null);
  const selectedStrategyName = form.watch("config.strategy.name");

  const selectedStrategy = useMemo(
    () => capabilities?.strategies.find((strategy) => strategy.name === selectedStrategyName),
    [capabilities, selectedStrategyName]
  );

  const validateMutation = useMutation({
    mutationFn: validateRun,
    onSuccess: setValidation
  });

  const createMutation = useMutation({
    mutationFn: createRun,
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      setSelectedRunId(result.execution_id);
      setView("history");
    }
  });

  const importLegacyMutation = useMutation({
    mutationFn: (sourceKeys?: string[]) => importLegacyRuns(sourceKeys, selectedLegacyFolder),
    onSuccess: (result) => {
      setSelectedLegacyKeys([]);
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      void queryClient.invalidateQueries({ queryKey: ["legacy-candidates"] });
      const firstRun = result.runs[0];
      if (firstRun) setSelectedRunId(firstRun.execution_id);
    }
  });

  function currentDraft(): RunDraft {
    const draft = form.getValues();
    draft.config.data.instruments = instrumentText.split(/\s|,/).map((value) => value.trim()).filter(Boolean);
    draft.config.run_name = draft.name;
    draft.config.outputs.root = "server-managed";
    draft.config.execution.allow_partial_fills = false;
    return draft;
  }

  function setStrategy(strategy: StrategyDefinition) {
    const params: Record<string, unknown> = {};
    Object.entries(strategy.parameter_schema.properties ?? {}).forEach(([key, schema]) => {
      if (schema.ui_hidden) return;
      if (schema.default !== undefined) params[key] = schema.default;
      else if (schema.enum?.length) params[key] = schema.enum[0];
      else params[key] = "";
    });
    form.setValue("config.strategy.name", strategy.name);
    form.setValue("config.strategy.params", params);
  }

  async function copyRun(executionId: string) {
    const draft = await getCloneDraft(executionId);
    form.reset(draft);
    setInstrumentText(draft.config.data.instruments.join("\n"));
    setValidation(null);
    setView("new");
  }

  useEffect(() => {
    setSelectedLegacyKeys([]);
  }, [selectedLegacyFolder]);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">HL</span>
          <span>Backtest Bench</span>
        </div>
        <button className={view === "new" ? "nav active" : "nav"} onClick={() => setView("new")}>New Run</button>
        <button className={view === "history" ? "nav active" : "nav"} onClick={() => setView("history")}>History</button>
        <button className="nav muted" onClick={() => void runs.refetch()}>
          <RefreshCw size={16} /> Refresh
        </button>
      </aside>

      <main className="workspace">
        {session.isLoading && <div className="status-line">Loading session...</div>}
        {session.error && <div className="error-line">{String(session.error.message)}</div>}

        {view === "new" && capabilities && (
          <form
            className="new-run-grid"
            onSubmit={form.handleSubmit(() => createMutation.mutate(currentDraft()))}
          >
            <section className="panel wide">
              <div className="panel-title">
                <h2>Run Setup</h2>
                <div className="button-row">
                  <button type="button" className="secondary" onClick={() => validateMutation.mutate(currentDraft())}>
                    <Save size={16} /> Validate
                  </button>
                  <button type="submit">
                    <Play size={16} /> Queue Run
                  </button>
                </div>
              </div>
              <div className="field-grid three">
                <label>Name<input {...form.register("name", { required: true })} placeholder="weekly-btc-baseline" /></label>
                <label>Prompt<textarea {...form.register("prompt")} rows={3} /></label>
                <label>Strategy Notes<textarea {...form.register("strategy_notes")} rows={3} /></label>
              </div>
            </section>

            <section className="panel">
              <h2>Data</h2>
              <div className="field-grid">
                <label>Mode<select {...form.register("config.data.mode")}>
                  <option value="synthetic">synthetic</option>
                  <option value="csv">csv</option>
                  <option value="jsonl">jsonl</option>
                  <option value="hyperliquid">hyperliquid</option>
                </select></label>
                <label>Interval<select {...form.register("config.data.interval")}>
                  {["1m", "3m", "5m", "15m", "1h", "4h", "1d"].map((value) => <option key={value} value={value}>{value}</option>)}
                </select></label>
                <label>Start<input {...form.register("config.data.start")} /></label>
                <label>End<input {...form.register("config.data.end")} /></label>
                <label className="span2">Instruments<textarea value={instrumentText} onChange={(event) => setInstrumentText(event.target.value)} rows={4} /></label>
                <label>Candles Path<input {...form.register("config.data.candles_path")} /></label>
                <label>Funding Path<input {...form.register("config.data.funding_path")} /></label>
                <label>Synthetic Start<input {...form.register("config.data.synthetic.start_price")} /></label>
                <label>Synthetic Bars<input type="number" {...form.register("config.data.synthetic.bars", { valueAsNumber: true })} /></label>
                <label>Synthetic Step<input {...form.register("config.data.synthetic.step")} /></label>
                <label className="check"><input type="checkbox" {...form.register("config.data.strict")} /> Strict data</label>
              </div>
            </section>

            <section className="panel">
              <h2>Account</h2>
              <div className="field-grid">
                <label>Starting USDC<input {...form.register("config.account.initial_balance")} /></label>
                <label>Margin<select {...form.register("config.account.margin_mode")}>
                  <option value="cross">cross</option>
                  <option value="isolated">isolated</option>
                </select></label>
                <label>Leverage<input type="number" min={1} {...form.register("config.account.leverage", { valueAsNumber: true })} /></label>
              </div>
            </section>

            <section className="panel">
              <h2>Strategy</h2>
              <div className="field-grid">
                <label>Registered Strategy<select value={selectedStrategyName} onChange={(event) => {
                  const strategy = capabilities.strategies.find((item) => item.name === event.target.value);
                  if (strategy) setStrategy(strategy);
                }}>
                  {capabilities.strategies.map((strategy) => <option key={strategy.name} value={strategy.name}>{strategy.display_name}</option>)}
                </select></label>
                {selectedStrategy && <StrategyParams strategy={selectedStrategy} registerAny={registerAny} />}
              </div>
            </section>

            <section className="panel">
              <h2>Sizing</h2>
              <div className="field-grid">
                <label>Mode<select {...form.register("config.sizing.mode")}>
                  {["fixed_base", "fixed_notional", "equity_notional", "fixed_margin", "equity_margin", "risk", "volatility_notional"].map((value) => <option key={value} value={value}>{value}</option>)}
                </select></label>
                <label>Value<input {...form.register("config.sizing.value")} /></label>
                <label>Risk %<input {...form.register("config.sizing.risk_pct")} /></label>
              </div>
            </section>

            <section className="panel">
              <h2>Execution</h2>
              <div className="field-grid">
                <label>Order Type<select {...form.register("config.execution.order_type")}>
                  <option value="market">market</option>
                  <option value="limit">limit</option>
                </select></label>
                <label>Fill Timing<select {...form.register("config.execution.fill_timing")}>
                  <option value="next_bar_open">next_bar_open</option>
                  <option value="same_bar_close">same_bar_close</option>
                </select></label>
                <label>Intrabar<select {...form.register("config.execution.intrabar_policy")}>
                  <option value="pessimistic">pessimistic</option>
                  <option value="optimistic">optimistic</option>
                  <option value="nearest">nearest</option>
                  <option value="reject">reject</option>
                </select></label>
                <label>Slippage bps<input {...form.register("config.execution.slippage_bps")} /></label>
                <label>End<select {...form.register("config.execution.end_of_run")}>
                  <option value="force_close">force_close</option>
                  <option value="mark_to_market">mark_to_market</option>
                </select></label>
              </div>
            </section>

            <section className="panel">
              <h2>Costs & Risk</h2>
              <div className="field-grid">
                <label>Maker bps<input {...form.register("config.costs.maker_fee_bps")} /></label>
                <label>Taker bps<input {...form.register("config.costs.taker_fee_bps")} /></label>
                <label className="check"><input type="checkbox" {...form.register("config.costs.funding")} /> Funding</label>
                <label>Take Profit %<input {...form.register("config.risk.take_profit_pct")} /></label>
                <label>Stop Loss %<input {...form.register("config.risk.stop_loss_pct")} /></label>
                <label>Trailing Stop %<input {...form.register("config.risk.trailing_stop_pct")} /></label>
                <label className="check"><input type="checkbox" {...form.register("config.risk.liquidation")} /> Liquidation</label>
                <fieldset className="checks">
                  <legend>Benchmarks</legend>
                  <label><input type="checkbox" value="BTC" {...form.register("benchmarks")} /> BTC</label>
                  <label><input type="checkbox" value="ETH" {...form.register("benchmarks")} /> ETH</label>
                </fieldset>
              </div>
            </section>

            <ValidationPanel validation={validation} error={validateMutation.error ?? createMutation.error} />
          </form>
        )}

        {view === "history" && (
          <div className="history-view">
            <LegacyImportPanel
              candidates={legacyCandidates.data?.runs ?? []}
              folders={legacyCandidates.data?.folders ?? []}
              currentFolder={legacyCandidates.data?.folder ?? selectedLegacyFolder}
              parentFolder={legacyCandidates.data?.parent_folder ?? null}
              importRoot={legacyCandidates.data?.import_root ?? "backtest_runs"}
              selectedKeys={selectedLegacyKeys}
              onFolderChange={setSelectedLegacyFolder}
              onToggle={(sourceKey) => setSelectedLegacyKeys((current) => current.includes(sourceKey) ? current.filter((key) => key !== sourceKey) : [...current, sourceKey])}
              onImport={(keys) => importLegacyMutation.mutate(keys)}
              loading={legacyCandidates.isLoading || importLegacyMutation.isPending}
              error={legacyCandidates.error ?? importLegacyMutation.error}
            />
            <div className="history-layout">
              <RunList runs={runs.data?.runs ?? []} selectedRunId={selectedRunId} onSelect={setSelectedRunId} />
              {selectedRunId ? <RunDetail executionId={selectedRunId} onCopy={copyRun} /> : <div className="panel empty">Select a run.</div>}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

function StrategyParams({ strategy, registerAny }: { strategy: StrategyDefinition; registerAny: any }) {
  const properties = Object.entries(strategy.parameter_schema.properties ?? {}).filter(([, schema]) => !schema.ui_hidden);
  return (
    <>
      {properties.map(([key, schema]) => (
        <label key={key}>
          {schema.title ?? key}
          {schema.enum ? (
            <select {...registerAny(`config.strategy.params.${key}`)}>
              {schema.enum.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          ) : (
            <input {...registerAny(`config.strategy.params.${key}`)} />
          )}
        </label>
      ))}
    </>
  );
}

function ValidationPanel({ validation, error }: { validation: ValidationResponse | null; error: unknown }) {
  return (
    <section className="panel wide validation-panel">
      <h2>Validation</h2>
      {error instanceof Error && <div className="error-line">{error.message}</div>}
      {validation && (
        <>
          <div className={validation.ok ? "ok-line" : "error-line"}>{validation.ok ? "Valid" : "Needs changes"}</div>
          {validation.errors.map((item) => <p className="error-line" key={item}>{item}</p>)}
          {validation.warnings.map((item) => <p className="warn-line" key={item}>{item}</p>)}
          <div className="split">
            <pre>{validation.canonical_yaml}</pre>
            <pre>{validation.display_command}</pre>
          </div>
        </>
      )}
    </section>
  );
}

function LegacyImportPanel({
  candidates,
  folders,
  currentFolder,
  parentFolder,
  importRoot,
  selectedKeys,
  onFolderChange,
  onToggle,
  onImport,
  loading,
  error
}: {
  candidates: LegacyCandidate[];
  folders: LegacyFolder[];
  currentFolder: string;
  parentFolder: string | null;
  importRoot: string;
  selectedKeys: string[];
  onFolderChange: (folder: string) => void;
  onToggle: (sourceKey: string) => void;
  onImport: (sourceKeys?: string[]) => void;
  loading: boolean;
  error: unknown;
}) {
  const selectable = candidates;
  return (
    <section className="panel legacy-import">
      <div className="panel-title">
        <div>
          <h2>Import existing backtest runs</h2>
          <p className="muted-text">Import root: {importRoot}{currentFolder ? ` / ${currentFolder}` : ""}</p>
        </div>
        <div className="button-row">
          <button className="secondary" type="button" disabled={loading || selectable.length === 0} onClick={() => onImport()}>
            <Upload size={16} /> Import all
          </button>
          <button type="button" disabled={loading || selectedKeys.length === 0} onClick={() => onImport(selectedKeys)}>
            <Upload size={16} /> Import selected ({selectedKeys.length})
          </button>
        </div>
      </div>
      <div className="folder-browser">
        <button className={!currentFolder ? "folder-chip active" : "folder-chip"} type="button" onClick={() => onFolderChange("")} disabled={loading}>
          <FolderOpen size={15} /> backtest_runs
        </button>
        {parentFolder !== null && (
          <button className="folder-chip" type="button" onClick={() => onFolderChange(parentFolder)} disabled={loading}>
            <FolderOpen size={15} /> ..
          </button>
        )}
        {folders.map((folder) => (
          <button className="folder-chip" type="button" key={folder.path} onClick={() => onFolderChange(folder.path)} disabled={loading}>
            <FolderOpen size={15} /> {folder.name}
            <small>{folder.run_count}</small>
          </button>
        ))}
      </div>
      {error instanceof Error && <p className="error-line">{error.message}</p>}
      {candidates.length === 0 && !loading && <p className="empty">No previous runs were found in this folder.</p>}
      <div className="legacy-list">
        {candidates.map((candidate) => (
          <label className="legacy-row" key={candidate.source_key}>
            <input
              type="checkbox"
              checked={selectedKeys.includes(candidate.source_key)}
              disabled={loading}
              onChange={() => onToggle(candidate.source_key)}
            />
            <span>
              <strong>{candidate.name}</strong>
              <small>{candidate.engine_run_id} · {candidate.source_folder} · {candidate.artifact_count} artifacts{candidate.has_config ? " · config" : " · no config"}{candidate.has_prompt ? " · prompt" : " · no prompt"}</small>
            </span>
            {candidate.imported && <em>Imported{candidate.ui_name ? ` as ${candidate.ui_name}` : ""}</em>}
          </label>
        ))}
      </div>
    </section>
  );
}

function RunList({ runs, selectedRunId, onSelect }: { runs: RunRecord[]; selectedRunId: string | null; onSelect: (id: string) => void }) {
  return (
    <section className="panel run-list">
      <h2>Runs</h2>
      {runs.map((run) => (
        <button key={run.execution_id} className={run.execution_id === selectedRunId ? "run-row active" : "run-row"} onClick={() => onSelect(run.execution_id)}>
          <span>{run.name}</span>
          <small>{run.status}</small>
          <small>{utc(run.created_at_ms)}</small>
        </button>
      ))}
    </section>
  );
}

function RunDetail({ executionId, onCopy }: { executionId: string; onCopy: (executionId: string) => void }) {
  const queryClient = useQueryClient();
  const run = useQuery({ queryKey: ["run", executionId], queryFn: () => getRun(executionId), refetchInterval: 3000 });
  const chart = useQuery({ queryKey: ["chart", executionId], queryFn: () => getChart(executionId), enabled: Boolean(run.data?.artifact_root) });
  const [comment, setComment] = useState("");
  const [seriesName, setSeriesName] = useState("custom");
  const [seriesUnit, setSeriesUnit] = useState("value");
  const [seriesFile, setSeriesFile] = useState<File | null>(null);
  const [deleteToken, setDeleteToken] = useState<string | null>(null);

  useEffect(() => {
    setComment(run.data?.comment?.body ?? "");
  }, [run.data?.comment?.body]);

  const commentMutation = useMutation({
    mutationFn: () => saveComment(executionId, comment),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["run", executionId] })
  });
  const seriesMutation = useMutation({
    mutationFn: () => {
      if (!seriesFile) throw new Error("Choose a CSV file");
      return uploadSeries(executionId, seriesName, seriesUnit, seriesFile);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["run", executionId] });
      void queryClient.invalidateQueries({ queryKey: ["chart", executionId] });
    }
  });
  const deleteIntentMutation = useMutation({ mutationFn: () => createDeleteIntent(executionId), onSuccess: (result) => setDeleteToken(result.token) });
  const deleteMutation = useMutation({
    mutationFn: () => {
      if (!deleteToken || !run.data) throw new Error("Missing delete token");
      return deleteRun(executionId, deleteToken);
    },
    onSuccess: () => {
      setDeleteToken(null);
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
    }
  });

  if (run.isLoading) return <div className="panel">Loading...</div>;
  if (!run.data) return <div className="panel empty">Run unavailable.</div>;
  const item = run.data;
  const summary = item.summary ?? {};

  return (
    <section className="detail">
      <div className="panel">
        <div className="panel-title">
          <div>
            <h2>{item.name}</h2>
            <span className={`pill ${item.status}`}>{item.status}</span>
          </div>
          <div className="button-row">
            <button className="secondary" onClick={() => void onCopy(executionId)}><Copy size={16} /> Copy</button>
            <button className="danger" onClick={() => deleteIntentMutation.mutate()}><Trash2 size={16} /> Delete</button>
          </div>
        </div>
        <div className="summary-grid">
          <Metric label="Final equity" value={formatDecimal(summary.final_equity)} />
          <Metric label="P/L USDC" value={formatDecimal(summary.net_pnl)} />
          <Metric label="Return" value={formatDecimal(summary.net_return)} />
          <Metric label="Drawdown" value={formatDecimal(summary.max_drawdown)} />
          <Metric label="Fees" value={formatDecimal(summary.total_fees)} />
          <Metric label="Funding" value={formatDecimal(summary.total_funding)} />
          <Metric label="Fills" value={String(summary.trades ?? "-")} />
          <Metric label="Wins / Losses" value={`${summary.winning_trades ?? "-"} / ${summary.losing_trades ?? "-"}`} />
        </div>
      </div>

      <div className="panel">
        <ChartPanel chart={chart.data} />
      </div>

      <div className="panel two-col">
        <div>
          <h2>Provenance</h2>
          <pre>{item.display_command}</pre>
          <pre>{JSON.stringify(item.config, null, 2)}</pre>
        </div>
        <div>
          <h2>Notes</h2>
          <textarea value={comment} onChange={(event) => setComment(event.target.value)} rows={6} />
          <button className="secondary" onClick={() => commentMutation.mutate()}><Save size={16} /> Save Comment</button>
          <h2>Series</h2>
          <div className="upload-row">
            <input value={seriesName} onChange={(event) => setSeriesName(event.target.value)} />
            <input value={seriesUnit} onChange={(event) => setSeriesUnit(event.target.value)} />
            <input type="file" accept=".csv,text/csv" onChange={(event) => setSeriesFile(event.target.files?.[0] ?? null)} />
            <button className="secondary" onClick={() => seriesMutation.mutate()}><Upload size={16} /> Upload</button>
          </div>
          <h2>Artifacts</h2>
          <div className="artifact-list">
            {(item.artifacts ?? []).map((artifact) => (
              <a key={artifact.name} href={`/api/v1/runs/${executionId}/artifacts/${artifact.name}`}><Download size={14} /> {artifact.name}</a>
            ))}
          </div>
        </div>
      </div>

      {deleteToken && (
        <div className="modal-backdrop">
          <div className="modal">
            <h2>Confirm Delete</h2>
            <p>Delete <strong>{item.name}</strong>? The execution folder will be moved to trash and a tombstone kept.</p>
            <div className="button-row">
              <button className="secondary" onClick={() => setDeleteToken(null)}>Cancel</button>
              <button className="danger" onClick={() => deleteMutation.mutate()}>Confirm Delete</button>
            </div>
            {deleteMutation.error instanceof Error && <p className="error-line">{deleteMutation.error.message}</p>}
          </div>
        </div>
      )}
    </section>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div className="metric"><small>{label}</small><strong>{value}</strong></div>;
}

function ChartPanel({ chart }: { chart?: ChartResponse }) {
  const chartRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!chartRef.current || !chart || chart.series.length === 0) return;
    const instance = echarts.init(chartRef.current);
    const units = Array.from(new Set(chart.series.map((series) => series.unit)));
    instance.setOption({
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      legend: { type: "scroll", top: 0 },
      grid: { top: 52, right: 56, bottom: 72, left: 64 },
      toolbox: { feature: { saveAsImage: {}, dataZoom: {}, restore: {} } },
      dataZoom: [{ type: "inside" }, { type: "slider" }],
      xAxis: { type: "time" },
      yAxis: units.map((unit, index) => ({ type: "value", name: unit, alignTicks: true, offset: index > 1 ? (index - 1) * 48 : 0 })),
      series: chart.series.map((series) => ({
        name: series.label,
        type: "line",
        step: series.render === "step-end" ? "end" : false,
        yAxisIndex: Math.max(0, units.indexOf(series.unit)),
        showSymbol: false,
        connectNulls: false,
        data: series.points.map((point) => [point.timestamp, point.value])
      }))
    });
    const resize = () => instance.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      instance.dispose();
    };
  }, [chart]);

  if (!chart) return <div className="empty">Chart will appear after artifacts are available.</div>;
  if (chart.series.length === 0) {
    return <div className="empty">No chart series are available for this run. The imported artifacts do not include a candle timeline.</div>;
  }
  return (
    <>
      <div className="button-row chart-actions">
        <button className="secondary" onClick={() => downloadChartCsv(chart)}><Download size={16} /> CSV</button>
      </div>
      <div className="chart" ref={chartRef} />
      <ChartTable chart={chart} />
    </>
  );
}

function ChartTable({ chart }: { chart: ChartResponse }) {
  const rows = chart.series[0]?.points.slice(0, 250) ?? [];
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr><th>timestamp UTC</th>{chart.series.map((series) => <th key={series.id}>{series.label}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((point, index) => (
            <tr key={point.timestamp}>
              <td>{utc(point.timestamp)}</td>
              {chart.series.map((series) => <td key={series.id}>{String(series.points[index]?.value ?? "")}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function downloadChartCsv(chart: ChartResponse) {
  const timestamps = chart.series[0]?.points.map((point) => point.timestamp) ?? [];
  const rows = [
    ["timestamp", ...chart.series.map((series) => series.label)].join(","),
    ...timestamps.map((timestamp, index) => [
      new Date(timestamp).toISOString(),
      ...chart.series.map((series) => JSON.stringify(series.points[index]?.value ?? ""))
    ].join(","))
  ].join("\n");
  const blob = new Blob([rows, "\n"], { type: "text/csv" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${chart.execution_id}-chart.csv`;
  anchor.click();
  URL.revokeObjectURL(url);
}
