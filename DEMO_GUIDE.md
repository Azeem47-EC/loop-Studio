# Loop Studio judge demo

Run the **Tauri desktop app** from this directory with `npm run desktop`. For the packaged Linux build, use the v0.2 `.deb` under `src-tauri/target/release/bundle/deb/`; it bundles the app and backend source. On another Linux machine, install Python requirements, Docker, the configured ASIC image, and the reviewed sky130A PDK, then set `LOOP_PYTHON` to that Python interpreter. No source in the legacy generator or MasteryOS was replaced.

The UI opens with three one-click example prompts: **4-bit ripple adder**, **Clocked 4-bit counter**, and **Fractional-drive NAND2**. Select one to fill the request editor. Their exact text is maintained in [`src/demoPrompts.ts`](src/demoPrompts.ts). [JUDGE_PROMPTS.md](JUDGE_PROMPTS.md) adds copy-paste track-height and dual-rail examples, giving five prompts across all four routes. For the most predictable live model demo, start with the adder: it supplies a complete RTL reference, rail and PVT settings, library, timing budget, floorplan, slew, and load. The counter demonstrates CTS and both setup and hold. The NAND2 demonstrates the harder transistor-layout repair loop.

Before the presentation:

1. In **Models & settings**, set the provider protocol and exact model ID for planner, worker, and reviewer. The same model can serve all three roles. Put the API key in an environment variable and enter only its **variable name** in the app. Do not put keys in prompts or evidence bundles.
2. In **EDA environment**, enable tool execution, confirm `ghcr.io/zesun33/asic:configured`, and use **Inspect PDK & EDA capabilities**. The app refuses changed or missing PDK snapshots; it does not download a substitute.
3. Run the adder prompt. Point out the six-stage canvas, live activity, specification, each gate's evidence, and the final `verified` badge **only if it is earned**. If the model omits mandatory fields, use the editable **Specification** tab to complete them and resume. A provider may need more than one bounded repair iteration.
4. For a deterministic backup that works without an API call, show [`PHASE_C.md`](PHASE_C.md) and the saved Docker evidence under [`validation/phase-c/`](validation/phase-c/). The fixed-fixture adder and counter passed; the deliberate 10 ps target produced negative slack and `verification_failed`. The 8/16-track comparison reports real area, delay, and power at matched benchmark/utilization/corners.

To demonstrate a failed constraint, load the adder example and change only its `5 ns` A/B-to-Y delay budget to `0.01 ns`. The deterministic fixture returns negative slack; a live model run still depends on its generated candidate and should never be announced as verified until the gates finish.

**Presentation language:** “Loop Studio treats the model as the design engine and Docker EDA as the judge. Failed DRC/LVS/function/timing results feed the next bounded repair. Verified is an evidence status for this supported PDK flow, not a fabrication signoff.” The **Preview loop** button is a UI walkthrough and makes no model or EDA calls; say so if you use it.
