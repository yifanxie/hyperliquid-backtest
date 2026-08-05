# Hyperliquid Backtest Toolkit

A local-first Python toolkit for **deterministic backtests of Hyperliquid
perpetual strategies**. Feed it candles (plus optional funding data), describe
your run in one YAML file, and it replays the market bar-by-bar against a
simulated Hyperliquid-style account — with USDC collateral, leverage, margin
checks, funding payments, fees, stop-loss/take-profit exits, and liquidation
approximation — then persists every order, fill, ledger entry, and equity point
for inspection.

The toolkit is **read-only with respect to Hyperliquid**: it fetches public
market data but never signs transactions or places real orders.

You can drive it three ways:

- **Python facade** — `Toolkit.open_local(...)`
- **CLI** — `hlbt`
- **Local HTTP API** — `hlbt api serve` (FastAPI)

---

## Installation & Quick Start

```bash
uv sync --extra dev        # install the package + dev extras
uv run hlbt doctor         # sanity-check the runtime
uv run hlbt strategy list  # list built-in strategies
```

Run the bundled example end-to-end:

```bash
uv run hlbt backtest validate configs/examples/single_perp_backtest.yaml
uv run hlbt backtest run configs/examples/single_perp_backtest.yaml
```

Expected output (verified against the bundled example):

```
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Metric        ┃ Value                              ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ run_id        │ run_d39d0e36c8168043               │
│ final_equity  │ 10015.51599449812500               │
│ net_pnl       │ 15.51599449812500                  │
│ net_return    │ 0.0015515994498125                 │
│ max_drawdown  │ 0.00005581320588894576077499548093 │
│ total_fees    │ -0.90736800187500                  │
│ total_funding │ 0                                  │
│ trades        │ 2                                  │
└───────────────┴────────────────────────────────────┘
Artifacts: var/runs/run_d39d0e36c8168043
```

Without installing, you can run from the repo with:

```bash
PYTHONPATH=src python3 -m hyperliquid_backtest.interfaces.cli.main doctor
```

---

## Quick Example: From Config to Results

### 1. The input — one YAML config describes the entire run

`configs/examples/single_perp_backtest.yaml`:

```yaml
version: 1
run_name: example_single_perp
data:                        # WHAT to replay
  mode: synthetic            # synthetic | csv | jsonl | hyperliquid
  instruments:
    - hyperliquid:mainnet:perp:default:BTC
  interval: 1m
  start: "2026-01-01T00:00:00Z"
  end:   "2026-01-01T00:10:00Z"
  synthetic:                 # only used when mode: synthetic
    start_price: "42000"
    bars: 10
    step: "100"              # price drifts up 100 per bar
account:                     # the simulated account
  initial_balance: "10000"   # USDC
  account_mode: standard     # standard | unified | portfolio
  margin_mode: cross         # cross | isolated
  leverage: 3
strategy:                    # HOW to trade
  name: buy_and_hold
  params:
    side: long
    hold_bars: 8
sizing:                      # HOW BIG each entry is
  mode: fixed_notional
  value: "1000"              # 1000 USDC notional per entry
execution:                   # HOW orders fill
  order_type: market
  fill_timing: next_bar_open
  intrabar_policy: pessimistic
  slippage_bps: "1"
  end_of_run: force_close
costs:                       # trading costs
  maker_fee_bps: "1.5"
  taker_fee_bps: "4.5"
  funding: true
risk:                        # synthetic exits
  take_profit_pct: "0.05"    # +5%
  stop_loss_pct: "0.02"      # -2%
outputs:
  root: var
  formats: ["jsonl", "csv"]
```

### 2. Triggering the backtest

CLI:

```bash
uv run hlbt backtest run configs/examples/single_perp_backtest.yaml
uv run hlbt backtest run configs/examples/single_perp_backtest.yaml --json  # machine-readable summary
```

Python facade:

```python
from hyperliquid_backtest.bootstrap import Toolkit
from hyperliquid_backtest.config import BacktestConfig

config = BacktestConfig.from_yaml("configs/examples/single_perp_backtest.yaml")
result = Toolkit.open_local("var").backtests.run(config)
print(result.run_id, result.summary.net_return)
```

HTTP API:

```bash
uv run hlbt api serve --port 8000
curl -X POST http://127.0.0.1:8000/v1/backtests/run \
  -H "Content-Type: application/json" \
  -d "{\"config\": $(yq -o=json configs/examples/single_perp_backtest.yaml)}"
```

(The API also exposes `GET /v1/strategies`, `POST /v1/backtests/validate`,
`GET /v1/backtests`, `GET /v1/backtests/{run_id}`, and
`GET /v1/backtests/{run_id}/artifacts/{name}`.)

### 3. Interpreting the output

The console table shows the **summary metrics**:

| Metric | Meaning |
|---|---|
| `run_id` | Deterministic hash of config + dataset — identical inputs always reproduce the same run id. |
| `final_equity` | Cash + unrealized PnL of open positions at the last mark, in USDC. |
| `net_pnl` | `final_equity − initial_balance`. |
| `net_return` | `net_pnl / initial_balance` (0.0015515… ≈ +0.155%). |
| `max_drawdown` | Worst peak-to-trough decline of the equity curve, as a fraction of the peak. |
| `total_fees` | Sum of all maker/taker fee cashflows (negative = paid). |
| `total_funding` | Sum of all hourly funding cashflows (negative = paid, positive = received). |
| `trades` | Number of fills (here: 1 entry + 1 exit). |

The full detail is persisted under `var/runs/<run_id>/`:

| Artifact | Contents |
|---|---|
| `summary.json` | The metrics above, plus win/loss counts and the list of fidelity approximations applied. |
| `manifest.json` | `simulation_hash`, `config_hash`, `dataset_hash`, engine version — proves reproducibility. |
| `orders.jsonl` | Every order: accepted, filled, rejected (with reason), liquidated. |
| `fills.jsonl` / `fills.csv` | Every fill: price, quantity, maker/taker role, fee, realized PnL, reason (`signal`, `stop_loss`, `take_profit`, `max_hold`, `liquidation`, `end_of_run`). |
| `ledger.jsonl` / `ledger.csv` | Every cash movement: realized PnL, fees, funding, with running `balance_after`. |
| `equity.jsonl` / `equity.csv` | Per-bar equity, cash, gross notional, maintenance margin, available margin. |
| `run.log.jsonl` | Event log: order accepted/rejected/filled with timestamps. |

Re-run past experiments without re-executing:

```bash
uv run hlbt backtest list
uv run hlbt backtest show run_d39d0e36c8168043
```

---

## Backtest Options in Detail

Every knob lives in the YAML config. All sections except `data`, `account`,
and `strategy` have defaults and can be omitted.

### `data` — what market to replay

| Field | Values | Notes |
|---|---|---|
| `mode` | `synthetic` | Generates a deterministic price walk (`start_price`, `bars`, `step`). Great for smoke tests — no data files needed. |
| | `csv`, `jsonl` | Loads local candle files from `candles_path` (and optional `funding_path`). |
| | `hyperliquid` | Fetches real candles/funding from the public Hyperliquid Info API for the requested window. |
| `instruments` | list of ids | Canonical form: `hyperliquid:mainnet:perp:default:BTC`. Multiple instruments enable pair/multi-leg strategies. |
| `interval` | `1m`, `3m`, `5m`, `15m`, `1h`, `4h`, `1d` | Bar size. |
| `start` / `end` | ISO-8601 UTC | Inclusive window; `end` must be after `start`. |
| `strict` | bool | If true, missing funding oracle prices abort the run instead of being skipped. |

Helper commands for data:

```bash
uv run hlbt data fetch-candles BTC --start 2026-01-01 --end 2026-02-01 --interval 1h -o data/btc_1h.jsonl
uv run hlbt data inspect data/btc_1h.jsonl --format jsonl   # duplicates/gaps report
uv run hlbt instruments list                                 # live perp list w/ max leverage
```

Local CSV candles need at least:

```csv
timestamp,instrument,interval,open,high,low,close,volume
2026-01-01T00:00:00Z,hyperliquid:mainnet:perp:default:BTC,1m,42000,42100,41900,42050,12.4
```

Funding imports:

```csv
timestamp,instrument,rate,oracle_price
2026-01-01T01:00:00Z,hyperliquid:mainnet:perp:default:BTC,0.00001,42000
```

### `account` — the simulated account

| Field | Values | Notes |
|---|---|---|
| `initial_balance` | decimal (USDC) | Starting collateral. Must be positive. |
| `account_mode` | `standard` / `unified` / `portfolio` | Recorded on the account; the margin engine currently applies one shared model. |
| `margin_mode` | `cross` / `isolated` | Stored per position; instruments flagged isolated-only reject cross orders. |
| `leverage` | int ≥ 1 | Applied to every position; must not exceed the instrument's captured `max_leverage`. |

### `strategy` — how to trade

Built-in strategies (`uv run hlbt strategy list`):

| Name | Params | Behavior |
|---|---|---|
| `buy_and_hold` | `side` (long/short), `instrument_id?`, `hold_bars?` | Enters once on the first bar, optionally exits after N bars. |
| `moving_average_cross` | `fast=5`, `slow=20`, `side`, `instrument_id?` | Enters when fast MA crosses slow MA, exits on the opposite cross. |
| `pair_zscore` | `first`, `second`, `beta=1`, `window=30`, `entry_z=2`, `exit_z=0.5` | Two-leg spread trade on the z-score of `first − beta·second`; legs execute independently. |

Custom strategies subclass `BaseStrategy` (`on_start`, `on_market_frame`,
`on_finish`) and register in `StrategyRegistry`. Strategies emit *intents*
(order or pair-leg intents); the engine turns them into orders. An intent can
override the config per order with its own `fill_timing` (e.g. exit on the
same bar's close) and its own `exit_plan` (which takes precedence over the
`risk:` section — an explicitly empty plan disables synthetic TP/SL for that
entry).

### `sizing` — how big each entry is

Applied whenever a strategy asks for config-based sizing. `value` meaning
depends on `mode`:

| Mode | Quantity formula | `value` meaning |
|---|---|---|
| `fixed_base` | `value` | quantity in base units (e.g. BTC) |
| `fixed_notional` | `value / price` | USDC notional |
| `equity_notional` | `equity · value / price` | fraction of current equity as notional |
| `fixed_margin` | `value · leverage / price` | USDC margin budget |
| `equity_margin` | `equity · value · leverage / price` | fraction of equity as margin |
| `risk` | `risk_amount / distance_to_stop` | USDC at risk (>1) or equity fraction (≤1); **requires a stop loss** |
| `volatility_notional` | `value / price` | strategy-supplied vol-adjusted notional |

Sizes are quantized down to the instrument's `size_decimals` and rejected if
below the venue minimum notional (default 10 USDC).

### `execution` — how orders fill

| Field | Values | Notes |
|---|---|---|
| `order_type` | `market` / `limit` | Market fills at the bar reference price ± slippage; limits fill at the limit price only if the bar's range touches it (counted as maker). Strategies can also submit stop-market/stop-limit intents, which trigger when the bar crosses the trigger price. |
| `fill_timing` | `next_bar_open` | Signals from bar *t* fill at bar *t+1*'s open — no lookahead. Default. |
| | `same_bar_close` | Signals fill at bar *t*'s close. Faster, but assumes you act on the close you just observed. |
| `intrabar_policy` | `pessimistic` | If one bar touches **both** TP and SL, assumes SL hit first (worst case). Default. |
| | `optimistic` | Assumes TP hit first. |
| | `nearest` | Resolves to the open-side adverse case. |
| | `reject` | No exit that bar; re-evaluated on the next bar. |
| `slippage_bps` | decimal ≥ 0 | Basis points of adverse price adjustment on market/stop fills. |
| `end_of_run` | `force_close` | Closes any open position at the final bar's close (realizes PnL). Default. |
| | `mark_to_market` | Leaves positions open; they are valued at the last close. |

### `costs` — trading costs

| Field | Default | Notes |
|---|---|---|
| `maker_fee_bps` | 1.5 | Applied to limit fills (Hyperliquid-style taker/maker split). |
| `taker_fee_bps` | 4.5 | Applied to market/stop/liquidation fills. |
| `funding` | true | If false, funding cashflows are skipped entirely. |

### `risk` — synthetic exits

| Field | Notes |
|---|---|
| `take_profit_pct` | Exit at `entry · (1 ± pct)` when the bar range crosses it. |
| `stop_loss_pct` | Same, adverse direction. |
| `trailing_stop_pct` | Ratchets the stop behind the highest high (long) / lowest low (short) since entry. |
| `liquidation` | If true (default), positions are force-closed when equity ≤ maintenance margin. |

TP/SL/trailing exits execute at the exact stop/target price, are tagged in
fills with reason `take_profit` / `stop_loss`, and can also be supplied
per-intent by a strategy (overriding the config).

### `outputs` — persistence

`root` (default `var`) and `formats` (`jsonl`, `csv`). Runs land in
`<root>/runs/<run_id>/`.

---

## Hyperliquid & Trading Specifics: What Is Simulated

The engine models the mechanics that matter for perp trading on Hyperliquid:

- **USDC collateral accounting** — single quote/collateral asset; a cash ledger
  records every realized PnL, fee, and funding movement with running balance.
- **Leverage** — initial margin is `notional / leverage`; opening orders are
  rejected if projected available margin would go negative. Per-instrument
  `max_leverage` (fetched live via `hlbt instruments list`) is enforced.
- **Margin checks** — maintenance margin at 0.5% of notional per position;
  equity, gross notional, initial/maintenance margin, and available margin are
  recorded on every bar of the equity curve.
- **Liquidation (approximation)** — when equity ≤ maintenance margin, the
  position is fully closed at the bar close ± slippage and tagged
  `liquidation`. This is a full-close approximation, not Hyperliquid's exact
  partial-liquidation/backstop mechanics.
- **Hourly funding** — funding cashflows are `-quantity × oracle_price × rate`
  at each funding timestamp; longs pay when the rate is positive. Falls back
  to the mark/close price when no oracle price is provided (skipped in
  non-strict mode).
- **Maker/taker fees** — static bps schedule; limit fills pay maker, everything
  else pays taker.
- **Instrument constraints** — size quantization to `size_decimals`, price
  decimal caps (Hyperliquid's `6 − szDecimals` rule for perps), minimum
  notional, isolated-only instruments, and reduce-only validation (rejects
  exposure-increasing reduce-only orders, clips to position size).
- **Slippage** — fixed adverse bps on market-type fills.
- **TP / SL / trailing stops** — synthetic exit engine with a configurable
  intrabar tie-break policy.
- **Pair strategies** — two-leg group intents with per-leg hedge-ratio sizing
  and pair attribution.

**Deliberately not simulated** (the engine is explicit about fidelity):

- Bar replay only — no intrabar tick path beyond OHLC; that's why the
  `intrabar_policy` tie-break exists.
- No order-book depth / L2 impact, and fills are always full (`allow_partial_fills`
  is reserved in the config schema but partial-fill simulation is not implemented).
- Static fee tiers — no volume-based VIP tiers or staking discounts.
- Simplified liquidation — no partial liquidation, no backstop/LP takeover,
  no liquidation fees.
- Funding uses the captured rate series — no prediction of future funding.
- Account-mode differences (unified/portfolio) are recorded but not modeled.

Trade- and L2-level replay can be added behind the existing event ports
without changing CLI/API semantics.

---

## Repository Layout

```
src/hyperliquid_backtest/
├── config.py              # BacktestConfig: the YAML schema described above
├── bootstrap.py           # Toolkit.open_local facade
├── domain/                # instruments, orders, portfolio, ledger, market events (Pydantic)
├── engine/                # backtest loop, sizing, fees, funding, margin, exits, slippage, pairs
├── strategies/            # Strategy protocol + registry + 3 example strategies
├── data/                  # loaders, normalization, quality checks, catalog, run storage
├── adapters/hyperliquid/  # public Info API (REST/WS), identifiers, rate limiting
├── application/           # BacktestService (validate/run/list/get), results, live market
└── interfaces/            # CLI (typer) and FastAPI app
configs/examples/          # ready-to-run YAML configs
tests/                     # unit + integration tests
```

## Development

```bash
uv sync --extra dev
uv run pytest            # run the test suite
```

---

## Appendix: Complete YAML Config Reference

Every parameter accepted in a backtest config file, section by section.
Sections marked *optional* can be omitted entirely — defaults apply. Required
sections are `data`, `account`, and `strategy`.

### Top level

| Parameter | Type / Default | Description |
|---|---|---|
| `version` | int, default `1` | Config schema version (currently only `1`). |
| `run_name` | string, default `"backtest"` | Human-readable label for the run, stored in the manifest. |
| `data` | section, **required** | What market data to replay (see below). |
| `account` | section, **required** | The simulated account (see below). |
| `strategy` | section, **required** | Which strategy to run and its params. |
| `sizing` | section, optional | Default position-sizing rule for config-sized intents. |
| `execution` | section, optional | How orders are matched and filled. |
| `costs` | section, optional | Fee and funding settings. |
| `risk` | section, optional | Synthetic take-profit / stop-loss / liquidation behavior. |
| `outputs` | section, optional | Where and in which formats artifacts are persisted. |
| `seed` | int, default `1` | Reserved seed for reproducibility hooks. |

### `data`

| Parameter | Type / Default | Description |
|---|---|---|
| `data.mode` | `"synthetic"` | Data source: `synthetic`, `csv`, `jsonl`, or `hyperliquid` (live public API fetch). |
| `data.instruments` | list, **required** | Instrument ids to replay, e.g. `hyperliquid:mainnet:perp:default:BTC`. |
| `data.interval` | `"1m"` | Bar interval: `1m`, `3m`, `5m`, `15m`, `1h`, `4h`, `1d`. |
| `data.start` | datetime, **required** | Inclusive UTC window start (ISO-8601). |
| `data.end` | datetime, **required** | Exclusive-ish window end; must be after `start`. |
| `data.candles_path` | path | Candle file location; required for `csv`/`jsonl` modes. |
| `data.funding_path` | path | Optional funding-rate file for `csv`/`jsonl` modes. |
| `data.synthetic` | section | Synthetic price-walk settings; only used when `mode: synthetic`. |
| `data.strict` | bool, default `false` | If true, abort on missing funding oracle prices instead of skipping them. |

### `data.synthetic`

| Parameter | Type / Default | Description |
|---|---|---|
| `data.synthetic.start_price` | decimal, **required** | Price of the first generated bar. |
| `data.synthetic.bars` | int, default `100` | Number of bars to generate. |
| `data.synthetic.step` | decimal, default `"0"` | Constant per-bar price drift (negative = downtrend). |

### `account`

| Parameter | Type / Default | Description |
|---|---|---|
| `account.initial_balance` | decimal, **required** | Starting USDC collateral; must be positive. |
| `account.account_mode` | `"standard"` | Account type label: `standard`, `unified`, or `portfolio` (recorded, not differentiated by the margin engine). |
| `account.margin_mode` | `"cross"` | Margin mode per position: `cross` or `isolated`. |
| `account.leverage` | int, default `1` | Leverage applied to every position; capped by the instrument's max leverage. |

### `strategy`

| Parameter | Type / Default | Description |
|---|---|---|
| `strategy.name` | string, **required** | Registered strategy name (`buy_and_hold`, `moving_average_cross`, `pair_zscore`, or a custom one). |
| `strategy.params` | map, default `{}` | Kwargs passed to the strategy constructor; the accepted keys for each registered strategy are listed below. |

### `strategy.params` — `buy_and_hold`

| Parameter | Type / Default | Description |
|---|---|---|
| `side` | `"long"` | Entry direction: `long` or `short`. |
| `instrument_id` | string | Instrument to trade; defaults to the first entry in `data.instruments`. |
| `hold_bars` | int | Exit after this many bars; omit to hold until end of run. |

### `strategy.params` — `moving_average_cross`

| Parameter | Type / Default | Description |
|---|---|---|
| `instrument_id` | string | Instrument to trade; defaults to the first entry in `data.instruments`. |
| `fast` | int, default `5` | Fast MA window in bars; must be `< slow`. |
| `slow` | int, default `20` | Slow MA window in bars. |
| `side` | `"long"` | Entry direction: `long` or `short`. |

### `strategy.params` — `pair_zscore`

| Parameter | Type / Default | Description |
|---|---|---|
| `first` | string, **required** | Instrument id of the first leg. |
| `second` | string, **required** | Instrument id of the second leg; must differ from `first`. |
| `beta` | decimal, default `"1"` | Hedge ratio: spread = `first − beta · second`. |
| `window` | int, default `30` | Rolling window (bars, min 2) for the spread z-score. |
| `entry_z` | decimal, default `"2"` | Absolute z-score that triggers a pair entry. |
| `exit_z` | decimal, default `"0.5"` | Absolute z-score that triggers a pair exit. |

### `sizing` (optional)

| Parameter | Type / Default | Description |
|---|---|---|
| `sizing.mode` | `"fixed_notional"` | Sizing rule: `fixed_base`, `fixed_notional`, `equity_notional`, `fixed_margin`, `equity_margin`, `risk`, or `volatility_notional`. |
| `sizing.value` | decimal, default `"100"` | Magnitude for the chosen mode (base qty, USDC notional/margin, equity fraction, or risk amount). |
| `sizing.risk_pct` | decimal | Optional risk percentage carried on the sizing spec for strategies that read it. |

### `execution` (optional)

| Parameter | Type / Default | Description |
|---|---|---|
| `execution.order_type` | `"market"` | Default order type: `market` or `limit`. |
| `execution.fill_timing` | `"next_bar_open"` | Fill at the next bar's open (no lookahead) or `same_bar_close`; strategies may override this per order intent. |
| `execution.intrabar_policy` | `"pessimistic"` | Tie-break when one bar touches both TP and SL: `pessimistic`, `optimistic`, `nearest`, or `reject`. |
| `execution.slippage_bps` | decimal, default `"0"` | Adverse slippage in basis points applied to market-type fills. |
| `execution.end_of_run` | `"force_close"` | Close open positions at the final bar (`force_close`) or leave them marked-to-market (`mark_to_market`). |
| `execution.allow_partial_fills` | bool, default `false` | Reserved schema flag — partial-fill simulation is **not** implemented; fills are always full. |

### `costs` (optional)

| Parameter | Type / Default | Description |
|---|---|---|
| `costs.maker_fee_bps` | decimal, default `"1.5"` | Fee in basis points for maker (limit) fills. |
| `costs.taker_fee_bps` | decimal, default `"4.5"` | Fee in basis points for taker (market/stop/liquidation) fills. |
| `costs.funding` | bool, default `true` | If false, hourly funding cashflows are skipped entirely. |

### `risk` (optional)

| Parameter | Type / Default | Description |
|---|---|---|
| `risk.take_profit_pct` | decimal | Take-profit distance from entry as a fraction (e.g. `"0.05"` = 5%); omit to disable. |
| `risk.stop_loss_pct` | decimal | Stop-loss distance from entry as a fraction; omit to disable. |
| `risk.trailing_stop_pct` | decimal | Trailing-stop distance that ratchets behind the best price since entry. |
| `risk.liquidation` | bool, default `true` | If true, force-close positions when equity falls to maintenance margin. |

### `outputs` (optional)

| Parameter | Type / Default | Description |
|---|---|---|
| `outputs.root` | path, default `var` | Root directory for run artifacts (`<root>/runs/<run_id>/`). |
| `outputs.formats` | list, default `["jsonl"]` | Artifact file formats to write: `jsonl` and/or `csv`. |
