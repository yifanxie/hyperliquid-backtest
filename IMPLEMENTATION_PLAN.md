# Hyperliquid Backtest Toolkit — Implementation Plan

Status: proposed plan for review

Plan version: 0.1

Prepared: 2026-07-30

Repository state: greenfield Git repository

## 1. Outcome and recommended v1 boundary

Build a local-first Python toolkit for deterministic Hyperliquid strategy
backtests. The same application services will be exposed through:

1. a Python package API;
2. a command-line interface (`hlbt`); and
3. a versioned HTTP/WebSocket API.

The recommended v1 execution scope is Hyperliquid linear perpetuals:

- read historical and live public market data for perpetuals;
- simulate USDC-collateralized long and short positions;
- support single-instrument and two-leg pair strategies;
- model sizing, order fills, maker/taker fees, hourly funding, leverage,
  margin, liquidation, take-profit, and stop-loss behavior;
- persist reproducible run inputs, ledgers, and result artifacts; and
- provide live price streaming without submitting real orders.

Spot instrument discovery and public spot price reading should use the same
market-data framework, but spot execution should not be included in the first
release unless explicitly confirmed. A spot buy actually exchanges USDC for a
base token, while a perpetual position is a derivative exposure backed by
USDC collateral. Ordinary spot shorting additionally requires a borrowing
model. Combining these accounting models would produce misleading results.

There will be no graphical UI and no real-money order submission in v1.

## 2. Requirements clarification

### 2.1 Confirmed functional requirements

The toolkit must:

- discover supported assets and their exchange metadata;
- read recent historical candles, funding, and relevant market context;
- read live mids, candles, trades, best bid/offer, order-book snapshots, mark
  prices, oracle prices, and funding context where the source supports them;
- cache normalized data locally and identify missing, duplicate, stale, or
  incomplete data;
- start a simulation with a USDC balance;
- derive base quantity from a USDC notional or another selected sizing rule;
- open, add to, reduce, reverse, and close long and short perpetual positions;
- support market, limit, stop-market, stop-limit, take-profit, and bracket/OCO
  behavior at the fidelity offered by the selected data;
- support common position-sizing policies;
- charge configurable maker/taker fees and allow rebates;
- apply historical hourly perpetual funding;
- enforce leverage, initial margin, maintenance margin, and liquidation rules;
- support fixed, percentage, volatility-based, and trailing exits;
- run a two-leg pair strategy on a synchronized event clock;
- attribute PnL, fees, funding, exposure, and execution outcomes by leg and by
  pair;
- expose identical simulation semantics and shared schemas through the Python
  API, CLI, and HTTP API for equivalent supported requests, while allowing
  transport-specific administration/security controls;
- record enough provenance to reproduce and audit a run; and
- export machine-readable results and a concise terminal summary.

### 2.2 Non-functional requirements

- **Deterministic:** identical data, configuration, code version, and seed must
  produce the same ordered ledger and result hash.
- **No look-ahead:** a strategy cannot access future events. A close-bar signal
  cannot fill on that same close in the default mode.
- **Explicit fidelity:** every result identifies whether it used bar, trade, or
  L2 data and lists every approximation.
- **Precision-safe:** exchange numeric strings are parsed with decimal or
  fixed-point arithmetic; order sizes and prices obey captured tick/lot rules.
- **Streamable:** large backtests are processed in ordered chunks rather than
  loading all data into memory.
- **Recoverable:** data downloads and live recording use checkpoints,
  idempotent writes, reconnects, and deduplication.
- **Secure by default:** no wallet key is needed; the HTTP service binds to
  localhost by default and cannot accept arbitrary strategy source code.
- **Maintainable:** domain logic has no dependency on Typer, FastAPI, or the
  Hyperliquid transport implementation.

### 2.3 Explicit non-goals for v1

- a web or desktop UI;
- real order placement, wallet signing, deposits, or withdrawals;
- exchange-certified or queue-exact execution claims;
- Hyperliquid Unified Account, Hyperliquid Portfolio Margin, borrowing, or spot
  shorting;
- options trading;
- distributed multi-tenant execution;
- a hosted strategy marketplace;
- automated parameter optimization or walk-forward orchestration;
- exact auto-deleveraging reconstruction without imported platform-wide events;
- tax accounting; and
- reconstruction of historical account-specific fee tiers when the required
  point-in-time data does not exist.

### 2.4 Decisions to confirm before implementation

These are review gates, not blockers to understanding the architecture:

| Decision | Recommended default | Consequence |
|---|---|---|
| Tradeable instruments | Native Hyperliquid perps in v1 | Correct symmetric long/short accounting; spot execution deferred |
| HIP-3 markets | Identifier-ready architecture, native/default perp DEX first | Reduces first-release metadata and fee edge cases |
| Live scope | Public data streaming only | No private keys or accidental trading risk |
| First fidelity mode | OHLCV bars, followed by trade and L2 replay | Fastest useful vertical slice with clearly labeled limitations |
| Margin modes | Standard account mode, cross and isolated; cross default | Same-DEX pair legs can share that DEX's cross-margin pool |
| API deployment | Single-user local service | SQLite and a local process executor are sufficient |
| Strategy loading | Installed/allowlisted Python entry points | Prevents remote arbitrary-code upload |
| Intrabar ambiguity | Pessimistic default | Avoids overstating results when one bar touches TP and SL |
| Pair execution | Independent legs with delay/rejection/unwind modeling | Avoids fictional atomic fills |

If “USDC gets converted to the target asset” was intended to mean actual spot
inventory rather than perpetual notional sizing, a separate spot-accounting
phase should be added rather than changing the perpetual ledger.

In this plan, lowercase “portfolio” means the simulator's collection of cash
and positions. It does not mean Hyperliquid's distinct Portfolio Margin account
mode.

## 3. Hyperliquid facts that shape the design

The implementation must encode these as capabilities and provenance, not as
unstated assumptions:

- Validator-operated Hyperliquid perpetuals are linear and USDC-margined. They
  are generally USDT-denominated, but Hyperliquid applies no USDC/USDT
  exchange-rate conversion, making them technically quanto contracts whose
  USDT PnL is denominated in USDC. Opening a perpetual does not buy the
  underlying token; point-in-time metadata must identify any USDC-denominated
  exceptions.
- The public `candleSnapshot` endpoint exposes only the most recent 5,000
  candles. Time-range endpoints also require pagination. At one-minute
  resolution, 5,000 candles cover only about 3.47 days.
- The requester-pays `hyperliquid-archive` asset dataset may lag or contain gaps
  and provides L2 snapshots and perpetual asset contexts, not candles or spot
  asset history. Separate `hl-mainnet-node-data` buckets provide fills/trades,
  with older format differences. Deep history requires schema-versioned
  normalization, gap checks, local recording/reconstruction, or an explicitly
  approved external dataset.
- Live WebSocket connections may disconnect. Clients must reconnect,
  resubscribe, deduplicate, and reconcile missed intervals.
- A displayed “price” is not sufficient for accurate simulation:
  execution prices, mids, mark prices, and oracle prices serve different roles.
- Funding is applied hourly. For signed base size `q` (positive long, negative
  short), the USDC cash change is:

  `funding_cashflow = -q * oracle_price * hourly_funding_rate`

  Each historical rate record is already the applied hourly rate and must not
  be divided by eight again.
- Leverage itself has no generic recurring fee on a perpetual. It changes
  initial margin and liquidation risk. Trading fees and funding apply to
  notional exposure.
- Current asset IDs, size precision, maximum leverage, margin tiers, fee rules,
  and delisting state must come from captured metadata. They must not be
  hardcoded from today's exchange state.
- A trade ID is not globally unique by itself. The normalized trade key must
  include at least event/block time, instrument, and trade ID.

## 4. Architecture

### 4.1 Style

Use a ports-and-adapters architecture around an event-driven simulation core.
CLI, HTTP, storage, and Hyperliquid transports are replaceable adapters. The
domain and application layers remain independently testable.

```mermaid
flowchart LR
    CLI["CLI adapter (Typer)"] --> APP["Application services"]
    HTTP["HTTP + WebSocket adapter (FastAPI)"] --> APP
    PY["Python package API"] --> APP

    APP --> ENGINE["Deterministic event engine"]
    APP --> DATA["Market-data service"]
    APP --> JOBS["Job service"]
    APP --> RESULTS["Result service"]

    ENGINE --> DOMAIN["Orders, portfolio, risk, costs, strategies"]
    DATA --> MDPORT["Market-data ports"]
    MDPORT --> HLREST["Hyperliquid REST adapter"]
    MDPORT --> HLWS["Hyperliquid WebSocket adapter"]
    MDPORT --> IMPORT["CSV/JSONL/Parquet import adapter"]
    MDPORT --> ARCHIVE["Optional official archive adapter"]

    DATA --> STORE["Parquet data lake + SQLite catalog"]
    ENGINE --> STORE
    JOBS --> STORE
    RESULTS --> STORE
```

### 4.2 Recommended stack

| Concern | Selection | Rationale |
|---|---|---|
| Runtime | Python 3.12 | Strong quantitative ecosystem and straightforward CLI/API sharing |
| Packaging | `pyproject.toml` with `uv` | Reproducible, fast local setup |
| Models/config | Pydantic v2 | One validated schema for Python, CLI config, and HTTP |
| CLI | Typer + Rich | Typed commands and readable terminal output |
| HTTP | FastAPI + Uvicorn | OpenAPI, validation, async streams, and WebSockets |
| HTTP client | `httpx` | Async REST, timeouts, and test transports |
| WebSocket client | `websockets` | Explicit reconnect and subscription control |
| Columnar processing | Polars + PyArrow | Streaming transforms and Parquet interoperability |
| Metadata/jobs | SQLite in WAL mode | Durable local job and catalog state |
| Market/results storage | Partitioned Parquet | Compact, inspectable, query-friendly artifacts |
| Logging | standard logging with structured JSON formatter | Machine-readable run and service logs |
| Tests | pytest + Hypothesis | Scenario, contract, and invariant/property tests |
| Quality | Ruff + mypy | Formatting, linting, and static type checks |

The official Hyperliquid Python SDK can be used for reference and fixture
comparison. The public read-only adapter should call documented REST and
WebSocket contracts directly so pagination, rate budgeting, reconnect behavior,
and normalized schemas remain under toolkit control. An authenticated exchange
adapter is deliberately absent.

### 4.3 Proposed repository layout

```text
.
├── pyproject.toml
├── uv.lock
├── README.md
├── IMPLEMENTATION_PLAN.md
├── configs/
│   ├── examples/
│   └── schemas/
├── src/hyperliquid_backtest/
│   ├── domain/
│   │   ├── instruments.py
│   │   ├── market_events.py
│   │   ├── orders.py
│   │   ├── portfolio.py
│   │   ├── ledger.py
│   │   └── errors.py
│   ├── engine/
│   │   ├── clock.py
│   │   ├── backtest.py
│   │   ├── matching.py
│   │   ├── accounting.py
│   │   ├── margin.py
│   │   ├── funding.py
│   │   ├── fees.py
│   │   ├── slippage.py
│   │   ├── sizing.py
│   │   ├── exits.py
│   │   └── pairs.py
│   ├── strategies/
│   │   ├── protocol.py
│   │   ├── registry.py
│   │   └── examples/
│   ├── data/
│   │   ├── ports.py
│   │   ├── normalize.py
│   │   ├── quality.py
│   │   ├── catalog.py
│   │   └── storage.py
│   ├── adapters/
│   │   ├── hyperliquid/
│   │   │   ├── rest.py
│   │   │   ├── websocket.py
│   │   │   ├── rate_limit.py
│   │   │   ├── identifiers.py
│   │   │   └── schemas.py
│   │   ├── archive/
│   │   └── files/
│   ├── application/
│   │   ├── backtests.py
│   │   ├── market_data.py
│   │   ├── live_market.py
│   │   ├── jobs.py
│   │   └── results.py
│   ├── analytics/
│   │   ├── metrics.py
│   │   └── reports.py
│   ├── interfaces/
│   │   ├── cli/
│   │   └── api/
│   ├── config.py
│   └── bootstrap.py
├── tests/
│   ├── unit/
│   ├── property/
│   ├── integration/
│   ├── contract/
│   ├── golden/
│   └── fixtures/hyperliquid/
└── var/                         # ignored local runtime data
    ├── catalog.sqlite3
    ├── data/
    ├── runs/
    └── logs/
```

## 5. Domain model and interfaces

### 5.1 Instrument identity

Symbols are not stable or sufficient identifiers. Use a versioned registry key:

```text
{venue}:{network}:{market_kind}:{dex}:{native_market_id}
```

Examples are resolved from metadata at runtime rather than hardcoded. Each
`Instrument` records:

- toolkit instrument ID;
- network (`mainnet` or `testnet`);
- market kind (`perp` or `spot`);
- DEX, native market-data `coin`, separately resolved action `asset` ID, and
  display/UI aliases;
- base and quote/collateral assets;
- size decimals, derived price constraints, and minimum/maximum order-notional
  rules;
- maximum leverage, margin-table reference, and `only_isolated`/margin-mode
  restrictions;
- listing/delisting status; and
- `effective_from`, `effective_to`, source, schema version, and snapshot hash.

Standard perp market data uses the name from `meta`; HIP-3 uses
`{dex}:{coin}`; spot market-data names come from `spotMeta.universe` and are
usually `@index`. Order-action integer asset IDs follow different,
network-specific formulas. Neither may be derived from a remappable UI symbol.

### 5.2 Core models

| Model | Required content |
|---|---|
| `Candle` | instrument, interval, open/close timestamps, OHLC, base volume, trade count, source |
| `TradeTick` | composite event key, event/receive time, price, size, aggressor side |
| `BookSnapshot` | timestamped replacement bid/ask levels and aggregation parameters |
| `MarketContext` | mark, oracle, mid, funding, open interest, source time |
| `FundingRate` | instrument, applied hourly timestamp, rate, premium if present, oracle price or referenced oracle-event ID, source |
| `OrderIntent` | side, order type, quantity/sizing spec, limit/trigger, TIF, reduce-only, exit plan |
| `OrderGroupIntent` | two pair legs, hedge ratio, fill/unwind policy, group risk limits |
| `Order` | immutable request plus lifecycle state transitions |
| `Fill` | order/group IDs, quantity, price, liquidity role, raw fee, normalized fee cashflow, slippage, event ID |
| `Position` | signed quantity, average entry, realized/unrealized PnL, margin mode, leverage |
| `LedgerEntry` | cash, margin, fee, funding, PnL, liquidation, and adjustment postings |
| `Portfolio` | USDC cash/equity, reserved/available margin, positions, exposure |
| `BacktestConfig` | data snapshot, strategy, execution, account, risk, and output policy |
| `RunManifest` | canonical config, source hashes, code version, seed, fidelity, approximations |

Order lifecycle transitions are explicit and append-only:
`submitted -> accepted | rejected`, followed where applicable by `triggered`,
`partially_filled`, `filled`, `canceled`, `expired`, `margin_canceled`, or
`liquidated`. Impossible transitions are rejected by the domain model.

### 5.3 Key ports

```python
class HistoricalMarketData(Protocol):
    async def fetch_candles(
        self,
        instrument: InstrumentId,
        interval: BarInterval,
        start: datetime,
        end: datetime,
    ) -> AsyncIterator[Candle]:
        """Yield normalized candles in ascending event-time order."""

    async def fetch_funding(
        self,
        instrument: InstrumentId,
        start: datetime,
        end: datetime,
    ) -> AsyncIterator[FundingRate]:
        """Yield each applied hourly funding record exactly once."""


class LiveMarketData(Protocol):
    async def subscribe(
        self,
        subscriptions: Sequence[MarketSubscription],
    ) -> AsyncIterator[MarketEvent]:
        """Yield normalized events and surface gap/reconnect status events."""


class Strategy(Protocol):
    def on_start(self, context: StrategyContext) -> None:
        """Initialize strategy state without future market access."""

    def on_market_frame(
        self,
        context: StrategyContext,
        frame: MarketFrame,
    ) -> Sequence[OrderIntent | OrderGroupIntent]:
        """Return intents from the currently visible synchronized frame."""

    def on_order_event(
        self,
        context: StrategyContext,
        event: OrderEvent | FillEvent,
    ) -> Sequence[OrderIntent | OrderGroupIntent]:
        """React to accepted, rejected, partial, filled, or canceled orders."""

    def on_finish(self, context: StrategyContext) -> None:
        """Finalize strategy state; it must not mutate the ledger directly."""


class PositionSizer(Protocol):
    def size(
        self,
        request: SizingRequest,
        portfolio: PortfolioSnapshot,
        market: MarketSnapshot,
    ) -> SizedOrder:
        """Return precision-adjusted size or a structured rejection."""


class FeeModel(Protocol):
    def cashflow_for(self, fill: FillDraft, state: FeeState) -> Money:
        """Return signed cashflow: negative charge or positive rebate."""


class FundingModel(Protocol):
    def cashflow(
        self,
        position: PositionSnapshot,
        event: FundingRate,
        oracle_price: Price,
    ) -> Money:
        """Return signed USDC funding cashflow for one hourly event."""


class MarginModel(Protocol):
    def assess(
        self,
        portfolio: PortfolioSnapshot,
        marks: Mapping[InstrumentId, Price],
        metadata: MetadataSnapshot,
    ) -> MarginAssessment:
        """Calculate initial/maintenance margin and liquidation candidates."""


class BacktestService(Protocol):
    def validate(self, config: BacktestConfig) -> ValidationReport:
        """Validate configuration, strategy, metadata, and data coverage."""

    def submit(self, config: BacktestConfig) -> BacktestJob:
        """Persist a job and execute it through the configured executor."""

    def get(self, run_id: RunId) -> BacktestRun:
        """Return status, manifest, summary, and artifact references."""
```

### 5.4 Public Python facade

The installed package exposes a small facade over the application services;
domain internals are not required for ordinary use:

```python
from hyperliquid_backtest import BacktestConfig, Toolkit

toolkit = Toolkit.open_local("./var")

report = toolkit.backtests.validate(BacktestConfig.from_yaml("backtest.yaml"))
report.raise_for_errors()

run = toolkit.backtests.submit(report.config)
completed = toolkit.backtests.wait(run.id)

print(completed.summary.net_return)
print(completed.artifacts["fills"])
```

Async data and live-stream methods are available from `toolkit.market_data`.
The CLI calls this local facade directly. The HTTP adapter calls the same
services through dependency injection, preventing a second implementation of
backtest behavior.

### 5.5 Validation rules

- All persisted timestamps are UTC epoch milliseconds. CLI/API inputs accept
  timezone-aware ISO 8601 and normalize to UTC.
- External numeric fields may arrive as JSON strings or numbers depending on
  the endpoint. Parse from their original lexical representation into decimal
  or fixed-point values without routing ledger data through binary float.
- Normalized live events store optional `exchange_event_time`, mandatory
  `received_at`, and timestamp provenance; never fabricate a missing exchange
  timestamp.
- Prices and quantities are quantized before margin, fee, and fill calculation.
- Hyperliquid wire-order precision is enforced by a versioned rule: prices use
  at most five significant figures and no more than `MAX_DECIMALS -
  szDecimals` fractional digits (`MAX_DECIMALS` is six for perps and eight for
  spot), while integer prices remain valid; size uses the instrument's captured
  `szDecimals`.
- Captured order constraints include the current minimum notional (currently
  $10 for perps and 10 quote-token units for spot) and applicable maximum
  market/limit notionals; values are policy-versioned rather than timeless
  constants.
- Duplicate primary keys with different values are hard data-quality errors.
- A time series must be monotonic after normalization; reordering is recorded.
- Leverage must be an integer of at least one and no greater than the captured
  margin tier's maximum for the post-order position notional.
- Cross-margin orders are rejected for instruments marked isolated-only.
- Orders below precision/minimum constraints are rejected or clipped according
  to an explicit `constraint_policy`.
- Initial balance, price, and filled quantity must be positive; signed direction
  belongs in `side`/position quantity.
- End time must be later than start time and within the selected snapshot.
- Pair legs must differ, share a common simulation clock, and have an explicit
  missing-data and legging policy.
- Strict mode rejects missing mark, oracle, funding, margin metadata, or
  executable-price inputs required by the configured model.
- A strict run crossing a listing, delisting, or uncovered metadata-effective
  boundary must load an explicit lifecycle/rule-change event or fail. It cannot
  continue by carrying the last price or today's metadata across that boundary.
- A validator-operated perp delisting event cancels open orders and settles
  positions using the documented one-hour time-weighted spot oracle method.
  Strict mode requires that event; imported ADL events may likewise replay as
  explicit closes, while absent platform-wide ADL state remains a disclosed
  limitation.
- Approximate mode may use configured proxies, but must count and record every
  substitution in the run manifest and data-quality report.

## 6. Market-data workstream

### 6.1 Sources and intended use

| Source | Use | Important limitation |
|---|---|---|
| REST `meta` / `metaAndAssetCtxs` | instrument, leverage, margin, mark/oracle/current funding metadata | current snapshot is not automatically point-in-time history |
| REST `spotMetaAndAssetCtxs` | spot discovery and public prices | spot execution is a separate accounting model |
| REST `candleSnapshot` | recent bar backtests and reconnect backfill | latest 5,000 candles only |
| REST `fundingHistory` | hourly applied-rate events | response lacks the contemporaneous oracle price; exact cashflow also needs historical oracle context; paginate and verify continuity |
| REST `allMids` / `l2Book` | live snapshot and reconciliation | a mid may fall back to last trade; L2 is at most 20 levels/side |
| WebSocket | live mids, candle, trades, BBO, L2, active context | reconnect and gap handling are mandatory |
| Official archive | deeper L2/context/fill reconstruction | requester-pays, delayed, potentially missing, schema variations |
| File import | approved external or self-recorded history | validate provenance/schema and never imply official origin |

### 6.2 Ingestion behavior

1. Resolve the instrument from a captured metadata snapshot.
2. Create a request manifest with source, requested interval, expected keys, and
   rate-limit weight.
3. Page REST ranges using an inclusive/exclusive cursor that prevents both
   dropped and duplicated boundary events.
4. Normalize raw strings and identifiers while preserving the raw payload or
   its checksum.
5. Upsert idempotently into a staging partition.
6. Validate ordering, uniqueness, interval continuity, OHLC invariants,
   non-negative volume, price sanity, and funding cadence.
7. Atomically publish a Parquet partition and update the SQLite catalog.
8. Emit a data-quality report and immutable dataset snapshot ID.

### 6.3 Live behavior

- Seed the adapter from a versioned, configurable upstream-limit profile. As of
  this plan, the documented per-IP REST budget is 1,200 weighted requests per
  minute; `l2Book`/`allMids` weigh 2, most info calls weigh 20, returned
  funding/trade items add weight per 20, and candles add weight per 60.
- Current WebSocket caps include 10 connections, 30 new connections/minute,
  1,000 subscriptions, 10 unique users for user feeds, 2,000 client-sent
  messages/minute, and 100 in-flight posts. Store the applied policy version in
  ingestion provenance because upstream limits can change.
- Pool subscriptions within Hyperliquid limits rather than opening a connection
  per symbol.
- Use heartbeat/staleness detection, exponential backoff with jitter, and a
  bounded reconnect loop.
- Resubscribe after connection recovery.
- Treat L2 messages as replacement snapshots, not deltas.
- Deduplicate trades by the documented composite identity.
- Reconcile a reconnect with REST snapshot/recent data where possible.
- Emit a `DataGap` event when recovery cannot prove continuity.
- `hlbt market record` can persist normalized events for later replay.

### 6.4 Storage

Normalized market partitions:

```text
var/data/{dataset}/{network}/{event_type}/
  instrument={instrument_id}/date={YYYY-MM-DD}/part-*.parquet
```

The SQLite catalog stores datasets, partitions, coverage ranges, schemas,
checksums, source requests, gaps, metadata snapshots, and recorder checkpoints.
Backtests reference an immutable dataset snapshot rather than a mutable path.
A snapshot ID hashes the canonical schema, sorted logical record hashes,
source/request manifests, declared coverage, metadata references, and gap
declarations. It does not depend on Parquet encoding, filenames, partition
write order, or file metadata.

### 6.5 Catalog tables

| Table | Core columns and constraints |
|---|---|
| `datasets` | `id` PK, `created_at_ms`, `network`, `schema_version`, `state`, `manifest_json`, `content_hash` unique |
| `partitions` | `id` PK, `dataset_id` FK, `event_type`, `instrument_id`, `start_ms`, `end_ms`, `row_count`, `path` unique, `sha256`, `source` |
| `data_gaps` | `id` PK, `dataset_id` FK, `instrument_id`, `event_type`, `start_ms`, `end_ms`, `reason`, `severity`, `resolved_by_partition_id` nullable |
| `metadata_snapshots` | `id` PK, `network`, `effective_at_ms`, `schema_version`, `payload_path`, `sha256` unique |
| `checkpoints` | composite PK over `source`, `stream`, `instrument_id`; `cursor_json`, `updated_at_ms` |
| `jobs` | `id` PK, `kind`, `state`, `created_at_ms`, `started_at_ms`, `finished_at_ms`, `request_hash`, `cancel_requested`, `heartbeat_ms`, `error_json` |
| `runs` | `id` PK/FK to job, `dataset_id` FK, `config_hash`, `strategy_hash`, `result_hash`, `manifest_path`, `summary_json` |
| `artifacts` | composite PK `run_id`, `name`; `media_type`, `path`, `size_bytes`, `sha256`, `schema_version` |

Indexes cover `(instrument_id, event_type, start_ms, end_ms)`, job
`(state, created_at_ms)`, and all foreign keys. File publication and the catalog
transaction must follow a recoverable two-phase staging protocol so the catalog
never points at a partially written artifact.

## 7. Simulation semantics

### 7.1 Fidelity modes

| Mode | First release? | Fill evidence | Claims |
|---|---|---|---|
| `bar` | Yes | OHLCV plus configured spread/slippage | Research-grade approximation |
| `trade` | Later | ordered public trades | Better trigger/order timing; no queue position |
| `l2` | Later | ordered book snapshots/trades | Depth-aware replay; still no exact private queue state |

Every summary and artifact must display the selected mode. Unsupported precision
must result in validation failure rather than silently using a weaker model.

### 7.2 Event ordering and look-ahead prevention

For events sharing a timestamp, the engine uses a stable event priority and
source sequence. The initial policy is:

1. resolve the funding record and corresponding point-in-time mark/oracle
   context, but do not expose that event to the strategy yet;
2. apply funding to the position held immediately before the cutoff; a
   `FundingRate` must carry its oracle price or a verifiable oracle-event
   reference, and strict mode fails if the cutoff value/order is unavailable;
3. assess maintenance margin and process required liquidation before new
   strategy actions;
4. evaluate already-resting triggers/orders against the current executable
   event;
5. post fills, fees, PnL, and OCO changes;
6. mark the portfolio and publish the visible market frame;
7. call the strategy; and
8. queue newly created orders for the next eligible event.

The priority is versioned in the run manifest. A strategy receiving a completed
bar at time `t` cannot receive a fill at that bar's closing price by default.
This is a toolkit replay policy, not a documented Hyperliquid same-timestamp
protocol guarantee. Preserve block/source ordering when available; otherwise
record same-timestamp ordering as an approximation.

### 7.3 Fill model

Bar mode initially supports:

- **Market:** next eligible event plus configured half-spread, slippage, and
  latency. Hyperliquid-realistic mode represents a market order as an
  aggressive IOC limit with an explicit protection cap; quantity outside the
  cap remains unfilled and is canceled.
- **Limit:** eligible only if a later bar crosses the limit; gap price
  improvement is configurable and queue priority is never implied.
- **Stop-market:** strict Hyperliquid mode triggers on mark price and submits
  the protected aggressive IOC behavior above. A candle, trade, mid, or oracle
  trigger proxy is allowed only in named approximate mode.
- **Stop-limit:** trigger creates a limit order that may remain unfilled.
- **Partial fill:** optional maximum participation of bar volume; disabled only
  when the manifest explicitly declares unlimited synthetic liquidity.
- **Maker/taker role:** derived from order behavior where possible, otherwise
  explicitly selected by policy; never guessed invisibly.

When the same OHLC bar touches both take-profit and stop-loss and lower-frequency
data cannot determine chronology, the default `pessimistic` policy chooses the
adverse outcome. Other allowed policies are `optimistic`, `nearest_to_open`, and
`reject_ambiguous`. The summary reports an ambiguity count.

The run must also select `mark_to_market` or `force_close` as its end-of-run
policy. Open positions may never disappear silently; a forced close produces a
normal fill and costs, while mark-to-market preserves unrealized PnL.

### 7.4 USDC, quantity, and position sizing

Perpetual USDC input must use an unambiguous sizing type:

- `fixed_base`: exact base quantity;
- `fixed_notional_usdc`: `base_qty = notional_usdc / expected_fill_price`;
- `equity_notional_fraction`: fraction of current equity used as notional;
- `fixed_margin_usdc`: `notional = margin_usdc * leverage`;
- `equity_margin_fraction`: fraction of equity committed as margin, multiplied
  by leverage;
- `risk_fraction`: risk a fraction of equity using entry-to-stop distance;
- `volatility_target`: size from configured volatility/ATR and risk budget; and
- pair sizing: fixed ratio, equal-dollar, beta/hedge ratio, or
  strategy-supplied leg notionals.

After sizing, the pipeline applies lot rounding, position/exposure limits,
available-margin checks, and `reject` or `clip` policy. The requested size and
the final accepted size are both recorded. Sizing uses a currently observable
reference price, never a future fill. Margin and risk are revalidated at the
actual fill after gaps/slippage; `risk_fraction` is a target under the configured
execution assumptions, not a guaranteed maximum loss.

### 7.5 Fees and funding

Fee models:

1. `zero` for isolated debugging only;
2. `static` maker/taker basis points;
3. `schedule_snapshot` captured with an effective timestamp;
4. optional wallet-specific current rates from `userFees`; and
5. later, dynamic rolling-volume/rebate and HIP-3 modifiers.

Fees are calculated on each partial fill and each pair leg. The normalized
ledger uses one convention: `fee_cashflow < 0` is a charge and
`fee_cashflow > 0` is a rebate. Any raw Hyperliquid `fee` field is preserved
separately with its source convention. The run must record whether the schedule
is historically exact, point-in-time captured, or a user-supplied approximation.

Funding is a discrete hourly ledger event using signed position size, oracle
price, and the returned hourly rate. Missing funding or oracle inputs fail
strict mode. Approximate mode requires a named oracle proxy and records its use.

### 7.6 Margin, leverage, and liquidation

- Initial margin is
  `abs(position_size) * mark_price / selected_leverage`.
- Maintenance margin uses the captured margin table, its tier rates, and
  maintenance deductions.
- V1 models Hyperliquid Standard account mode on the default
  validator-operated perp DEX.
- Cross margin uses the equity and cross positions in that supported
  DEX/collateral pool; it does not silently combine separate DEX or spot
  balances.
- Isolated margin uses the assigned isolated balance and position only.
- Unrealized PnL and liquidation checks use mark price.
- If historical mark data is unavailable, a configured proxy may be used only
  in approximate mode.
- V1 uses a declared `full_close_approximation`: a maintenance breach closes
  the affected position at a modeled executable price. It posts applicable
  execution fees and slippage, but no invented separate “clearance fee.”
- A later exact liquidation mode must implement point-in-time partial-close
  thresholds, cooldown behavior, book execution attempts, and backstop takeover
  before claiming closer Hyperliquid parity.
- Every liquidation generates explicit order, fill, position-close, and ledger
  records. It is not represented as an unexplained equity reset.
- Pair positions are assessed at portfolio level in cross mode. Because public
  bar data does not establish Hyperliquid's exact liquidation sequencing, the
  simulator uses a versioned close-priority/partial-close policy and labels that
  outcome approximate unless replay evidence establishes the actual sequence.

### 7.7 Take-profit and stop-loss

An entry can attach a reduce-only exit plan with:

- fixed trigger price;
- percentage or absolute distance from average entry;
- risk/reward multiple;
- ATR/volatility distance;
- trailing stop by absolute, percentage, or volatility distance;
- partial take-profit levels; and
- position-level or pair-level combined-PnL exit.

The engine distinguishes exchange-compatible and synthetic policies:

- `parent_tpsl`: children are fixed to the parent size, remain unplaced until
  the parent fully fills, and are canceled when a partially filled parent is
  manually canceled; documented margin-cancel behavior is modeled separately;
- `position_tpsl`: covers the whole current position unless an explicit fixed
  size is supplied; and
- `synthetic_position_bracket`: toolkit-managed reduce-only OCO children may
  resize with the current position.

Hyperliquid-compatible TP/SL always triggers on mark price. Market TP/SL uses
the documented, versioned protection tolerance (currently 10%); trigger and
execution prices remain separate. Auto-resizing brackets, ATR/volatility exits,
trailing stops, and combined pair-PnL exits are synthetic toolkit policies and
are labeled accordingly.

For trailing stops, the configuration declares whether the anchor update occurs
before trigger evaluation. A bar containing both a new favorable extreme and a
stop touch is intrabar-ambiguous and follows the selected conservative policy.
Reversal or manual close cancels any now-stale reduce-only children.

### 7.8 Pair trading

A pair is an `OrderGroup` containing exactly two independently tradeable legs.
The pair subsystem must:

- align bar mode by completed interval key;
- advance trade, L2, and live modes on the union of leg events, exposing
  point-in-time as-of values with age/staleness metadata;
- allow a fresh as-of value to inform a signal, but use only that leg's own
  quote/book/trade event as its executable price;
- expose fixed, equal-dollar, beta-neutral, and custom hedge ratios;
- require beta to be supplied point-in-time or estimated from a trailing window
  ending strictly before the decision event, persisting the fitted value and
  input-window hash;
- quantize both legs, then report residual delta/hedge error;
- require both legs to use the same modeled DEX/collateral pool when sharing
  cross margin, otherwise assign separate margin pools;
- apply fees, funding, margin, TP/SL, and liquidation per leg;
- default to independent-leg execution with modeled latency, rejection,
  residual exposure, and unwind cost;
- permit `all_or_none_at_frame` only as a counterfactual synthetic research
  policy and reject it in Hyperliquid-realistic mode;
- support `allow_legging` and `unwind_on_second_leg_failure` policies;
- record the fill-time difference and temporary unhedged exposure;
- support leg-level exits and combined spread/PnL exits; and
- report gross exposure, net exposure, hedge error, and per-leg attribution.

“Atomic” pair filling is a simulation policy, not a claim about Hyperliquid
execution.

## 8. Configuration contract

All entry points consume the same versioned Pydantic schema. YAML and JSON are
supported at the boundary and canonicalized to JSON for hashing.

```yaml
schema_version: 1

run:
  name: btc_sma_example
  initial_balance_usdc: "10000"
  start: "2026-06-01T00:00:00Z"
  end: "2026-06-30T00:00:00Z"
  seed: 42
  strict_data: true

data:
  dataset_snapshot: "sha256:..."
  fidelity: bar
  interval: 5m
  instruments:
    - network: mainnet
      market_kind: perp
      symbol: BTC

strategy:
  entrypoint: "hyperliquid_backtest.strategies.examples.sma:SmaCross"
  parameters:
    fast: 20
    slow: 100

account:
  account_abstraction_mode: standard
  margin_mode: cross
  leverage:
    BTC: 3

sizing:
  type: equity_notional_fraction
  fraction: "0.50"
  constraint_policy: reject

execution:
  signal_fill: next_bar_open
  intrabar_policy: pessimistic
  end_of_run: mark_to_market
  spread_bps: "1.0"
  slippage:
    type: fixed_bps
    bps: "2.0"
  volume_participation: "0.10"

costs:
  fees:
    type: static
    taker_bps: "4.5"
    maker_bps: "1.5"
  funding:
    enabled: true
    missing_policy: error

risk:
  max_gross_leverage: "3"
  max_position_notional_usdc: "20000"
  exit_plan:
    mode: synthetic_position_bracket
    trigger_price: mark
    take_profit_percent: "8"
    stop_loss_percent: "3"
    trailing_stop_percent: null

outputs:
  root: "./var/runs"
  export_csv: false
```

`strategy.entrypoint` must resolve through an installed allowlist in server
mode. The local CLI may allow an explicitly trusted import path.

## 9. CLI framework

### 9.1 Command surface

```text
hlbt doctor

hlbt instruments sync [--network mainnet|testnet]
hlbt instruments list [--kind perp|spot] [--json]
hlbt instruments show INSTRUMENT

hlbt data fetch candles --instrument ... --interval ... --start ... --end ...
hlbt data fetch funding --instrument ... --start ... --end ...
hlbt data import --type candles|trades|contexts|funding --file ...
hlbt data inspect --dataset SNAPSHOT
hlbt data gaps --dataset SNAPSHOT

hlbt market watch --instrument ... --feed mid|bbo|trades|candle|context
hlbt market record --instrument ... --feed ... --output ...

hlbt strategy list
hlbt strategy validate --config backtest.yaml

hlbt backtest run --config backtest.yaml [--wait] [--json]
hlbt backtest status RUN_ID
hlbt backtest show RUN_ID [--json]
hlbt backtest trades RUN_ID [--format table|json|csv]
hlbt backtest export RUN_ID --format json|csv|parquet --output ...
hlbt backtest cancel RUN_ID

hlbt api serve --host 127.0.0.1 --port 8000
```

### 9.2 CLI behavior

- Human-readable tables go to stdout; diagnostics/progress go to stderr.
- `--json` produces stable machine-readable output with no decorative text.
- Exit codes: `0` success, `2` validation/configuration error, `3` data-quality
  error, `4` upstream/network error, `5` simulation failure, `130` canceled.
- Long fetch and backtest commands show completed/total work, rate-limit waits,
  elapsed time, and run ID.
- A failed command prints a concise cause and remediation, while the structured
  log retains the traceback and context.

## 10. HTTP and WebSocket API framework

The HTTP API is a thin adapter over the same application services. Backfills and
backtests are durable asynchronous jobs; submission returns `202 Accepted`.

### 10.1 Endpoints

| Method and path | Purpose |
|---|---|
| `GET /healthz` | process liveness |
| `GET /readyz` | storage and service readiness |
| `GET /v1/instruments` | filterable, paginated instrument list |
| `GET /v1/instruments/{id}` | captured metadata and precision |
| `POST /v1/data/backfills` | submit candle/funding backfill |
| `GET /v1/data/backfills/{id}` | job status and data-quality result |
| `GET /v1/datasets` | list immutable dataset snapshots |
| `GET /v1/datasets/{id}` | coverage, sources, gaps, and schema |
| `GET /v1/market/snapshot` | current public snapshot |
| `WS /v1/market/stream` | normalized live public events and gap status |
| `POST /v1/market/recordings` | start a bounded allowlisted public-data recording |
| `GET /v1/market/recordings/{id}` | recording coverage, status, and gaps |
| `POST /v1/market/recordings/{id}/stop` | stop and publish the recording snapshot |
| `GET /v1/strategies` | allowlisted strategy schemas |
| `POST /v1/strategies/validate` | validate configuration without running |
| `POST /v1/backtests` | submit a backtest |
| `GET /v1/backtests/{run_id}` | status, manifest, summary, artifact links |
| `POST /v1/backtests/{run_id}/cancel` | request cooperative cancellation |
| `GET /v1/backtests/{run_id}/orders` | cursor-paginated order ledger |
| `GET /v1/backtests/{run_id}/fills` | cursor-paginated fills |
| `GET /v1/backtests/{run_id}/equity` | downsampled or full equity data |
| `GET /v1/backtests/{run_id}/artifacts/{name}` | download a result artifact |
| `GET /openapi.json` | generated contract |

### 10.2 API rules

- Use `/v1` versioning and Pydantic request/response models.
- Return RFC 9457-style problem details with a stable error code.
- Use cursor pagination for event ledgers.
- Accept an `Idempotency-Key` for job submission.
- Include run/dataset IDs and correlation IDs in headers and logs.
- Do not return local absolute paths; artifact access goes through a constrained
  download route.
- Bind to localhost by default, disable permissive CORS, cap request bodies, and
  impose job/stream resource limits.
- Remote deployment requires an explicit bearer-token or upstream
  authentication configuration and TLS termination.
- Strategy uploads and Python source in request bodies are forbidden.

### 10.3 Job execution

Define a `JobExecutor` port. V1 uses a bounded local process pool so CPU-heavy
backtests do not block the async API loop. SQLite stores:

`queued -> running -> succeeded | failed | cancel_requested -> canceled`

Workers heartbeat, write artifacts to a temporary run directory, and atomically
publish only a completed manifest. A later executor can use an external queue
without changing CLI/API contracts.

## 11. Result and deliverable specifications

Each run publishes:

```text
var/runs/{run_id}/
├── manifest.json
├── config.canonical.json
├── summary.json
├── data_quality.json
├── orders.parquet
├── fills.parquet
├── ledger.parquet
├── positions.parquet
├── equity.parquet
├── pair_attribution.parquet      # present for pair runs
└── run.log.jsonl
```

- `manifest.json`: run ID, timestamps, status, code/dependency version, strategy
  entrypoint/hash, canonical config hash, seed, dataset/metadata hashes, fidelity,
  event-priority version, simulation hash, and all approximations.
- `summary.json`: initial/ending equity, net/annualized return where meaningful,
  realized/unrealized PnL, max drawdown, volatility, Sharpe, Sortino, Calmar,
  win/loss rate, profit factor, exposure, turnover, fees, funding, slippage,
  liquidations, ambiguity count, and data-quality status.
- `orders.parquet`, `fills.parquet`, and `ledger.parquet`: immutable,
  schema-versioned audit records.
- `positions.parquet`: time-series or lifecycle snapshots including margin and
  PnL.
- `equity.parquet`: timestamp, cash, reserved margin, realized/unrealized PnL,
  fees, funding, and equity.
- `pair_attribution.parquet`: pair/group ID, both legs, gross/net exposure,
  hedge error, legging duration, and per-leg PnL/cost attribution.
- `data_quality.json`: requested/actual coverage, gaps, duplicates, repairs,
  proxy substitutions, staleness, and strict/approximate outcome.
- `run.log.jsonl`: structured operational events without secrets.

The `simulation_hash` covers canonical configuration (excluding operational
metadata), the logical dataset snapshot hash, metadata content hashes, the
strategy code digest, engine-versioned semantics, and ordered canonical domain
events. Domain
order/fill IDs included in it are deterministically derived. Run/job IDs,
creation/completion times, logs, file metadata, and Parquet encoding are
excluded. Reproducibility requires logical event equality, not byte-identical
artifact files.

CSV is an explicit export generated from canonical Parquet, not a second source
of truth. Dates use ISO 8601 in JSON/CSV and epoch milliseconds in Parquet.

## 12. Implementation phases

Each phase ends with a working vertical slice and a reviewable definition of
done. The sequence is dependency-based; calendar estimates should follow only
after the decision gates in section 2.4 are approved.

### Phase 0 — Specification lock and project foundation

Work:

- confirm v1 instrument, DEX, margin, fidelity, and live-data boundaries;
- create architecture decision records for accounting, data fidelity, event
  ordering, storage, and strategy security;
- scaffold `pyproject.toml`, package layout, configuration schema, logging,
  quality tools, and CI;
- define domain IDs, errors, `Decimal`/fixed-point policy, and clock abstractions;
- approve a reference performance fixture, machine profile, maximum RSS, and
  runtime target;
- capture representative official fixtures for metadata, candles, funding,
  trades, books, and WebSocket messages.

Exit criteria:

- `hlbt doctor`, `hlbt --help`, and `/healthz` work;
- config and core event schemas validate;
- CI runs lint, types, unit tests, and dependency checks;
- fixture provenance and expected schemas are documented.

### Phase 1 — Market-data vertical slice

Work:

- implement metadata-backed `InstrumentRegistry`;
- implement weighted rate limiter and REST pagination;
- fetch/normalize candles and funding;
- import or record contemporaneous mark/oracle asset contexts and link them to
  funding/liquidation events; strict economics remain unavailable for periods
  without this context;
- implement Parquet partitions, SQLite catalog, dataset snapshots, and gap
  reports;
- implement live mid/candle/trade/BBO/context subscriptions;
- add reconnect, resubscribe, dedupe, staleness, and recording;
- expose data operations through CLI and API.

Exit criteria:

- a user can sync instruments, download the available BTC candle/funding range,
  inspect coverage, and receive a stable snapshot ID;
- CLI and HTTP return the same normalized instrument/data models;
- a forced WebSocket disconnect reconnects without duplicate events and reports
  any unprovable gap;
- over-retention candle requests fail with an honest coverage error.

### Phase 2 — Deterministic single-perpetual engine

Work:

- implement clock, event queue, strategy context, order lifecycle, market/limit
  fills, portfolio ledger, and position accounting;
- implement `fixed_base`, `fixed_notional_usdc`,
  `equity_notional_fraction`, `fixed_margin_usdc`,
  `equity_margin_fraction`, `risk_fraction`, and `volatility_target` sizing;
- implement static spread, slippage, and maker/taker fee models;
- enforce next-event fill semantics and exchange precision;
- add result artifacts and core metrics;
- ship example buy-and-hold and moving-average strategies.

Exit criteria:

- long, short, scale-in, partial close, full close, and reversal reconcile to
  exact golden ledgers;
- CLI, Python, and HTTP produce the same result hash;
- repeated runs have logically identical canonical events and the same
  simulation hash;
- no strategy test can access or fill from future data.

### Phase 3 — Hyperliquid economics and protective orders

Work:

- add historical funding and signed funding ledger postings;
- implement metadata-driven cross/isolated initial and maintenance margin;
- implement tier-aware margin deductions and insufficient-margin behavior;
- add mark-aware PnL and the declared `full_close_approximation` liquidation
  model; reserve partial/cooldown/backstop parity for the later exact mode;
- implement stop-market, stop-limit, take-profit, bracket/OCO, partial exits,
  trailing exits, and intrabar ambiguity policies;
- add fee schedule snapshots and wallet-current fee import as optional inputs.

Exit criteria:

- positive and negative funding signs match official-style fixtures;
- fees, rebates, funding, PnL, and equity reconcile independently;
- margin rejection and cross/isolated liquidation scenarios pass golden tests;
- gap-through, both-exits-touched, partial-entry, and unfilled trigger-limit
  scenarios have documented deterministic outcomes.

### Phase 4 — Pair trading

Work:

- implement synchronized multi-instrument frames and missing-leg policies;
- add two-leg group orders and fixed/equal-dollar/custom hedge ratios;
- implement realistic independent-leg execution plus synthetic all-or-none
  research mode, legging, failed-second-leg unwind, group exits, and pair risk
  limits;
- apply the configured cross/isolated margin pool and costs per leg;
- add pair attribution and sample mean-reversion strategy.

Exit criteria:

- a two-perp pair run records group and leg lifecycles;
- stale prices cannot be used as executable fills;
- partial/rejected second-leg cases expose and then unwind or retain risk exactly
  as configured;
- residual delta after rounding and all per-leg fees/funding are reported.

### Phase 5 — Hardening and v1 release

Work:

- complete API idempotency, cancellation, pagination, artifact downloads, local
  authentication option, and OpenAPI contract tests;
- add chunked execution, profiling, resource caps, crash recovery, and catalog
  repair tools;
- complete end-to-end documentation and example configurations;
- add installation package, semantic versioning, migration policy, and release
  checklist;
- run fixture drift checks against the current official public API.

Exit criteria:

- the approved reference fixture (approximately 5.26 million ordered bars for
  one year of one-minute data across ten assets) completes within the Phase 0
  runtime and maximum-RSS budgets, with memory bounded independently of total
  row count;
- interrupted downloads resume and interrupted runs end in a truthful durable
  state;
- a clean machine can install, fetch data, run examples, inspect results, and
  start the API from documented commands;
- all v1 acceptance criteria in section 14 pass.

### Post-v1 fidelity phases

- trade replay with latency and participation models;
- L2 replay with depth walking and partial fills;
- exact partial/cooldown/backstop liquidation replay when required inputs exist;
- full L2/fill archive reconstruction and legacy-schema migration;
- point-in-time dynamic fee-tier simulation;
- spot long/flat accounting, followed only later by explicit borrow/interest;
- live paper-strategy execution;
- optimization, walk-forward validation, and scenario sweeps; and
- UI clients consuming the stable HTTP/WebSocket API.

## 13. Test and quality strategy

### 13.1 Test layers

- **Unit:** rounding, signed PnL, average entry, fees, funding, sizing, OCO,
  margin tiers, liquidation, metrics.
- **Property/invariant:** no negative impossible quantities, ledger balances,
  round-trip conservation, long/short symmetry, split-fill equivalence,
  deterministic ordering.
- **Golden scenarios:** small human-verifiable event streams with exact order,
  fill, position, and ledger outputs.
- **Adapter contract:** recorded official payloads and schema-drift detection.
- **Integration:** REST pagination, Parquet/catalog atomicity, process jobs,
  CLI/API parity.
- **Network smoke:** opt-in tests against public testnet/mainnet read endpoints;
  never part of deterministic default CI.
- **Failure injection:** timeouts, 429s, disconnects, corrupt partitions,
  worker crash, cancellation, and disk-full handling.
- **Performance:** chunk-size and memory ceiling benchmarks on multi-asset bars.

### 13.2 Accounting invariant

At every portfolio snapshot, the ledger must reconcile:

```text
equity =
    initial_equity
  + gross_realized_pnl
  + unrealized_pnl
  + fee_cashflow
  + funding_cashflow
  + explicit_adjustments
```

Reserved margin changes availability, not equity, and therefore cannot be
counted as a cost. `fee_cashflow` is negative for charges and positive for
rebates; funding uses the same cashflow sign convention. Any backstop loss is an
explicit adjustment, not an invented Hyperliquid liquidation fee.

### 13.3 Required golden cases

- long and short profitable/unprofitable round trips;
- scale-in at multiple prices and partial close;
- reversal through zero;
- maker fee, taker fee, and negative maker rebate;
- positive funding with long debit/short credit;
- negative funding with short debit/long credit;
- exact lot/tick boundary and rejected below-minimum notional;
- insufficient initial margin;
- cross and isolated maintenance breach;
- gap-through stop;
- TP and SL touched in one bar;
- trigger-limit that never fills;
- parent TP/SL activation/cancel behavior after partial/full parent fills;
- position TP/SL fixed-size and whole-position behavior;
- synthetic bracket resize after a partial entry/exit;
- pair success, delayed leg, rejected leg, forced unwind, and hedge residual;
- end-of-run open-position mark-to-market; and
- missing mark/oracle/funding in strict and approximate modes.

## 14. V1 acceptance criteria

V1 is complete only when:

- historical market data and live public price streams are accessible through
  both CLI and API;
- every stored dataset reports source, exact coverage, gaps, schema, and hash;
- a user can run configurable USDC-collateralized perp long and short strategies;
- all required position-sizing modes validate and obey precision/margin rules;
- maker/taker fees, rebates, hourly funding, leverage, cross/isolated margin,
  and liquidation are separately visible in the ledger;
- TP, SL, trailing, bracket/OCO, gap, and ambiguous-bar behavior are
  deterministic and configurable;
- a two-leg pair run supports hedge sizing, legging policy, combined exits, and
  leg-level attribution;
- CLI, Python API, and HTTP API return equivalent results for the same request;
- invalid configuration/data fails with actionable errors and non-zero CLI
  status;
- identical inputs yield the same canonical ledger and result hash;
- all accounting and no-look-ahead invariants pass;
- live reconnection tests do not duplicate events and report unrecoverable gaps;
- runs never silently substitute current metadata for missing historical
  metadata;
- every result names its fidelity and approximation policies; and
- no wallet secret or real-trading route exists in the package.

## 15. Risks and mitigations

| Risk | Effect | Mitigation |
|---|---|---|
| Public candle retention is too short | Biased or unusably short backtests | Local recorder, explicit imports/archive workstream, coverage gate |
| Historical mark/oracle/metadata gaps | Incorrect liquidation/funding | Strict mode failure; named proxy only in approximate mode |
| OHLC cannot reveal intrabar order | Optimistic TP/SL/fills | Pessimistic default, ambiguity count, finer-data modes |
| Current fee schedule used historically | Misstated costs | Versioned fee models and explicit accuracy label |
| Pair legs assumed atomic | Hidden legging risk | Group lifecycle, delay/rejection/unwind policies, residual exposure metrics |
| Cross-margin accounting bugs | Incorrect equity/liquidation | Double-entry-style ledger, invariants, exact golden scenarios |
| Numeric rounding drift | Impossible sizes or non-reproducible PnL | Decimal/fixed-point parsing and metadata-driven quantization |
| API schema/rate-limit changes | Broken ingestion | Fixture drift tests, capability adapters, weighted limiter |
| WebSocket disconnect/gap | Missing or duplicate events | Checkpoints, reconnect/reconcile, composite dedupe, gap events |
| Untrusted strategy execution | Host compromise | Installed allowlist; no source upload; local bind and resource caps |
| Large runs exhaust memory | Service instability | Streaming readers, bounded queues, chunked writers, process limits |

## 16. First implementation backlog

After the decisions in section 2.4 are accepted, the first coding tranche should
be:

1. scaffold the package, CI, configuration versioning, and error taxonomy;
2. define immutable instrument, market-event, order, fill, ledger, and run models;
3. add official payload fixtures and the metadata/instrument registry;
4. implement recent candle and funding fetch with rate-aware pagination;
5. implement data validation, Parquet storage, catalog, and snapshot hashing;
6. expose that vertical slice through `hlbt` and `/v1`;
7. implement the event clock and a one-position USDC ledger;
8. pass exact long/short round-trip golden tests;
9. add the strategy and sizing protocols; and
10. ship the first end-to-end example before expanding order types or pairs.

This ordering validates the hardest external constraint—usable, auditable
historical data—before investing in sophisticated simulation features.

## 17. Primary references

- [Hyperliquid API overview](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api)
- [Info endpoint and candle limitations](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint)
- [Perpetual metadata and funding endpoints](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals)
- [Spot metadata](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/spot)
- [Asset IDs](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/asset-ids)
- [Tick and lot size](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/tick-and-lot-size)
- [API error responses](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/error-responses)
- [WebSocket behavior](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket)
- [WebSocket subscriptions and schemas](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions)
- [Rate limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits)
- [Official historical data/archive](https://hyperliquid.gitbook.io/hyperliquid-docs/historical-data)
- [Contract specifications](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/contract-specifications)
- [Fees](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)
- [Funding](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding)
- [Margining](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/margining)
- [Margin tiers](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/margin-tiers)
- [Liquidations](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/liquidations)
- [Account abstraction modes](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/account-abstraction-modes)
- [Order types](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/order-types)
- [Take-profit and stop-loss](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/take-profit-and-stop-loss-orders-tp-sl)
- [Robust price indices](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/robust-price-indices)
- [Auto-deleveraging](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/auto-deleveraging)
- [Delisting](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/delisting)
- [Official Python SDK](https://github.com/hyperliquid-dex/hyperliquid-python-sdk)
