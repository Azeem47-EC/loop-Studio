# Loop Studio (v0.2.0) — Complete Architecture & Minute Prerequisites

## 1. What Loop Studio Is
Loop Studio is a **local-first, desktop hardware design workspace (Tauri + React + Python + isolated Docker EDA)** where LLMs synthesize circuit topologies, RTL, and physical KLayout scripts, while every hardware claim (`verified` vs `verification_failed` / `unverified`) is gated exclusively by deterministic EDA tools inside network-isolated Docker containers against a pinned PDK.

- **Non-negotiable core invariants:**
  - Zero cell-name whitelists and zero silent fallback to pre-made PDK standard cells ([schemas.py](backend/schemas.py), [core.py](backend/core.py)).
  - Zero Python `eval()`/`exec()` on generated expressions or untrusted code ([boolean_logic.py](backend/boolean_logic.py) uses a custom recursive-descent parser).
  - Immutable validated spec (`spec_hash`, `fill_missing`) — the repair loop can fix SPICE/RTL/layout, never weaken user timing, corner, or rail requirements.
  - Candidate code never runs on the host and never sees `/evidence` mounts or API credentials ([eda.py](backend/eda.py)).
  - No fake `verified`: missing tools, missing adapters, skipped vectors, or exceeded budgets fail closed.

---

## 2. System Architecture (End-to-End Flow)

### Layer 1 — Desktop Frontend (`src/` + `src-tauri/`)
- **`src/App.tsx`, `src/bridge.ts`, `src/types.ts`, `src/demoPrompts.ts`, `src/styles.css`:**
  - React 19 + TypeScript + Vite 8 + Tailwind CSS v4 UI.
  - Four main workflows inside the Workbench: **Live canvas** (8-stage pipeline status), **Specification** (JSON viewer + interactive `needs_information` missing-input editor/resume), **Evidence** (live rendered KLayout PNG layout viewer with click-to-zoom, generated `.gds`/`.oas`/`.def`/`.lef`/`.lib` file browser, and per-gate logs), plus **Run history** and **References** (PDF/Verilog/SPICE attachments).
  - Right sidebar actions: **Export evidence bundle** (`.zip`) and **Save GDS layout** (`.gds` when generated).
  - **Models & settings** modal: configures Planner/Worker/Verifier endpoints, `min_call_interval_s` rate-limit pacing + **5 RPM pacing / Revert to fast** presets, `max_tokens` (`256–65536`), and Docker/PDK paths with a live **Inspect PDK & EDA capabilities** check.
- **`src-tauri/src/lib.rs`, `src-tauri/tauri.conf.json`:**
  - Tauri v2 Rust host spawning Python (`LOOP_PYTHON`, falling back to `.venv/bin/python` then `python3`) running `backend/main.py` over JSON-lines stdio (`run`, `resume`, `dashboard`, `read`, `export`, `export_gds`, `capabilities`).
  - Streams `loop:event` and `loop:exit` to the React UI and saves runs under `~/.local/share/com.loopstudio.desktop/runs/<run_id>/`.

### Layer 2 — Orchestrator & Intake Contracts (`backend/`)
- **`backend/main.py`:** JSON-lines bridge CLI + run reader (`collect_artifacts` loads generated files and `layout_preview.png` previews).
- **`backend/core.py`:** `Harness.run()` orchestrates `intake → plan → workers → join → tools (Docker EDA) → verify → repair → finish`:
  - Auto-loads env vars from `../.env` (via `LOOP_ENV_FILE` or workspace parent) without exposing secrets to containers or UI storage.
  - Extracts PDF references via `pdftotext` (`<= 100` pages, `<= 24,000` chars/file, `<= 8` files, `<= 25 MB` each).
  - Writes atomic `report.json`, `spec.json`, `config.json`, `events.jsonl`, `bundle.zip`, and `iteration-XX/`.
- **`backend/providers.py` + `backend/wire_schema.py`:**
  - Multi-process killable HTTP transport (`bounded_http` with redirects disabled, 4 MB cap, hard wall-clock deadline).
  - Native adapters for `chat_completions` (including remote Ollama/Qwen), `responses`, and `anthropic` + `json_object` / `json_schema` / `prompt_json`.
  - `ModelClient` enforces shared `max_calls` across retries/parallel workers, bounded exponential backoff (`429`/`5xx`), and thread-safe `min_call_interval_s` call spacing (`_wait_pacing_slot`).
- **`backend/schemas.py` + `backend/boolean_logic.py`:**
  - Strict Pydantic v2 route contracts (`cell`, `macro`, `exploration`, `custom`).
  - Normalizes matching `OUT = expr` assignments via `_strip_lhs` and corner names (`TT` -> `tt`) while validating Boolean ASTs safely without `eval()`.
  - Computes canonical SHA-256 `spec_hash`, deterministic `missing_inputs()`, exhaustive combinational/state transition expectations (`<= 12` inputs), and immutable constraint checks (`fill_missing`).
- **`backend/pdk_profiles.py` + `backend/profiles/sky130A.json`:**
  - Verifies 328 pinned `sky130A` SHA-256 file hashes (fail-closed if modified or missing).
  - Validates `validate_intake()`: classifies requests into `ready`, `needs_information`, `physically_infeasible` (grid violations like `5.5-track`, negative timing, over-voltage > `core_1v8` `1.95 V`), or `support_unavailable`.

### Layer 3 — Isolated Docker EDA Verification (`backend/eda.py` & helpers)
All containers run with:  
`--network none --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 128 --memory 2g --cpus 2 --user <uid>:<gid> --tmpfs /tmp:rw,nosuid,size=256m` and PDK mounted `:ro` at `/pdk`.

| Route | Required Gates & Flow | Generated Artifacts (`iteration-XX/`) |
|---|---|---|
| **`cell`** | 1. **KLayout (`layout_helper.py`):** `layout.py` → `design.gds` + `design.oas`<br>2. **Magic:** DRC (`=0`), LEF export, `ext2spice lvs` & PEX (`cthresh 0 rthresh 0`), area budget<br>3. **Netgen (`/usr/lib/netgen/bin/netgen`):** unique LVS + pin-match verification<br>4. **ngspice:** exhaustive functional truth-table/state trace + leakage on `extracted_pex.spice`<br>5. **Characterization:** ngspice delay/slew/power/Cin sweep → Liberty `design.lib` → `yosys read_liberty` + SHA-256 `provenance.json` | `candidate/design.gds`, `candidate/design.oas`, `candidate/design.spice`, `candidate/layout.py`, `evidence/design.lef`, `evidence/extracted_lvs.spice`, `evidence/extracted_pex.spice`, `evidence/design.lib`, `evidence/layout_preview.png`, `evidence/provenance.json` |
| **`custom`** | Same 5 gates **plus** `electrical` gate (`backend/electrical.py`: static/off-domain supply envelope stress, unreviewed device model check, nFET substrate tie & twin pFET N-well separation) + full `slew_ns × load_ff × corner` & `off_domains` ngspice matrix | Same as `cell`, plus multi-domain electrical verification logs & multi-corner Liberty views |
| **`macro`** | 1. **Yosys:** synthesis mapped to reviewed PDK library (`sky130_fd_sc_hd`)<br>2. **Yosys:** formal SAT/inductive equivalence (`candidate/design.v` vs `reference.v`)<br>3. **OpenROAD:** floorplan, placement, CTS (if sequential), global/detailed route, 0-DRC check, + KLayout `routed.gds` & `layout_preview.png`<br>4. **OpenROAD STA:** multi-corner (`tt_25_1v80`, `tt_100_1v80`) setup/hold slack & power | `candidate/design.v`, `evidence/mapped.v`, `evidence/routed.def`, `evidence/routed.odb`, `evidence/routed.gds`, `evidence/layout_preview.png`, `evidence/constraints.sdc`, `evidence/provenance.json` |
| **`exploration`** | 1. `library_generation` & `characterization`: runs full `cell` 5-gate verification on every requested cell at each reviewed placement height (`8` and `16` tracks in `sky130_fd_sc_hd`)<br>2. `matched_ppa`: converts verified Magic LEFs via `placement_lef` (`CLASS CORE`, `SITE`), checks benchmark instantiates requested cells, runs matched OpenROAD P&R/STA across `utilization_sweep × corners` + exports `routed.gds` & `layout_preview.png` | `exploration/H<h>/<cell>/...`, `ppa/H<h>_U<u>/evidence/{routed.def, routed.gds, layout_preview.png, timing_*.log}` |

---

## 3. Minute System & Software Prerequisites

Verify every item below before running on this host or deploying to another Linux machine:

### Host OS & System Packages
- **OS:** Linux (`x86_64` Debian/Ubuntu; tested on Linux desktop with X11/Wayland WebKitGTK for Tauri v2).
- **Docker Engine:** Running daemon accessible to current user without `sudo` (`docker run --rm hello-world`), supporting `--network none`, `--read-only`, `--cap-drop ALL`, and `--user uid:gid`.
- **Poppler utilities:** `pdftotext` binary on `PATH` (`sudo apt install poppler-utils`) — required for PDF reference extraction (`references` tab; note also listed in `.deb` `depends`).
- **Tauri Linux build/runtime libs** *(already installed here)*: `libwebkit2gtk-4.1`, `build-essential`, `curl`, `wget`, `file`, `libxdo-dev`, `libssl-dev`, `libayatana-appindicator3-dev`, `librsvg2-dev`.
- **Optional GUI X11 forwarding (only if opening interactive KLayout windows from Docker):** `xhost +local:docker`.

### Toolchains & Dependencies
- **Python (>= 3.10 recommended; workspace uses `.venv/bin/python`):**
  - Dependency in `backend/requirements.txt`: **`pydantic>=2.10,<3`** (only runtime Python requirement; everything else uses Python stdlib!).
  - Test runner *(in parent `.venv`)*: `pytest`.
  - If running `.deb` outside this repo, set `export LOOP_PYTHON=/path/to/venv/bin/python`.
- **Node.js & npm:** Node `>= 18` + `npm` (`npm install` populates `vite ^8.4.1`, `react ^19.3.1`, `@tauri-apps/cli ^2.13.0`, `@tauri-apps/api ^2.13.0`, `tailwindcss ^4.3.5`, `typescript ~5.9.3`).
- **Rust & Cargo:** Rust toolchain (`edition = "2021"`, `tauri = "2"`, `tauri-plugin-dialog = "2"`, `serde_json = "1"`).

### EDA Container & PDK (Exact Pinned Versions)
- **Docker Image:** `ghcr.io/zesun33/asic:configured`  
  Verified image ID: `sha256:ab776c747b3a2f2e37d0a5d41bbdfa0733b1084621d23b0b48b578ad2f06ef6c`  
  Contains: KLayout (`0.28.16`, Python `3.12`, supports `QT_QPA_PLATFORM=offscreen`), Magic (`8.3.486`), Netgen (`1.5.133` at `/usr/lib/netgen/bin/netgen`), ngspice (`42`), Yosys (`0.38+92`), OpenROAD (`2.0`).
- **SkyWater `sky130A` PDK Snapshot:**
  - Volare commit hash: **`a519523b0d9bc913a6f87a5eed083597ed9e2e93`** (`328` SHA-256 pinned files in `backend/profiles/sky130A.json`).
  - Installed path on this machine:  
    `/path/to/pdk/volare/sky130/versions/a519523b0d9bc913a6f87a5eed083597ed9e2e93`
  - **Fail-closed behavior:** If `pdk_root` points to an empty folder (like `~/.volare`) or a different Volare hash (`0fe599b2...`), `validate_intake()` intentionally blocks runs as `support_unavailable`.

### API Key & Provider Prerequisites
- HTTPS endpoint (or `http://localhost` for local Ollama), no redirects allowed, max 4 MB JSON payload per response.
- Set credential **values** in environment variables (e.g., `/path/to/agentic/.env` or `export OPENAI_API_KEY=...`) and enter **only the variable name** (e.g. `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) in UI Settings.
