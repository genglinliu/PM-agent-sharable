# Personal Agent Web Environment

A standalone browser environment for interacting with a personal agent across
simulated apps. This is the current Web environment, exported on 2026-11-05.

## Run

Install Python 3.11 and uv, then:

```bash
make setup
make web ARGS="--key-file /absolute/path/to/your-key.txt"
```

Open http://127.0.0.1:8770/, create a workspace, grant the app access you want,
and click **Start assistant**. The key file must contain your own OpenAI API key.
The client reads `--key-file`, not the OPENAI_API_KEY environment variable.
The default model is gpt-6-luna; override it with `--model` in ARGS if needed.
Starting the server does not call a model. Starting or using the assistant and
simulated characters can consume your API allowance.

```bash
# Bundled daily-price replay; no market-data network access.
make web-replay ARGS="--key-file /absolute/path/to/your-key.txt"
# Mobile access through a public Cloudflare tunnel; requires cloudflared.
make web-mobile ARGS="--key-file /absolute/path/to/your-key.txt"
# Local component checks; Node.js is needed for the UI/chart checks.
make test
```

The optional tunnel has no login. Its URL provides access to this simulated
workspace while the process is running; keep your computer running to use it.

## Included

- Mail, calendar, contacts, messages, reminders, shopping, files and other simulated apps.
- Separate bank and brokerage accounts, holdings, cash flows, and local simulated
  transfers and stock orders with confirmation of the specific action.
- Live public price/event reads, bundled replay data, line/candlestick charts,
  daily-bar deduplication, and 15-minute 1D/1W views for live intraday data.
- Larger responsive chat, Allow all app access, scoped permissions and expiry,
  deterministic permission receipts, and recursive strict tool schemas.
- Persistent Markdown memory, time/event tasks, revision and reopening, provenance,
  and proactive context reads through already-authorized channels.
- English by default; conversation can switch to Chinese when the user does.

See [the short demo](docs/DEMO.md) and [data notes](data/finance/README.md).
Replay includes daily observations, not recorded intraday bars: use 1M or longer
for its charts. Live data availability depends on the provider; displayed prices
are observed references, not executable exchange quotes.

All account balances and app effects are local simulations. Runtime permission
and confirmation checks do not establish that the model will always choose the
right action; inspect the exact proposed action before confirming it.
This package ships an environment, not a claim of complete agent reliability.

## Files and persistence

`src/` and `adapters/` contain the runtime. `data/` contains fictional setup data,
public price samples and a licensed local tokenizer vocabulary. Dependencies are
pinned in `environments/are_personal_world/requirements.lock.txt`.

Workspace checkpoints and conversations are created under `data/human_workspaces/`;
session traces go under `outputs/RQ2/human_workspace/`. Both are local by default.
Local source snapshots use `.cache/source_snapshots/`. If retaining a session as
research evidence, retain its complete trace, parent traces and exact referenced
source snapshot too. Ordinary checks and dry runs are not tracked by default.

No personal workspace, key, existing agent trace, research experiment suite or
Git history is included. `SOURCE_MANIFEST.json` records the delivered file hashes,
upstream source hashes and the public-data provenance path relocation. Runtime
Python and browser code is copied without changes.
