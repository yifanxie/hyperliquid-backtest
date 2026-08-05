# Hyperliquid Backtest Bench UI

This folder contains the React/Vite frontend for the Hyperliquid backtest
bench. It is a browser application, not a standalone HTML file. Opening
`ui/index.html` with a `file://` URL will not work because that source entry
loads TypeScript/JSX modules and expects an HTTP server.

## Recommended: run the built UI and API together

Run these commands from the repository root:

```bash
uv sync --extra dev

cd ui
npm ci
npm run build
cd ..

PYTHONPATH=src \
  uv run --extra dev python -m hyperliquid_backtest_ui.cli serve \
  --host 127.0.0.1 \
  --port 8765 \
  --ui-root var/ui \
  --core-var-root var \
  --legacy-root backtest_runs
```

Then open this URL in a browser:

```text
http://127.0.0.1:8765/
```

Do not open `ui/index.html` directly. The UI server serves the compiled
`ui/dist` files and the API from the same origin.

The server is local-only by default. It stores UI state under `var/ui/` and
core backtest artifacts under `var/`; these paths are ignored by Git.

## Development mode with Vite

Use two terminals. In the first, start the Python API:

```bash
PYTHONPATH=src \
  uv run --extra dev python -m hyperliquid_backtest_ui.cli serve \
  --host 127.0.0.1 \
  --port 8765 \
  --ui-root var/ui \
  --core-var-root var \
  --legacy-root backtest_runs \
  --dev-origin http://127.0.0.1:5173
```

In the second, start Vite:

```bash
cd ui
npm ci                 # use npm install if package-lock.json has changed
npm run dev
```

Open:

```text
http://127.0.0.1:5173/
```

Vite proxies `/api` requests to the Python server at
`http://127.0.0.1:8765`.

## Common commands

Run these from `ui/`:

```bash
npm run build          # type-check and create ui/dist
npm test               # run frontend unit tests
npm run dev            # start the Vite development server
npm run preview        # preview the latest production build
```

Run the Python backend checks from the repository root:

```bash
uv run --extra dev pytest -q
PYTHONPATH=src \
  uv run --extra dev python -m hyperliquid_backtest_ui.cli serve --help
```

## Basic workflow

1. Open **New Run**.
2. Enter a unique run name and choose the data, account, strategy, sizing,
   execution, fee, funding, risk, and benchmark options.
3. Select **Validate** to review errors, warnings, the canonical YAML, and the
   exact command that will be executed.
4. Select **Queue Run** to start the sequential local backtest worker.
5. Open **History** to inspect status, summary metrics, logs, artifacts, and
   the chart.
6. From a completed run, use **Copy as new** to create an editable draft.

Custom numeric CSV series can be attached from a run detail page. Use the
**Download CSV template** action first; the file must follow the timestamp and
numeric-column rules shown by the UI.

## Import an existing `backtest_runs` experiment

Existing CLI runs are discovered from a local import folder. By default, that
folder is `backtest_runs` in the repository root:

```bash
PYTHONPATH=src \
  uv run --extra dev python -m hyperliquid_backtest_ui.cli serve \
  --host 127.0.0.1 \
  --port 8765 \
  --ui-root var/ui \
  --core-var-root var \
  --legacy-root backtest_runs
```

In the UI:

1. Open **History**.
2. In **Import existing backtest runs**, choose a folder under `backtest_runs`.
3. Select one or more discovered runs.
4. Select **Import selected** (or **Import all** for the current folder).
5. Select the imported run in the **Runs** list to view its summary, prompt,
   artifacts, and chart.

The importer looks for previous run artifact folders shaped like:

```text
backtest_runs/<experiment>/results/runs/<engine_run_id>/
```

It reads the artifact folder plus adjacent experiment files when available:
`input.yaml`, `original_prompt.md`, and `test_summary.md`. Imported artifacts
are copied into the UI's managed `var/ui/runs/<execution_id>/` directory and
are not rerun. Imported runs keep the original display name; use the displayed
timestamp and engine run ID to distinguish runs with the same name.

To remove a terminal run, select **Delete**, then choose **Confirm Delete** or
**Cancel**. The UI does not require typing the run name. A short-lived,
one-use confirmation token still protects the deletion, and the execution
folder is moved to the local trash directory with a database tombstone.

If your previous runs live somewhere else, start the local server with a
different import root:

```bash
PYTHONPATH=src \
  uv run --extra dev python -m hyperliquid_backtest_ui.cli serve \
  --legacy-root /path/to/backtest_runs
```

The browser still sends only folder-relative selections; the server rejects
absolute paths and `..` traversal outside `--legacy-root`.

## Troubleshooting

### The `file://` page is blank or cannot load

This is expected. Start the backend, build the frontend, and use
`http://127.0.0.1:8765/` instead.

### The root URL returns 404 or only the API is available

Build the frontend from `ui/` and restart the backend:

```bash
npm ci
npm run build
cd ..
PYTHONPATH=src \
  uv run --extra dev python -m hyperliquid_backtest_ui.cli serve \
  --host 127.0.0.1 \
  --port 8765
```

The server can serve the app only when `ui/dist/` exists.

### Port 8765 is already in use

If it is an existing Backtest UI server, use the URL it is already serving.
Otherwise, choose another backend port, for example:

```bash
PYTHONPATH=src \
  uv run --extra dev python -m hyperliquid_backtest_ui.cli serve \
  --host 127.0.0.1 \
  --port 8766
```

Then open `http://127.0.0.1:8766/`. For Vite development mode, keep the API
on port 8765 unless you also update the `/api` proxy in `vite.config.ts`.

### The browser reports a host or CSRF error

Use the exact local origin shown above. The server intentionally rejects
unexpected `Host` and `Origin` values and requires its in-memory CSRF token on
state-changing requests.

## Scope and safety

- The UI is local-first and binds to `127.0.0.1` by default.
- Backtests use public market data and simulated accounts; the toolkit does
  not sign transactions or place live orders.
- Do not expose the UI server to a public network without adding an
  authenticated deployment boundary.
- Do not commit `var/`, `ui/node_modules/`, or `ui/dist/`.
