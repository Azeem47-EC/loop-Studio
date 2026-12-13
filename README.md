# Loop Studio

**An evidence-first desktop workspace for AI-assisted circuit design.**

Loop Studio lets a language model propose a circuit, then treats that proposal as a *candidate* — not an answer. Real EDA tools run inside an isolated Docker container, and only their evidence can mark a design as **verified**.

![Status](https://img.shields.io/badge/status-alpha-orange)
![Tauri](https://img.shields.io/badge/Tauri-2-24C8DB)
![React](https://img.shields.io/badge/React-19-61DAFB)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![License](https://img.shields.io/badge/license-MIT-green)

---

## Why this exists

LLMs are good at generating plausible RTL, SPICE, and layout scripts. They are not trustworthy judges of whether that hardware is correct. A model saying "this should work" is not evidence.

Loop Studio closes that gap:

- The **model is the design engine**.
- **Docker EDA is the judge**.
- Every failure (DRC, LVS, equivalence, timing, functional vectors, electrical checks) is fed back into a **bounded repair loop**.
- A run can only reach `verified` when the supported deterministic gates produce the required evidence.

The goal is not to replace an engineer or a foundry signoff flow. The goal is to make AI-generated hardware **inspectable, reproducible, and honest about what was actually proven**.

---

## How the loop works

```text
Your prompt / references / sketch
               │
               ▼
       intake + immutable spec
               │
               ▼
   planner → parallel workers → candidate files
               │
               ▼
   isolated Docker EDA gates
   KLayout · Magic · Netgen · ngspice · Yosys · OpenROAD
               │
        ┌──────┴──────┐
        │             │
      pass          fail
        │             │
        ▼             ▼
    verify ──────► repair (bounded)
        │
        ▼
 report.json + evidence/ + bundle.zip
```

The validated specification is immutable during repair. The loop may fix a bad netlist or layout, but it cannot quietly weaken your timing, rail, corner, or physical requirements.

---

## What you can build

| Route | Design target | Required evidence |
|---|---|---|
| **`cell`** | Transistor-level standard cell (`SPICE` + KLayout `layout.py`) | KLayout GDS/OAS, Magic DRC = 0, unique Netgen LVS, extracted ngspice functional + leakage checks, Liberty characterization |
| **`macro`** | Synthesizable RTL macro or block | Yosys synthesis + formal equivalence, OpenROAD floorplan/place/CTS/route, DRC, multi-corner setup/hold STA and power |
| **`exploration`** | Standard-cell library across reviewed track heights | Full `cell` verification per height, then matched OpenROAD P&R PPA comparison |
| **`custom`** | Cell with multi-rail / electrical constraints | All `cell` gates plus supply-envelope, off-domain, substrate/well, and multi-corner electrical checks |

A physical pass means **DRC = 0 and a unique LVS match** for the current GDS. Functional, electrical, and timing acceptance are separate evidence categories. "Verified" is an evidence status for this supported flow — not a fabrication signoff.

---

## Features

- **Desktop app** built with Tauri 2, React 19, TypeScript, Vite 8, and Tailwind CSS v4.
- **Live canvas** showing intake, planning, workers, tool execution, verification, and repair.
- **Structured spec harness** that asks for missing requirements before a live run starts.
- **Editable `needs_information` resume flow** without weakening already-locked constraints.
- **Model roles** for planner, parallel workers, and independent verifier.
- **Provider support** for OpenAI-compatible chat, OpenAI Responses, native Anthropic, Gemini, remote Ollama, OpenRouter, and free OpenCode CLI models.
- **Sandboxed EDA**: containers run with `--network none`, read-only root, dropped capabilities, PID/memory/CPU limits, and a read-only PDK mount.
- **Agent workspace (preview)**: symbolic SKY130 layout helper, sizing sweeps, SQLite failure memory, SVG layout previews, DRC overlays, sketch intake, ECO report attachments, and diagnostic PPA cards.
- **Run history, evidence viewer, artifact browser, ZIP export**, and saved GDS.
- **Fail-closed behavior**: missing PDK, missing tools, unreviewed profiles, and skipped checks never become a fake pass.
- **Browser walkthrough mode**: inspect the UI and animated loop with no Docker, no model calls, and no API key.

---

## Repository layout

```text
loop-studio/
├── src/                  React UI, live canvas, spec harness, PPA cards
├── src-tauri/            Tauri 2 Rust shell and desktop IPC
├── backend/              Main Python harness, schemas, providers, EDA flows
│   ├── profiles/         Reviewed pinned PDK profiles (sky130A)
│   └── silicon_code_agent/   Agent workspace modules
├── backend_v2/           Desktop agent backend used by Agent workspace
├── scripts/              Readiness checks, phase gates, launcher helpers
├── tests/                Focused offline agent tests
├── examples/             Reference Verilog examples
├── validation/           Pre-generated evidence from deterministic fixtures
├── docs at repo root     Deep dives, phase reports, demo guide, user manual
└── opencode.jsonc        Free-model whitelist for the OpenCode CLI path
```

---

## Prerequisites

### To view the UI only (fastest path)

- **Node.js** `^20.19.0` or `>=22.12.0`
- **npm**
- Any modern browser

No Python, Rust, Docker, PDK, or API key is required for the browser walkthrough.

### To run the real desktop app

| Requirement | Notes |
|---|---|
| **Node.js + npm** | See version above |
| **Python 3.10+** | The app prefers `.venv/bin/python`; `LOOP_PYTHON` overrides it |
| **Rust + Cargo** | Stable toolchain, edition 2021 |
| **Tauri Linux libraries** | WebKitGTK 4.1, GTK, appindicator, librsvg, OpenSSL, build tools |
| **Poppler** | `pdftotext` for PDF reference extraction (`poppler-utils`) |
| **Docker Engine** | Daemon usable without `sudo`; supports the sandbox flags used by the gates |
| **EDA image** | `ghcr.io/zesun33/asic:configured` |
| **Reviewed PDK** | `sky130A` snapshot `a519523b0d9bc913a6f87a5eed083597ed9e2e93` |

On Debian/Ubuntu, the Tauri system dependencies are:

```bash
sudo apt update
sudo apt install -y \
  libwebkit2gtk-4.1-dev build-essential curl wget file \
  libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev \
  poppler-utils
```

Install Rust if needed:

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
```

---

## Quick start

### 1. Clone and install

```bash
git clone https://github.com/<your-username>/loop-studio.git
cd loop-studio

npm ci

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r backend/requirements.txt
```

On Windows, activate the environment with `.venv\Scripts\activate`.

### 2. Open the browser walkthrough (no model or EDA needed)

```bash
npm run dev
```

Open <http://127.0.0.1:1430>, try the example prompts, and click **Preview loop**.

> Browser mode is an explicitly labeled walkthrough. It makes **no model calls**, generates **no circuit**, and runs **no EDA tools**. It is only for seeing the product flow.

### 3. Start the real desktop app

```bash
npm run desktop
```

This launches the native Tauri window. The desktop process starts the Python backend automatically and prefers this directory's `.venv/bin/python`. To use a different interpreter:

```bash
LOOP_PYTHON=/absolute/path/to/python npm run desktop
```

> Do not run `npm run dev` and `npm run desktop` at the same time — both use port `1430`.

### 4. Connect a model

#### Free OpenCode models (no API key, no local model)

OpenCode's free Console models are hosted by OpenCode. Loop Studio calls the OpenCode CLI; it does **not** send requests to OpenCode's own HTTP server.

```bash
# Install once if the CLI is missing
npm install -g @opencode/cli

# Sign in once
opencode
# In OpenCode: /connect -> OpenCode -> sign in
# Then: /models -> confirm free models are listed
```

Launch with a free model:

```bash
./scripts/start-opencode.sh opencode/deepseek-v4.1-flash-free
```

Or, inside the app, open **Models & settings**, choose a **Free OpenCode model**, and click **Use this free model for all roles**. Provider becomes **OpenCode free model (no endpoint)**; Base URL and API key stay empty.

The bundled [`opencode.jsonc`](opencode.jsonc) whitelists only free models and defines a text-only `loop-responder` agent that cannot run shell commands, edit files, browse, or spawn subagents.

#### Any other provider

In **Models & settings**, choose the protocol and set the exact model ID:

| Provider | Protocol | Example base URL | Key variable |
|---|---|---|---|
| OpenAI | `responses` or `chat_completions` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| Anthropic | `anthropic` | `https://api.anthropic.com/v1` | `ANTHROPIC_API_KEY` |
| Gemini | `chat_completions` | `https://generativelanguage.googleapis.com/v1beta/openai` | `GEMINI_API_KEY` |
| OpenRouter | `chat_completions` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| Remote Ollama | `chat_completions` | `http://YOUR-HOST:11434/v1` | *(leave empty)* |

Put the secret **value** in your environment (for example in `agentic/.env`, or export it in your shell) and enter only the **variable name** in the UI. Keys are never sent to the webview or written into run configuration.

### 5. Enable real EDA checks (optional but recommended)

```bash
docker pull ghcr.io/zesun33/asic:configured

pipx install volare
volare enable --pdk sky130 a519523b0d9bc913a6f87a5eed083597ed9e2e93
```

In the app, open **Settings → EDA environment** and set:

- **Docker image:** `ghcr.io/zesun33/asic:configured`
- **PDK:** `sky130A`
- **PDK root:** the Volare version directory that contains `sky130A/`, for example
  `~/.volare/sky130/versions/a519523b0d9bc913a6f87a5eed083597ed9e2e93`
- Enable **Run EDA tools**
- Click **Inspect PDK & EDA capabilities**

The app checks pinned file hashes before use. A different PDK snapshot, an empty folder, or a missing tool fails closed with `support_unavailable`; it does not download or invent a substitute.

---

## First live run

1. Open **Models & settings** and configure the planner, worker, and verifier. The same model may fill all roles.
2. Optionally configure the PDK and Docker image, enable **Run EDA tools**, and run the capability inspection.
3. Describe the circuit or choose an example prompt:
   - **4-bit ripple adder** — `macro`, combinational, Yosys equivalence → routed timing
   - **Clocked 4-bit counter** — `macro`, sequential, equivalence → CTS → setup/hold
   - **Fractional-drive NAND2** — `cell`, transistor layout → DRC → LVS → extracted ngspice
4. Click **Refine & run** to answer missing-requirement questions, or **Run raw prompt** to skip the interview.
5. If the run pauses at `needs_information`, edit only the missing fields in the **Specification** tab and choose **Validate & resume**.
6. Inspect the canvas, candidate files, per-gate logs, evidence, and final status.
7. Export the evidence bundle as a ZIP, or save the generated GDS.

Attach up to eight PDF, text, SPICE, or Verilog references (≤ 25 MB each, ≤ 100 PDF pages). In Agent workspace mode, PNG/JPEG sketches and ECO reports are also accepted.

---

## Where results go

Native runs are stored per user by Tauri, typically under:

```text
~/.local/share/com.loopstudio.desktop/runs/<run_id>/
```

Each run contains:

| File / folder | Contents |
|---|---|
| `report.json` | Final verdict and run metadata |
| `spec.json` | Immutable validated specification and canonical `spec_hash` |
| `config.json` | Endpoint and model metadata — **not** API secrets |
| `events.jsonl` | Full streamed event trace |
| `iteration-XX/candidate/` | Model-generated `design.spice`, `layout.py`, `design.v`, GDS/OAS |
| `iteration-XX/evidence/` | Real EDA logs, LEF, extracted netlists, Liberty, DEF, timing, provenance |
| `bundle.zip` | Self-contained export of the run |

Report statuses include `verified`, `verification_failed`, `needs_information`, `physically_infeasible`, and `support_unavailable`.

---

## Command-line use

The same backend can run headlessly:

```bash
source .venv/bin/activate

# Check Docker image / PDK readiness
echo '{"config":{}}' | python backend/main.py capabilities \
  --data ~/.local/share/com.loopstudio.desktop

# Run a design request from JSON on stdin
python backend/main.py run --data ~/.local/share/com.loopstudio.desktop <<'JSON'
{
  "prompt": "Create a synthesized 4-bit ripple-carry adder macro in sky130A. Top module RIPPLE4. Inputs A and B are 4-bit buses; output Y is a 5-bit bus. Reference RTL: module RIPPLE4(input [3:0] A, B, output [4:0] Y); assign Y = A + B; endmodule. Use sky130_fd_sc_hd, core_1v8, VPWR 1.8 V, VGND 0 V. Verify TT at 25 C and 100 C at 1.8 V. Limit A/B-to-Y delay to 5 ns. Use 0.05 ns input slew, 2 fF load, an 80 x 80 um core, and 35% utilization. Run synthesis, equivalence, placement, routing, and corner-aware STA in Docker.",
  "references": [],
  "config": { "run_tools": true, "pdk": "sky130A", "max_iterations": 4, "max_calls": 24 }
}
JSON
```

---

## Verification and tests

```bash
# Frontend typecheck + production build
npm run build
npm run check

# Offline backend-v2 unit tests
python -m unittest discover -s backend_v2 -p 'test_v2.py' -v

# Focused agent tests (run from the backend directory)
cd backend
python -m unittest discover -s ../tests -p 'test_code_agent.py' -v
```

If you prefer `pytest`:

```bash
python -m pip install pytest
python -m pytest -q backend_v2/test_v2.py --tb=short
```

The full Docker/PDK integration gates are optional and require the external image and PDK:

```bash
python scripts/check_phase_a.py
python scripts/check_phase_b.py
python scripts/check_phase_c.py
```

Pre-generated deterministic evidence from these fixtures is included under [`validation/`](validation/). It is useful for inspecting real DRC/LVS/STA outputs without running Docker yourself.

---

## Honest limitations

- **Supported PDK:** only the pinned `sky130A` snapshot above is reviewed. A different snapshot needs a separately reviewed profile.
- **Supported heights:** matched OpenROAD exploration supports 8-track and 16-track HD sites. Other heights fail closed.
- **Input width:** exhaustive `cell` Boolean checks cover up to 12 inputs (4,096 vectors); `custom` electrical contracts cover up to 6 inputs.
- **Live LLM reliability:** deterministic fixtures pass across all four routes, but a model writing a brand-new 15–30+ transistor layout from scratch is **not guaranteed** to reach DRC = 0 and LVS-clean in a bounded number of iterations. RTL `macro` flows are generally more reliable than transistor-level layout generation.
- **Signoff scope:** OpenROAD STA uses estimated parasitics. `custom` electrical checks are conservative steady/off-state envelope checks, not transient internal-node oxide-stress signoff. This is not a foundry tapeout flow.
- **Phase D is pending:** SQLite run indexing, crash reconciliation, inline diff previews, PDF page citations, and a bundled Python runtime are not finished.
- **Browser mode is a walkthrough.** It never calls models or runs EDA tools.

---

## Documentation

| Document | What it covers |
|---|---|
| [`PROJECT_DEEP_DIVE.md`](PROJECT_DEEP_DIVE.md) | End-to-end architecture and exact prerequisites |
| [`USER_MANUAL.md`](USER_MANUAL.md) | Detailed usage, outputs, and deployment notes |
| [`DEMO_GUIDE.md`](DEMO_GUIDE.md) | Judge/demo walkthrough and example prompts |
| [`JUDGE_PROMPTS.md`](JUDGE_PROMPTS.md) | Copy-paste prompts across all four routes |
| [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md) | Architecture, file map, and acceptance criteria |
| [`PHASE_A.md`](PHASE_A.md) / [`PHASE_B.md`](PHASE_B.md) / [`PHASE_C.md`](PHASE_C.md) | Executed phase evidence |
| [`VALIDATION.md`](VALIDATION.md) | Checks actually run on this build |
| [`PROGRESS.md`](PROGRESS.md) | Current status and remaining work |
| [`SILICON_AGENT_PLAN.md`](SILICON_AGENT_PLAN.md) | Agent workspace status and remaining work |
| [`CHIP_SHOWCASE_PLAYBOOK.md`](CHIP_SHOWCASE_PLAYBOOK.md) | Longer showcase script |

---

## Contributing

This is an alpha research prototype. Useful contributions are:

- fixes that make a gate more honest or fail more safely;
- new reviewed PDK profiles with verified provenance;
- EDA parser hardening;
- reproduction bundles for failures;
- UI/UX improvements that make evidence easier to inspect.

Please do not weaken immutable-spec checks, bypass Docker isolation, or report a design as verified without the corresponding evidence.

---

## License

[MIT](LICENSE)
