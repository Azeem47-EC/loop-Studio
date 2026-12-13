# Loop Studio (v0.2.0) — Complete Usage, Output & Deployment Guide

## 1. How to Launch & Run Loop Studio

### Option A — Run the Desktop App (Recommended for Live Demo)
```bash
cd /path/to/loop-studio

# Remote Ollama + Qwen on another PC: start it there with OLLAMA_HOST=0.0.0.0:11434.
# In Settings set every role's Base URL to http://THAT_PC_IP:11434/v1 and leave key_env empty.
# Hosted providers instead read key values from environment variables (never paste keys into the UI).

npm run desktop
```
- **Packaged Linux builds** already compiled in this workspace:
  - Native binary: `src-tauri/target/release/loop-studio`
  - Debian package: `src-tauri/target/release/bundle/deb/Loop Studio_0.2.0_amd64.deb` (on a separate machine, ensure Docker, `ghcr.io/zesun33/asic:configured`, the pinned `sky130A` PDK, `poppler-utils`, and a Python venv with `backend/requirements.txt` are installed and set `LOOP_PYTHON=/path/to/venv/bin/python`).

### Option B — Standalone CLI (Headless / Automation)
```bash
cd /path/to/loop-studio

# 1. Check PDK & Docker EDA readiness
echo '{}' | .venv/bin/python backend/main.py capabilities --data ~/.local/share/com.loopstudio.desktop

# 2. Run any design request from JSON stdin
.venv/bin/python backend/main.py run --data ~/.local/share/com.loopstudio.desktop <<'EOF'
{
  "prompt": "Create a synthesized 4-bit ripple-carry adder macro in sky130A...",
  "references": [],
  "config": { "run_tools": true, "pdk": "sky130A", "max_iterations": 4, "max_calls": 24 }
}
EOF
```

### First-Time Settings Inside the Desktop UI
1. Open **Models & settings** (gear icon):
   - **Models tab:** Choose Provider protocol (`chat_completions`, `responses`, `anthropic`), Output mode (`json_object`, `json_schema`, or `prompt_json`), Model ID, Base URL, and **API key environment variable** name. For remote Ollama, use the **Use remote Ollama + Qwen for all roles** preset.
   - **Loop limits tab:** For live judge demos, set `max_iterations = 5`, `max_calls = 30`, `workers = 2` or `3`, `timeout = 120`, `wall_timeout = 900`.
   - **EDA environment tab:** Enable **Run EDA tools**, confirm image `ghcr.io/zesun33/asic:configured`, PDK `sky130A`, PDK root `/path/to/pdk/volare/sky130/versions/a519523b0d9bc913a6f87a5eed083597ed9e2e93`, then click **Inspect PDK & EDA capabilities** to prove live container + PDK readiness.

---

## 2. Where Outputs & Chip Artifacts Are Saved

Every run (both Desktop UI and CLI `--data`) gets a 16-character hex `<run_id>` folder:

- **Desktop App Data Directory (Linux, `com.loopstudio.desktop`):**  
  `~/.local/share/com.loopstudio.desktop/runs/<run_id>/`
- **Exported Zip:** Clicking **Export evidence bundle** in the UI copies `<run_id>/bundle.zip` (containing all logs, specs, candidates, and tool outputs) to your chosen destination.
- **Pre-generated deterministic Phase B / Phase C reference bundles:**  
  `validation/phase-b/` and `validation/phase-c/` inside the project folder.

### Inside Each `<run_id>/` Directory
| Path | Contents |
|---|---|
| `report.json`, `spec.json`, `config.json` | Final run verdict (`verified`, `verification_failed`, `needs_information`, `physically_infeasible`, `support_unavailable`), immutable validated spec & SHA-256 `spec_hash`. |
| `events.jsonl`, `bundle.zip` | Full streamed event log + self-contained ZIP archive of the run. |
| `worker-reviews.json`, `pdk-profile.json`, `expectations.json` | Multi-worker design reviews, pinned PDK profile snapshot, derived truth-table/state expectations. |
| `iteration-XX/candidate/` | LLM-generated source files (`design.spice` + `layout.py` + `design.gds` + `design.oas` for `cell`/`custom`; `design.v` for `macro`; per-height `H8__*` / `H16__*` files for `exploration`). |
| `iteration-XX/evidence/` | **Real EDA outputs per route:** |
| ↳ `cell` / `custom` | `design.lef`, `extracted_lvs.spice`, `extracted_pex.spice`, `drc.log`, `lvs-result.log`, `functional*.cir/.log`, `char*.cir/.log`, `design.lib` (+ `design_corner_*.lib`), `provenance.json`. |
| ↳ `macro` | `reference.v`, `mapped.v`, `constraints.sdc`, `synthesis.ys/.log`, `equivalence.ys/.log`, `routed.def`, `routed.odb`, `route.guide`, `route_drc.rpt`, `sta_*.tcl` / `timing_*.log`, `provenance.json`. |
| ↳ `exploration` | `exploration/H8/<cell>/...` and `exploration/H16/<cell>/...` full cell artifacts + matched OpenROAD benchmark reports (`ppa-summary` / `route` / `timing`). |

> Note: Clicking **Preview loop** only runs a UI animation with `DEMO_COMPLETE` — no model calls, no Docker checks, and no hardware artifacts are claimed.

---

## 3. How to Use Loop Studio to Fix Existing Chip Designs

You can repair broken RTL, SPICE netlists, or standard-cell layouts in three ways:

1. **Attach Broken Design Context (`References`):**
   - Click **Attach context** (or open the **References** tab) and attach up to **8 files** (≤ 25 MB each: `.v`, `.sv`, `.spice`, `.cir`, `.md`, `.pdf` — PDFs are extracted up to 100 pages / 24k chars).
   - Describe what is failing in the prompt (e.g., *"Fix the negative hold slack / LVS pin swap / DRC `met1.2` violation in the attached design while keeping the pinout, clock period, and corner constraints below..."*).
   - Loop Studio treats attached files strictly as untrusted reference data, runs your design through isolated Docker EDA gates, and feeds exact failure reports (`DRC_BOX`, Netgen `**Mismatch**`, ngspice failed vectors, OpenROAD `WNS_MAX`/`WNS_MIN`, route DRC) back to the planner for bounded repair iterations.
2. **Closed-Loop Autonomous Repair Inside a Run:**
   - Whenever iteration 1 fails DRC, LVS, equivalence, electrical checks, functional verification, or timing budgets, `backend/core.py` extracts compact structured failure JSON + verifier issues and automatically runs iteration 2..N (`max_iterations` up to 8) while keeping your original constraints locked immutable (`spec_hash`).
3. **Resuming Blocked Specs (`needs_information`):**
   - If you forgot mandatory constraints (e.g., slews, loads, clock setup/hold, rails, or `device_family`), the run pauses cleanly at `needs_information`. Switch to the **Specification** tab, edit only the missing JSON fields, and click **Validate & resume** — existing constraints remain locked.

---

## 4. Recommended Paid APIs & Models for Judge Demos

The supported protocols are described below. For a Qwen model hosted by Ollama on another PC, use the OpenAI-compatible row with `http://THAT_PC_IP:11434/v1` and an empty key variable.

| Provider | Protocol (`Settings`) | Endpoint (`Base URL`) | `key_env` | Recommended Models for Judges | JSON Mode |
|---|---|---|---|---|---|
| **OpenAI** | `responses` *(or `chat_completions`)* | `https://api.openai.com/v1` | `OPENAI_API_KEY` | **`gpt-4.1`** (`chat_completions` or `responses`), or **`o3`** (`responses` only) | `json_object` or `json_schema` |
| **Anthropic** | `anthropic` | `https://api.anthropic.com/v1` | `ANTHROPIC_API_KEY` | **`claude-sonnet-4-20250514`** or **`claude-opus-4-20250514`** (strongest geometry/layout repair) | **`prompt_json`** or **`json_schema`** *(never `json_object`)* |
| **Remote Ollama + Qwen** | `chat_completions` | `http://THAT_PC_IP:11434/v1` | *(empty)* | **`qwen2.5-coder:14b`** or your installed Qwen tag | `json_object` or `prompt_json` |
| **OpenRouter** | `chat_completions` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | **`anthropic/claude-sonnet-4`** or **`openai/gpt-4.1`** | `json_object` or `prompt_json` |

- **Same model vs split roles:** For reliability, start with the **same flagship model** across Planner, Workers, and Verifier (e.g. `claude-sonnet-4-20250514` or `gpt-4.1`).
- **Avoid small/mini models** (`*-flash-lite`, small local models) on transistor-level `cell`/`custom` prompts: they frequently misname `device_family` or fail to clear multi-layer DRC/LVS spacing within 3–5 iterations.

---

## 5. Honest Answers: Arbitrary Prompts & Production Deployability

### Q1. Will it run ANY arbitrary prompt?
- **Intake & EDA verification: YES (for `sky130A`) — Zero templates or whitelists.**
  - Any valid circuit name, fractional `drive_strength`, arbitrary recursive-descent Boolean expression, sequential `edge`/`latch`/`async` contract, arbitrary Verilog RTL (`macro`), multi-height sweep (`exploration`), or dual-rail topology (`custom`) is accepted without cell-name switches or PDK library fallbacks.
  - Built-in safety rails reject **unmentioned mandatory constraints** (`needs_information`), **physics/grid/over-voltage violations** (`physically_infeasible`), and **unreviewed PDK/library setups** (`support_unavailable`).
- **Four real technical limits you should tell judges transparently:**
  1. **Supported PDKs & heights:** Only pinned **`sky130A`** (snapshot `a519523b...`) is reviewed today; `macro`/`exploration` map to `sky130_fd_sc_hd` (`25 C` and `100 C` at `1.8 V`, `tt`), and matched OpenROAD exploration supports **8-track and 16-track** placement sites (`24`/`32`-track fail closed as unsupported for OpenROAD P&R).
  2. **Input-width exhaustiveness:** `cell` Boolean functional tests refuse symbolic/sampled shortcuts above **12 inputs** (4,096 exhaustive vectors), and `custom` electrical contracts require **`<= 6` inputs** (64 states).
  3. **Live LLM layout synthesis reliability:** While deterministic verification passes across all 4 routes (`validation/phase-b/`, `validation/phase-c/`), an LLM generating brand-new 15–30+ transistor `layout.py` scripts (`cell`/`custom`/`exploration`) from scratch is **not guaranteed to converge DRC=0 + LVS-clean on every prompt** within 3–5 iterations (unlike `macro` RTL flows, which converge much more reliably).
  4. **Signoff scope:** OpenROAD STA uses estimated global-route parasitics, and `custom` electrical checks validate steady/off-state terminal envelopes + extracted ngspice corners — **not** full foundry DRC/LVS decks (e.g., antenna/density/EM/IR) or transient internal-node oxide stress.

### Q2. Is this a "final deployable" production release?
**Not yet for general multi-user enterprise deployment; YES as an impressive Research / Alpha Desktop Prototype (v0.2.0) for a capstone/judge demo.**
- **What IS finished & deployable locally today:**
  - Complete end-to-end Desktop GUI (`Loop Studio_0.2.0_amd64.deb` + Tauri Rust bridge), isolated Docker EDA execution (`--network none --read-only --cap-drop ALL`), immutable specs, bundle export, and deterministic evidence verified across all 4 domains (`PHASE_A.md`, `PHASE_B.md`, `PHASE_C.md`).
- **What is still open (`Phase D` in `PROGRESS.md`):**
  - SQLite run indexing & automatic crash reconciliation if the app closes mid-run.
  - Inline repair-diff previews, `.lib`/`.lef`/PPA structured tables, PDF page citations in the UI, and orphan Docker container cleanup edge cases.
  - Multi-machine `.deb` portability certification (`LOOP_PYTHON`, host Docker permissions, non-`sky130A` PDKs) and foundry tapeout signoff.
