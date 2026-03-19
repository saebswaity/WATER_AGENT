# Water Container MVP — Build Review

## What Was Built

A working self-healing webhook system with a chat interface. The cell receives vendor payloads, transforms them, detects failures, and can ask an LLM to fix its own code.

---

## Files Created (26 files)

### DNA Layer (the cell's identity)
| File | What it does |
|---|---|
| `dna/cell.yaml` | Core config — name, version, purpose, capabilities, healing settings, behavior rules |
| `dna/schema_in.yaml` | JSON Schema defining what the vendor payload should look like |
| `dna/schema_out.yaml` | JSON Schema defining what the internal system expects |
| `dna/transforms/default.py` | The actual transform code — converts VendorX invoices to internal format. Runs as subprocess for isolation |

### Kernel Layer (immutable core — the cell cannot modify these)
| File | What it does |
|---|---|
| `kernel/router.py` | The main engine. Pipeline: authenticate → log → fingerprint → match capability → run transform (subprocess) → validate output → check anomalies → forward. Pure deterministic, no LLM |
| `kernel/healing.py` | Healing cycle orchestrator. State machine: triggered → experimenting → validating → pending_approval → committed/rejected. Calls LLM to write fix code, validates against golden tests |
| `kernel/lab.py` | Git branch manager. Creates `lab/heal-*` branches for experiments. Merges to main on approval. Discards on rejection |
| `kernel/golden.py` | Golden test runner. Loads test fixtures, runs transform against them, compares output. Hard gate — any failure blocks the heal |
| `kernel/validator.py` | JSON Schema validation for input and output payloads |
| `kernel/dlq.py` | Dead letter queue. SQLite-backed. Stores failed payloads for retry after healing |
| `kernel/anomaly.py` | Statistical anomaly detection (Welford's algorithm). Tracks numeric fields, flags Z-score > 3.0 |
| `kernel/fingerprint.py` | Payload structure fingerprinting. Records JSON key shapes. Detects when vendor changes field names |
| `kernel/config.py` | Loads DNA (cell.yaml) and schemas from disk |
| `kernel/db.py` | SQLite initialization. Two databases: state.db (request log, healing cycles, stats) and dlq.db (dead letters) |

### API Layer (FastAPI)
| File | What it does |
|---|---|
| `api/app.py` | App factory. Starts healing background monitor. Serves the terminal UI at `/`. Loads .env |
| `api/routes_webhook.py` | `POST /webhook` — the product. Receives vendor payloads, routes through pipeline |
| `api/routes_admin.py` | Admin endpoints: status, DLQ list/retry, healing cycles approve/reject, golden tests, git history |
| `api/routes_agent.py` | Agent interface: capability discovery (`GET /agent/capabilities`), structured invoke |
| `api/routes_chat.py` | `POST /chat` — talk to the cell. Builds a system prompt with full cell awareness (DNA, stats, DLQ, code), sends to LLM |

### Golden Tests
| File | What it does |
|---|---|
| `golden/tests/001_basic_invoice.json` | 3 line items, all fields present |
| `golden/tests/002_minimal_invoice.json` | 1 line item, no optional fields, tests null handling |

### Scripts & Config
| File | What it does |
|---|---|
| `scripts/init_cell.py` | Initializes DBs, verifies DNA, runs golden tests |
| `scripts/simulate_vendor.py` | Sends test payloads: good, breaking (renamed fields), anomalous (huge amounts) |
| `pyproject.toml` | Dependencies: fastapi, uvicorn, pyyaml, gitpython, litellm, jsonschema, httpx, rich, python-dotenv |
| `.env` | OpenRouter API key (gitignored) |
| `.env.example` | Template for .env |
| `.gitignore` | Ignores db/, lab/, .env, __pycache__ |
| `Dockerfile` | Single container deployment |
| `CLAUDE.md` | Project context file for future Claude Code sessions |

---

## How the Pieces Connect

```
Human/Agent → POST /webhook → Router Pipeline → Transform (subprocess) → Validate → Forward
                                    ↓ (on failure)
                               Dead Letter Queue
                                    ↓ (3+ failures in 10 min)
                               Healing Signal (flag file)
                                    ↓
                               Healing Monitor (background task)
                                    ↓
                               Create git lab branch
                                    ↓
                               Ask LLM to write fix
                                    ↓
                               Run golden tests (hard gate)
                                    ↓
                               LLM self-evaluation (confidence score)
                                    ↓
                               Wait for human approval
                                    ↓ (POST /admin/healing/{id}/approve)
                               Git merge to main → bump version → new golden test
                                    ↓
                               Drain DLQ (retry pending entries)
```

```
Human → Browser → GET / → Terminal UI → type message → POST /chat → LLM (with full cell context) → response
```

---

## What Works Right Now (Tested)

- **Webhook processing**: Send a valid invoice JSON → transformed → returned ✓
- **Failure detection**: Send a breaking payload (renamed fields) → transform error → DLQ ✓
- **Fingerprint drift**: New payload structure detected and flagged ✓
- **Golden tests**: 2/2 passing, validated on init ✓
- **Admin API**: Status, DLQ listing, healing history, git log ✓
- **Agent API**: Capability discovery ✓
- **Chat interface**: Talk to cell via terminal UI, cell responds with awareness of its own state ✓
- **LLM integration**: OpenRouter + Gemini 3 Flash Preview via litellm ✓
- **.env loading**: API key loaded from .env file automatically ✓

---

## What Was NOT Built / Not Tested

- **End-to-end healing cycle with live LLM**: The healing code is written but we never triggered a full cycle where Gemini actually writes a fix, golden tests run against it, and it gets approved. This is the most important untested path.
- **DLQ auto-drain after heal**: Code exists in healing.py approve(), but never ran end-to-end.
- **Forwarding to real target**: `target_url` is null in DNA. The cell transforms but doesn't forward anywhere.
- **Slack approval**: Config exists but no Slack integration code.
- **Terminal UI (Rich)**: The spec mentions a Rich-based terminal dashboard. Only the browser terminal was built.
- **pytest suite**: No automated tests. Only golden tests and manual curl testing.
- **Docker compose**: Only a Dockerfile, no compose for dev setup.
- **Multi-capability routing**: Router always picks the first capability. No real matching logic.
- **General-purpose cell**: The cell is hardcoded to invoice transformation. It refuses other tasks. The spec vision is a blank cell that becomes whatever you need.

---

## Architecture Decisions Made

| Decision | Why |
|---|---|
| **Transform runs as subprocess** | Process isolation. Bad transform can't crash the router. ~50ms overhead, acceptable for webhooks |
| **SQLite with WAL mode** | Simple, no external deps. Two separate DBs (state + DLQ) to avoid write contention |
| **litellm for LLM abstraction** | Supports OpenRouter/OpenAI/Anthropic/Google through one interface. One dep instead of custom code |
| **Git branch for Lab experiments** | Every mutation is a diff. Full history. Easy rollback. Merge = approve |
| **Healing as background task** | Doesn't block webhook processing. Router keeps working in hardened mode while healing runs |
| **Flag file for healing signal** | Simple IPC between router and healing monitor. No message queue needed for MVP |
| **Golden tests as JSON fixtures** | Human-readable, versionable, grow automatically with each heal |
| **Chat builds system prompt per-request** | Cell always has fresh awareness of its own state. No stale context |

---

## Key Design Tensions / Open Questions

1. **Specific vs General**: The cell is locked to invoices. The spec says it should be shapeless water. Which direction?

2. **Chat vs Webhook**: Are these the same cell or different modes? Right now chat is bolted on — should the chat BE the primary interface and webhook be a capability the cell creates for itself?

3. **Lab safety**: The LLM-generated transform runs as subprocess but has no sandbox (no seccomp, no namespace isolation). A malicious or buggy transform could read files, make network calls, etc.

4. **Single-turn chat**: No conversation memory. Each message gets full cell context but no history of what was said before. Should the cell remember conversations?

5. **Who controls DNA?**: Right now DNA is hand-written YAML. Should the cell be able to rewrite its own cell.yaml through the Lab cycle? The spec says yes, but that means the cell could change its own purpose.

6. **Healing trigger scope**: Only transform failures trigger healing. What about validation failures, forwarding failures, or schema changes?

---

## Tech Stack

- Python 3.12
- FastAPI + Uvicorn
- SQLite (WAL mode)
- GitPython
- litellm → OpenRouter → Google Gemini 3 Flash Preview
- jsonschema for validation
- httpx for forwarding
- python-dotenv for .env loading

---

## How to Run

```bash
# Initialize
python scripts/init_cell.py

# Start
uvicorn api.app:app --reload

# Test
python scripts/simulate_vendor.py --mode good
python scripts/simulate_vendor.py --mode break --count 3

# Talk to it
# Open http://localhost:8000 in browser
```
