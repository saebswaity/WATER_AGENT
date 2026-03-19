# Water Container — Self-Healing Webhook MVP

## What This Is

Water Container is a new kind of web primitive — a sandboxed, self-modifying, LLM-powered environment that serves both humans and AI agents. Think of it as a biological cell for the web: it has DNA (config), a nucleus (LLM), a lab (experimentation sandbox), and it can heal itself when things break.

The MVP is a **self-healing webhook** that sits between a vendor's API and an internal system. When the vendor changes their payload format, the cell detects the failure, asks an LLM to write a fix, validates it against golden tests, and promotes the fix to production after human approval.

Full concept spec: `x.md`

## Architecture

```
cellthing/
├── dna/                    # Cell DNA — identity, schemas, transform code
│   ├── cell.yaml           # Core config: identity, capabilities, behavior, healing
│   ├── schema_in.yaml      # Input contract (JSON Schema as YAML)
│   ├── schema_out.yaml     # Output contract (JSON Schema as YAML)
│   └── transforms/
│       └── default.py      # The hardened transform (Mode 2, no LLM needed)
│
├── kernel/                 # Immutable core — never modified by LLM
│   ├── router.py           # Deterministic request router (the core engine)
│   ├── healing.py          # Healing cycle orchestrator (trigger→experiment→validate→approve→commit)
│   ├── lab.py              # Git branch-based experimentation
│   ├── golden.py           # Golden test regression system (hard gate)
│   ├── validator.py        # JSON Schema validation
│   ├── dlq.py              # Dead letter queue (SQLite)
│   ├── anomaly.py          # Statistical anomaly detection (Z-score, Layer A)
│   ├── fingerprint.py      # Payload structure drift detection (Layer C)
│   ├── config.py           # DNA loader
│   └── db.py               # SQLite init and connection management
│
├── api/                    # FastAPI application
│   ├── app.py              # App factory, lifespan, healing background monitor
│   ├── routes_webhook.py   # POST /webhook (the product)
│   ├── routes_admin.py     # Admin: status, DLQ, healing, golden tests, git history
│   └── routes_agent.py     # Agent interface: capability discovery + invoke
│
├── golden/tests/           # Golden test fixtures (JSON, grow with each heal)
├── scripts/
│   ├── init_cell.py        # Initialize cell (DBs, verify DNA, run golden tests)
│   └── simulate_vendor.py  # Send test payloads (good, breaking, anomalous)
│
├── .env                    # API keys (gitignored)
├── .env.example            # Template for .env
├── Dockerfile              # Single container deployment
└── pyproject.toml          # Python deps
```

## Key Concepts

- **DNA** (`dna/cell.yaml`): The cell's identity and behavior config. Read-only by default. Only the Lab→DNA promotion cycle can modify it.
- **Router** (`kernel/router.py`): Deterministic pipeline: authenticate → log → fingerprint → match capability → transform (subprocess) → validate output → anomaly check → forward. No LLM.
- **Lab** (`kernel/lab.py`): Git branch-based sandbox. Experiments happen on `lab/heal-*` branches, get merged to main on approval.
- **Healing Cycle** (`kernel/healing.py`): triggered → experimenting → validating → pending_approval → committed/rejected/failed. Uses LLM (via litellm + OpenRouter) to propose fixes.
- **Golden Tests** (`golden/tests/`): Regression safety net. Any mutation must pass ALL golden tests. Suite grows automatically with each successful heal.
- **DLQ** (`kernel/dlq.py`): Failed payloads are preserved. After healing commits, DLQ is drained automatically.
- **Modes**: Water (LLM-driven, 1%) → Cooling (deterministic router, 99%) → Ice (compiled, future).

## Tech Stack

- Python 3.12, FastAPI, SQLite (WAL mode), GitPython
- LLM: OpenRouter + Google Gemini 3 Flash Preview (via litellm)
- Schemas: JSON Schema stored as YAML
- Transform isolation: subprocess execution

## How to Run

```bash
python scripts/init_cell.py          # Initialize DBs + verify golden tests
uvicorn api.app:app --reload         # Start server (port 8000)
python scripts/simulate_vendor.py    # Send test payloads
```

## API Endpoints

| Endpoint | Method | Purpose |
|---|---|---|
| `/` | GET | Dashboard (HTML) |
| `/webhook` | POST | Receive vendor payloads |
| `/admin/status` | GET | Cell health + stats |
| `/admin/dlq` | GET | Dead letter queue |
| `/admin/dlq/{id}/retry` | POST | Retry a DLQ entry |
| `/admin/healing` | GET | List healing cycles |
| `/admin/healing/{id}/approve` | POST | Approve pending heal |
| `/admin/healing/{id}/reject` | POST | Reject pending heal |
| `/admin/run-golden-tests` | POST | Run regression tests |
| `/admin/history` | GET | Git DNA history |
| `/agent/capabilities` | GET | Agent discovery (MCP-lite) |
| `/agent/invoke/{name}` | POST | Agent invocation |
| `/docs` | GET | OpenAPI docs |

## Environment Variables

- `OPENROUTER_API_KEY` — required for healing (LLM calls)
- `WEBHOOK_API_KEY` — optional, for authenticating incoming webhooks
- `INTERNAL_API_KEY` — optional, for forwarding auth header

## Current Status (March 2026)

- [x] Project scaffolding + DNA schema
- [x] Deterministic router with full pipeline
- [x] Schema validation (in + out)
- [x] Golden test system (2 tests passing)
- [x] Dead letter queue
- [x] Fingerprint drift detection
- [x] Statistical anomaly detection
- [x] Healing cycle orchestrator (LLM-powered via OpenRouter)
- [x] Lab system (git branch experimentation)
- [x] Admin API (status, DLQ, healing, history)
- [x] Agent API (capability discovery + invoke)
- [x] Dashboard UI (HTML at /)
- [x] Vendor simulator script
- [x] .env support for API keys
- [ ] End-to-end healing test with live LLM
- [ ] DLQ auto-drain after successful heal
- [ ] Slack approval integration
- [ ] Terminal UI (Rich dashboard)
- [ ] Docker compose for dev
- [ ] Comprehensive pytest suite
- [ ] Forwarding to real internal system

## Dev Notes

- The cell IS a git repo — `cellthing/` has its own `.git`
- Transform runs as subprocess for isolation (stdin JSON → stdout JSON)
- Healing monitor runs as FastAPI background task, checks for `db/healing_needed` flag every 5s
- Only one lab branch at a time (concurrent heals queue)
- `.env` is loaded via python-dotenv at app startup
