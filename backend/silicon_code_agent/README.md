# Silicon code agent integration

This folder adapts the six-module backend supplied for Loop Studio. The desktop agent workspace calls `code_agent.run_silicon_agent` from `backend/core.py`. It uses the application's configured model client, run budget, cancellation, JSONL events, saved reports, and isolated Docker tools. The package itself uses standard-library data structures; the rest of Loop Studio still uses its existing Python requirements.

## Modules

- `code_agent.py`: bounded tool loop and live preview events.
- `llm_client.py`: adapter to Loop Studio's configured provider protocols, retries, and call budget.
- `eda_sandbox.py`: adapter to the pinned-PDK Docker workspace.
- `silicon_dsl.py`: SKY130 symbolic layout helper and SVG renderer. The helper generates candidate geometry and requires real DRC/LVS checks.
- `sizing_opt.py`: seven-point ngspice width sweep using a candidate `.cir` testbench. Results are diagnostic.
- `failure_memory.py`: SQLite history of a failed diagnostic tool call followed by a passing rerun. The stored summary is untrusted context, never acceptance evidence.
- `chip_inputs.py`: bounded priority values, attachment-only requests, and ECO report hints.
- `metrics.py`: tool-reported diagnostic area, delay, power, and slack with an explicit not-measured state.

## Run in the desktop app

1. Launch Loop Studio with `npm run desktop` from `loop-studio/`.
2. Configure an exact model and API key environment variable in **Models & settings**. Select **Agent workspace (preview)**.
3. Configure the reviewed SKY130 PDK and installed Docker image. Enable **Run EDA tools** to execute them.
4. Enter a design request or attach a PNG/JPEG sketch, `.rpt`/`.log` ECO report, SPICE deck, or RTL. Adjust the area, speed, and power priority sliders. These values guide the model; they are not electrical limits.
5. Inspect live symbolic layout previews, parsed DRC overlays, diagnostic PPA cards, and saved tool evidence. Export the run bundle when complete.

Terminal entry point from `loop-studio/` (uses the same environment based model settings):

```bash
PYTHONPATH=backend python3 -m silicon_code_agent "Generate a NAND2 cell on sky130A" --tools
```

A fallback model can be set for each role in Settings. It is tried only after retryable HTTP errors exhaust the primary model retries, using the same endpoint, call budget, and deadline.

The agent path always reports `unverified` until independent acceptance gates are implemented. Tool process success, a model-authored testbench, and an SVG drawing do not establish a verified design. The SKY130 helper is a candidate generator, with no claim of DRC-clean output. ECO reports are input hints: the app does not patch a complete chip database or close timing automatically. Numeric cards show only values explicitly reported by successful diagnostic tools; missing values appear as **Not measured**.

Run the focused offline checks from `loop-studio/`:

```bash
PYTHONPATH=backend python3 -m unittest discover -s tests -p 'test_code_agent.py' -v
npm run build
```
