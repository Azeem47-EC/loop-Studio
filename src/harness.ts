export type HarnessRoute = 'cell' | 'macro' | 'exploration' | 'custom';
export type HarnessField = { id: string; label: string; hint?: string; kind: 'text' | 'textarea' | 'select'; options?: string[]; placeholder?: string };
export type HarnessStep = { id: string; title: string; blurb: string; fields: HarnessField[] };
export type HarnessAnswers = Record<string, string>;

export const routeMeta: Record<HarnessRoute, { label: string; short: string; blurb: string }> = {
  cell: { label: 'Standard cell', short: 'CELL', blurb: 'Transistor-level cell: layout, DRC, LVS, extracted simulation.' },
  macro: { label: 'Synthesized macro', short: 'MACRO', blurb: 'RTL macro: synthesis, equivalence, place & route, STA.' },
  exploration: { label: 'Track-height exploration', short: 'EXPLORE', blurb: 'Compare legal cell heights against one matched benchmark.' },
  custom: { label: 'Custom / dual-rail', short: 'CUSTOM', blurb: 'Multi-domain transistor circuit with explicit voltage contracts.' },
};

export function detectRoute(prompt: string): HarnessRoute {
  const text = prompt.toLowerCase();
  if (/level.?shift|dual.?rail|voltage.?domain|L2H|l2h|custom transistor/.test(text)) return 'custom';
  if (/explor|compare|track.?height|8.?track|16.?track|sweep/.test(text)) return 'exploration';
  if (/adder|counter|macro|synthes|rtl|module|register|alu|multiplier|sequential|clock/.test(text)) return 'macro';
  return 'cell';
}

function targetGuess(prompt: string, route: HarnessRoute): string {
  const text = prompt.toUpperCase();
  if (/RIPPLE|ADDER/.test(text)) return 'RIPPLE4';
  if (/COUNTER|COUNT4/.test(text)) return 'COUNT4';
  if (/LVL|SHIFT/.test(text)) return 'LVLSHIFT_L2H';
  if (/INV/.test(text)) return 'INV_X2';
  if (/NAND/.test(text)) return 'NAND2_X3_2';
  if (/NOR/.test(text)) return 'NOR2_X2';
  return route === 'macro' ? 'TOP' : route === 'custom' ? 'CUSTOM_TOP' : 'CELL_TOP';
}

export function defaults(route: HarnessRoute, prompt: string): HarnessAnswers {
  const target = targetGuess(prompt, route);
  const base: HarnessAnswers = {
    target,
    intent: prompt,
    pdk: 'sky130A',
    device: 'core_1v8',
    corners: 'TT at 25 C and TT at 100 C, both at nominal supply',
    slews: '0.05 and 0.10 ns',
    loads: '2 and 10 fF',
    gates: route === 'macro'
      ? 'Yosys synthesis and equivalence, OpenROAD placement, routing, and per-corner setup/hold STA'
      : 'KLayout, Magic DRC and extraction, unique Netgen LVS, extracted-netlist ngspice, and Liberty characterization',
    notes: '',
  };
  if (route === 'cell') return {
    ...base,
    top_behavior: 'Y = !(A & B)',
    pins: 'inputs A, B; output Y',
    rails: 'VPWR = 1.8 V core supply; VGND = 0 V ground',
    track: '8-track HD site height',
    drive: '3.2x drive strength',
    delay: 'worst extracted delay <= 1 ns',
    transition: 'worst transition <= 1 ns',
  };
  if (route === 'macro') return {
    ...base,
    top_behavior: `module ${target} ... endmodule`,
    rtl: target === 'COUNT4'
      ? "module COUNT4(input CLK, RESET, output reg [3:0] Q); always @(posedge CLK) if (RESET) Q <= 4'b0000; else Q <= Q + 4'd1; endmodule"
      : "module RIPPLE4(input [3:0] A, B, output [4:0] Y); assign Y = A + B; endmodule",
    rails: 'VPWR = 1.8 V core supply; VGND = 0 V ground',
    timing: target === 'COUNT4'
      ? 'clock period 10 ns on the rising edge; setup 0.1 ns; hold 0.1 ns'
      : 'maximum A/B-to-Y delay 5 ns',
    floorplan: '80 x 80 um core; 35% placement utilization',
    library: 'sky130_fd_sc_hd',
    gates: 'Yosys synthesis and equivalence, OpenROAD CTS, routing, and per-corner setup/hold STA',
  };
  if (route === 'exploration') return {
    ...base,
    top_behavior: 'Y = !(A & B)',
    pins: 'inputs A, B; output Y',
    heights: '8 tracks and 16 tracks',
    drive: '3.2x drive strength',
    rails: 'VPWR = 1.8 V core supply; VGND = 0 V ground',
    delay: 'cell maximum delay and transition <= 5 ns',
    benchmark: 'one identical BENCH module instantiated in both runs',
    floorplan: '80 x 80 um core; matched utilization sweep of 25% and 45%',
    library: 'sky130_fd_sc_hd',
    gates: 'DRC, unique LVS, extracted function, valid Liberty/LEF, matched placement/routing PPA',
  };
  return {
    ...base,
    top_behavior: 'A=1 requires Y between 1.65 and 1.85 V; A=0 requires Y between -0.05 and 0.15 V',
    rails: 'VDDL = 1.2 V low domain; VDDH = 1.8 V high domain; VGND = 0 V common ground',
    isolation: 'rails, wells, and domain boundaries must stay explicit; no implicit level shifting',
    track: '8-track HD site height',
    delay: 'worst extracted delay and transition <= 1 ns',
    gates: 'KLayout, Magic DRC/extraction, unique Netgen LVS, extracted ngspice, conservative device/rail/well checks, Liberty',
  };
}

export function buildSteps(route: HarnessRoute): HarnessStep[] {
  const commonIntent: HarnessStep = {
    id: 'intent', title: 'Intent', blurb: 'A short request is fine. Name the target and what it must do; the harness turns the rest into a contract.',
    fields: [
      { id: 'target', label: 'Target name', kind: 'text', placeholder: 'NAND2_X3_2' },
      { id: 'intent', label: 'What should it do?', kind: 'textarea', placeholder: 'make a nand2 cell' },
    ],
  };
  const behavior: HarnessStep = route === 'cell' ? {
    id: 'behavior', title: 'Behavior', blurb: 'Exact function and pin direction. Boolean expressions use &, |, ^, ! and ~.',
    fields: [
      { id: 'top_behavior', label: 'Boolean function', kind: 'text', placeholder: 'Y = !(A & B)' },
      { id: 'pins', label: 'Pins', kind: 'text', placeholder: 'inputs A, B; output Y' },
    ],
  } : route === 'macro' ? {
    id: 'behavior', title: 'Reference RTL', blurb: 'The reference RTL is immutable. The candidate must be equivalent, not merely similar.',
    fields: [
      { id: 'top_behavior', label: 'Top module signature', kind: 'text', placeholder: 'module RIPPLE4(input [3:0] A, B, output [4:0] Y)' },
      { id: 'rtl', label: 'Reference RTL', kind: 'textarea', placeholder: 'module ... endmodule' },
    ],
  } : route === 'exploration' ? {
    id: 'behavior', title: 'Cells to compare', blurb: 'One function, one benchmark, multiple legal heights. The comparison is only valid if the benchmark is identical.',
    fields: [
      { id: 'top_behavior', label: 'Boolean function', kind: 'text', placeholder: 'Y = !(A & B)' },
      { id: 'pins', label: 'Pins', kind: 'text', placeholder: 'inputs A, B; output Y' },
      { id: 'heights', label: 'Heights to compare', kind: 'text', placeholder: '8 tracks and 16 tracks' },
    ],
  } : {
    id: 'behavior', title: 'Electrical behavior', blurb: 'Custom circuits need explicit voltage-level contracts, not just a Boolean function.',
    fields: [
      { id: 'top_behavior', label: 'Output contract', kind: 'textarea', placeholder: 'A=1 -> Y in [1.65, 1.85] V; A=0 -> Y in [-0.05, 0.15] V' },
      { id: 'isolation', label: 'Domain isolation rule', kind: 'textarea', placeholder: 'rails, wells, and boundaries explicit' },
    ],
  };
  return [
    commonIntent,
    behavior,
    {
      id: 'process', title: 'Process & rails', blurb: 'Use the reviewed PDK. Names never select capability: the installed profile and library must support the request.',
      fields: [
        { id: 'pdk', label: 'PDK', kind: 'text', placeholder: 'sky130A' },
        { id: 'rails', label: 'Rails and voltage domains', kind: 'textarea', placeholder: 'VPWR = 1.8 V; VGND = 0 V' },
        { id: 'device', label: 'Device family', kind: 'text', placeholder: 'core_1v8' },
        ...(route === 'cell' || route === 'custom'
          ? [{ id: 'track', label: 'Cell height', kind: 'text' as const, placeholder: '8-track HD site height' }]
          : [{ id: 'library', label: 'Standard-cell library', kind: 'text' as const, placeholder: 'sky130_fd_sc_hd' }]),
      ],
    },
    route === 'cell' ? {
      id: 'constraints', title: 'Physical targets', blurb: 'Give a drive strength and objective limits. These are measured, not assumed.',
      fields: [
        { id: 'drive', label: 'Drive strength', kind: 'text', placeholder: '3.2x' },
        { id: 'delay', label: 'Delay target', kind: 'text', placeholder: 'worst extracted delay <= 1 ns' },
        { id: 'transition', label: 'Transition target', kind: 'text', placeholder: 'worst transition <= 1 ns' },
      ],
    } : route === 'macro' ? {
      id: 'constraints', title: 'Timing & floorplan', blurb: 'A macro needs a clock or delay budget, a core size, and a utilization target.',
      fields: [
        { id: 'timing', label: 'Timing budget', kind: 'textarea', placeholder: 'max delay 5 ns, or clock + setup/hold' },
        { id: 'floorplan', label: 'Floorplan', kind: 'text', placeholder: '80 x 80 um core; 35% utilization' },
      ],
    } : route === 'exploration' ? {
      id: 'constraints', title: 'Matched comparison', blurb: 'The benchmark and utilization must match exactly or the comparison is meaningless.',
      fields: [
        { id: 'drive', label: 'Drive strength', kind: 'text', placeholder: '3.2x' },
        { id: 'delay', label: 'Cell targets', kind: 'text', placeholder: 'delay and transition <= 5 ns' },
        { id: 'benchmark', label: 'Shared benchmark', kind: 'text', placeholder: 'one identical BENCH module' },
        { id: 'floorplan', label: 'Utilization sweep', kind: 'text', placeholder: '25% and 45%' },
      ],
    } : {
      id: 'constraints', title: 'Stress targets', blurb: 'State the supply envelope and extracted limits. Keep internal-node stress claims conservative.',
      fields: [
        { id: 'track', label: 'Cell height', kind: 'text', placeholder: '8-track HD site height' },
        { id: 'delay', label: 'Delay target', kind: 'text', placeholder: 'worst extracted delay <= 1 ns' },
      ],
    },
    {
      id: 'verification', title: 'Verification', blurb: 'Freeze the evidence. Each gate is tracked separately; a missing check is never a pass.',
      fields: [
        { id: 'corners', label: 'Corners', kind: 'text', placeholder: 'TT 25 C, TT 100 C at nominal supply' },
        { id: 'slews', label: 'Input slews', kind: 'text', placeholder: '0.05, 0.10 ns' },
        { id: 'loads', label: 'Output loads', kind: 'text', placeholder: '2, 10 fF' },
        { id: 'gates', label: 'Required gates', kind: 'textarea', placeholder: 'DRC, LVS, extracted simulation, Liberty' },
        { id: 'notes', label: 'Anything else? (optional)', kind: 'textarea', placeholder: 'pin placement, ECO hints, measurements you care about' },
      ],
    },
    {
      id: 'review', title: 'Review & launch', blurb: 'Read the compiled brief. Fix anything missing, then launch the design loop with a complete contract.',
      fields: [],
    },
  ];
}

export function missingFields(route: HarnessRoute, answers: HarnessAnswers): { id: string; label: string; step: number }[] {
  const steps = buildSteps(route);
  const missing: { id: string; label: string; step: number }[] = [];
  steps.forEach((step, index) => {
    if (step.id === 'review') return;
    for (const field of step.fields) {
      if (field.id === 'notes') continue;
      if (!answers[field.id]?.trim()) missing.push({ id: field.id, label: field.label, step: index });
    }
  });
  return missing;
}

export function buildBrief(route: HarnessRoute, answers: HarnessAnswers): string {
  const value = (key: string) => answers[key]?.trim() || '(unspecified)';
  const routeLine: Record<HarnessRoute, string> = {
    cell: 'Route: transistor-level standard cell.',
    macro: 'Route: synthesized RTL macro.',
    exploration: 'Route: legal track-height exploration with a matched benchmark.',
    custom: 'Route: custom multi-domain transistor circuit.',
  };
  const lines: string[] = [
    'Work efficiently within the available context. Do not restate this brief in later messages. Keep replies short: plan, one focused edit, tool call, one-line result. Summarize long EDA logs to only the failing rule and the next fix.',
    '',
    `Design brief — ${value('target')}`,
    `Intent: ${value('intent')}`,
    routeLine[route],
    '',
    `Process: ${value('pdk')}; device family ${value('device')}.`,
    `Rails: ${value('rails')}.`,
  ];
  if (route === 'cell') {
    lines.push(`Behavior: ${value('top_behavior')}. Pins: ${value('pins')}.`, `Cell height: ${value('track')}. Drive strength: ${value('drive')}.`, `Targets: ${value('delay')}; ${value('transition')}.`);
  } else if (route === 'macro') {
    lines.push(`Top module: ${value('top_behavior')}. Library: ${value('library')}.`, 'Treat this RTL as the independent, immutable reference:', value('rtl'), `Timing: ${value('timing')}. Floorplan: ${value('floorplan')}.`);
  } else if (route === 'exploration') {
    lines.push(`Behavior: ${value('top_behavior')}. Pins: ${value('pins')}.`, `Heights: ${value('heights')}. Drive strength: ${value('drive')}.`, `Targets: ${value('delay')}.`, `Shared benchmark: ${value('benchmark')}.`, `Floorplan: ${value('floorplan')}. If a height cannot be placed legally, fail closed instead of substituting a different site.`);
  } else {
    lines.push(`Output contract: ${value('top_behavior')}.`, `Isolation: ${value('isolation')}.`, `Cell height: ${value('track')}. Targets: ${value('delay')}.`, 'Never claim transient internal-node oxide-stress signoff from extracted DC or static checks.');
  }
  lines.push('', `Verification corners: ${value('corners')}.`, `Input slews: ${value('slews')}. Output loads: ${value('loads')}.`, `Required gates: ${value('gates')}.`);
  if (value('notes') !== '(unspecified)') lines.push(`Additional notes: ${value('notes')}.`);
  lines.push('', 'Generate the candidate files, run the required gates in Docker, and repair from each structured failure without weakening any requirement. Export the artifacts and measured PPA. Report verified only when every required gate passes.');
  return lines.join('\n');
}
