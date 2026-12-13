"""Version 1 route contracts. Names are labels, never capability selectors."""
from __future__ import annotations

from typing import Annotated, Literal
import hashlib
import json
import re
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from boolean_logic import Expression, expectation_table

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", max_length=100)]
Number = Annotated[float, Field(allow_inf_nan=False)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True)


class Rail(StrictModel):
    name: Identifier
    domain: Identifier
    kind: Literal["power", "ground"]
    voltage_v: Number | None = None
    device_family: str | None = None
    ground: Identifier | None = None
    off_voltage_v: Number | None = None


class Timing(StrictModel):
    clock_pin: Identifier | None = None
    clock_period_ns: Number | None = None
    clock_edge: Literal["rising", "falling"] | None = None
    setup_ns: Number | None = None
    hold_ns: Number | None = None
    max_delay_ns: Number | None = None
    max_transition_ns: Number | None = None


class Budgets(StrictModel):
    max_area_um2: Number | None = None
    max_leakage_nw: Number | None = None
    max_dynamic_power_uw: Number | None = None


class Corner(StrictModel):
    process: Identifier
    temperature_c: Number
    rail_voltages: dict[Identifier, Number]

    @model_validator(mode="after")
    def normalize_process(self):
        aliases = {"typical": "tt", "typ": "tt", "nominal": "tt", "nom": "tt", "slow": "ss", "fast": "ff"}
        low = self.process.lower()
        self.process = aliases.get(low, low)
        return self


class SpatialConstraint(StrictModel):
    pin: Identifier
    side: Literal["left", "right", "top", "bottom", "any"] = "any"
    layer: Identifier | None = None
    track: Number | None = None
    offset_um: Number | None = None


class Reset(StrictModel):
    signal: Identifier
    active_level: Literal[0, 1]
    asynchronous: bool
    values: dict[Identifier, Literal[0, 1]]


class StateContract(StrictModel):
    next_state: dict[Identifier, str] = Field(default_factory=dict)
    initial_state: dict[Identifier, Literal[0, 1]] = Field(default_factory=dict)
    resets: list[Reset] = Field(default_factory=list)
    kind: Literal["edge", "latch", "asynchronous"]
    enable: str | None = None


class PNRConfig(StrictModel):
    library_name: str | None = None
    benchmark_rtl: str | None = None
    benchmark_top: Identifier | None = None
    sequential: bool | None = None
    clock_pin: Identifier | None = None
    clock_period_ns: Number | None = None
    max_delay_ns: Number | None = None
    utilization: Number | None = None
    core_width_um: Number | None = None
    core_height_um: Number | None = None
    utilization_sweep: list[Number] = Field(default_factory=list)


class ElectricalContract(StrictModel):
    output: Identifier
    when: str
    domain: Identifier
    minimum_v: Number
    maximum_v: Number
    off_domains: list[Identifier] = Field(default_factory=list)


def _strip_lhs(source: str, expected_lhs: str | None) -> str:
    """Strip 'OUT = rhs' prefix only when LHS matches the declared output/state identifier."""
    if not isinstance(source, str) or not expected_lhs:
        return source
    prefix, sep, rhs = source.partition("=")
    if sep and prefix.strip() == expected_lhs and rhs.strip():
        return rhs.strip()
    return source


class BaseSpec(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    intent: str = Field(min_length=1, max_length=20000)
    pdk: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")] | None = None
    top_cell: Identifier | None = None
    inputs: list[Identifier] = Field(default_factory=list)
    outputs: list[Identifier] = Field(default_factory=list)
    rails: list[Rail] = Field(default_factory=list)
    device_families: list[str] = Field(default_factory=list)
    vdd: Number | None = None
    drive_strength: Number | None = None
    track_height: Number | None = None
    sequential: bool = False
    boolean_function: str | dict[Identifier, str] | None = None
    spice_subckt: str | None = None
    rtl_verilog: str | None = None
    state_contract: StateContract | None = None
    timing: Timing = Field(default_factory=Timing)
    budgets: Budgets = Field(default_factory=Budgets)
    corners: list[Corner] = Field(default_factory=list)
    slew_ns: list[Number] = Field(default_factory=list)
    load_ff: list[Number] = Field(default_factory=list)
    spatial_constraints: list[SpatialConstraint] = Field(default_factory=list)
    pnr_config: PNRConfig = Field(default_factory=PNRConfig)

    @model_validator(mode="before")
    @classmethod
    def normalize_macro_bus_ports(cls, value):
        """The spec lists RTL port names, not individual bus bits or slices."""
        if not isinstance(value, dict) or value.get("route") != "macro":
            return value
        normalized = dict(value)
        for field in ("inputs", "outputs"):
            ports = normalized.get(field)
            if not isinstance(ports, list):
                continue
            names = []
            for port in ports:
                match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\[(?:\d+|\d+:\d+)\]", port) if isinstance(port, str) else None
                name = match.group(1) if match else port
                if name not in names:
                    names.append(name)
            normalized[field] = names
        return normalized

    @model_validator(mode="after")
    def consistency(self):
        names = [*self.inputs, *self.outputs, *(r.name for r in self.rails)]
        if len(names) != len(set(names)):
            raise ValueError("Input, output, and rail names must be unique and disjoint")
        expressions = self.boolean_function
        if isinstance(expressions, str):
            expressions = _strip_lhs(expressions, self.outputs[0] if len(self.outputs) == 1 else None)
            self.boolean_function = expressions
            Expression(expressions)
            if len(self.outputs) > 1:
                raise ValueError("Multiple outputs require an output-to-expression mapping")
        elif expressions:
            normalized = {pin: _strip_lhs(source, pin) for pin, source in expressions.items()}
            self.boolean_function = normalized
            if self.outputs and set(normalized) != set(self.outputs):
                raise ValueError("Boolean function keys must match output pins")
            for source in normalized.values():
                Expression(source)
        if self.state_contract and not self.sequential:
            raise ValueError("State contract requires sequential=true")
        if self.state_contract:
            states = set(self.state_contract.next_state)
            if set(self.state_contract.initial_state) - states or states & set(self.inputs):
                raise ValueError("State names conflict with input or initial-state declarations")
            self.state_contract.next_state = {st: _strip_lhs(source, st) for st, source in self.state_contract.next_state.items()}
            for source in self.state_contract.next_state.values():
                Expression(source)
            if self.state_contract.enable:
                Expression(self.state_contract.enable)
            for reset in self.state_contract.resets:
                if reset.signal not in self.inputs or set(reset.values) != states:
                    raise ValueError("Reset must name a declared input and assign every state bit")
        if self.timing.clock_pin and self.inputs and self.timing.clock_pin not in self.inputs:
            raise ValueError("Clock pin must be a declared input")
        return self


class CellSpec(BaseSpec):
    route: Literal["cell"]


class MacroSpec(BaseSpec):
    route: Literal["macro"]
    reference_rtl: str | None = None


class RequestedCell(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    intent: str
    drive_strength: Number | None = None
    boolean_function: str | dict[Identifier, str] | None = None
    inputs: list[Identifier] = Field(default_factory=list)
    outputs: list[Identifier] = Field(default_factory=list)
    sequential: bool = False
    state_contract: StateContract | None = None
    timing: Timing | None = None

    @model_validator(mode="after")
    def normalize_cell_boolean(self):
        if isinstance(self.boolean_function, str):
            out = self.outputs[0] if len(self.outputs) == 1 else ("Y" if not self.outputs else None)
            self.boolean_function = _strip_lhs(self.boolean_function, out)
        elif isinstance(self.boolean_function, dict):
            self.boolean_function = {k: _strip_lhs(v, k) for k, v in self.boolean_function.items()}
        return self


class ExplorationSpec(BaseSpec):
    route: Literal["exploration"]
    cells: list[RequestedCell] = Field(default_factory=list)
    track_heights: list[Number] = Field(default_factory=list)


class CustomSpec(BaseSpec):
    route: Literal["custom"]
    electrical_contracts: list[ElectricalContract] = Field(default_factory=list)

    @model_validator(mode="after")
    def electrical_consistency(self):
        domains = {r.domain for r in self.rails}
        for contract in self.electrical_contracts:
            expression = Expression(contract.when)
            if expression.variables - set(self.inputs):
                raise ValueError("Electrical condition refers to undeclared inputs")
            if contract.output not in self.outputs or contract.domain not in domains or set(contract.off_domains) - domains:
                raise ValueError("Electrical contract names an undeclared output or domain")
            if contract.minimum_v > contract.maximum_v:
                raise ValueError("Electrical contract minimum exceeds maximum")
        return self


Spec = Annotated[CellSpec | MacroSpec | ExplorationSpec | CustomSpec, Field(discriminator="route")]
SPEC_ADAPTER = TypeAdapter(Spec)


def parse_spec(raw) -> BaseSpec:
    # Old planner hints are discarded: they cannot decide mandatory inputs.
    if isinstance(raw, dict):
        raw = {k: v for k, v in raw.items() if k != "missing_inputs"}
    return SPEC_ADAPTER.validate_python(raw)


def canonical_hash(spec: BaseSpec | dict) -> str:
    model = parse_spec(spec) if isinstance(spec, dict) else spec
    payload = model.model_dump(mode="json")
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def missing_inputs(spec: BaseSpec) -> list[str]:
    missing = []
    for key in ("pdk", "top_cell", "inputs", "outputs", "rails", "device_families", "corners", "slew_ns", "load_ff"):
        if not getattr(spec, key):
            missing.append(key)
    functions = spec.boolean_function
    sources = list(functions.values()) if isinstance(functions, dict) else [functions] if functions else []
    states = set(spec.state_contract.next_state) if spec.state_contract else set()
    if not spec.inputs and sources and all(Expression(source).variables <= states for source in sources):
        missing = [name for name in missing if name != "inputs"]
    if spec.route == "custom" and spec.electrical_contracts and not spec.inputs:
        missing = [name for name in missing if name != "inputs"]
    if spec.rails:
        for kind in ("power", "ground"):
            if not any(r.kind == kind for r in spec.rails):
                missing.append("rails")
        for i, rail in enumerate(spec.rails):
            if rail.voltage_v is None:
                missing.append(f"rails.{i}.voltage_v")
            if rail.kind == "power":
                if not rail.device_family:
                    missing.append(f"rails.{i}.device_family")
                if not rail.ground:
                    missing.append(f"rails.{i}.ground")
    if spec.route in ("cell", "custom"):
        if not spec.boolean_function and not (isinstance(spec, CustomSpec) and spec.electrical_contracts):
            missing.append("boolean_function" if spec.route == "cell" else "electrical_contracts")
    if spec.route == "cell" and spec.drive_strength is None:
        missing.append("drive_strength")
    if spec.sequential:
        if spec.route != "macro":
            if spec.state_contract is None:
                missing.append("state_contract")
            elif not spec.state_contract.initial_state and not spec.state_contract.resets:
                missing.append("state_contract.initial_state")
            if spec.state_contract and not spec.state_contract.next_state:
                missing.append("state_contract.next_state")
        if spec.state_contract is None or spec.state_contract.kind == "edge" or spec.route == "macro":
            for key in ("clock_pin", "clock_period_ns", "clock_edge", "setup_ns", "hold_ns"):
                if getattr(spec.timing, key) is None:
                    missing.append("timing." + key)
        if spec.state_contract and spec.state_contract.kind == "latch" and not spec.state_contract.enable:
            missing.append("state_contract.enable")
    if spec.route == "macro":
        if not spec.boolean_function and not spec.rtl_verilog and not spec.reference_rtl:
            missing.append("reference_rtl")
        if not spec.sequential and spec.timing.max_delay_ns is None:
            missing.append("timing.max_delay_ns")
        if spec.pnr_config.utilization is None:
            missing.append("pnr_config.utilization")
        if not spec.pnr_config.library_name:
            missing.append("pnr_config.library_name")
    if spec.route == "exploration":
        if not spec.pnr_config.library_name:
            missing.append("pnr_config.library_name")
        for key in ("cells",):
            if not getattr(spec, key):
                missing.append(key)
        for i, cell in enumerate(spec.cells):
            if not cell.boolean_function and not cell.state_contract:
                missing.append(f"cells.{i}.boolean_function")
            if cell.drive_strength is None:
                missing.append(f"cells.{i}.drive_strength")
            if cell.sequential:
                if cell.state_contract is None:
                    missing.append(f"cells.{i}.state_contract")
                clock = cell.timing or spec.timing
                for key in ("clock_pin", "clock_period_ns", "clock_edge", "setup_ns", "hold_ns"):
                    if getattr(clock, key) is None:
                        missing.append(f"cells.{i}.timing.{key}")
        for key in ("benchmark_rtl", "benchmark_top", "sequential", "utilization_sweep"):
            value = getattr(spec.pnr_config, key)
            if value is None or value == "" or value == []:
                missing.append("pnr_config." + key)
        for key in (("clock_pin", "clock_period_ns") if spec.pnr_config.sequential else ("max_delay_ns",)):
            if getattr(spec.pnr_config, key) is None:
                missing.append("pnr_config." + key)
    return sorted(set(missing))


def expectations(spec: BaseSpec):
    functions = spec.boolean_function
    if not functions or not spec.outputs:
        return None
    if isinstance(functions, str):
        functions = {spec.outputs[0]: functions}
    state = spec.state_contract
    if spec.sequential and not state:
        return None
    table = expectation_table(spec.inputs, functions, state.next_state if state else {}, [r.model_dump() for r in state.resets] if state else [], state.enable if state else None)
    return {"source": "validated_spec", "spec_hash": canonical_hash(spec), "clock": spec.timing.model_dump(), "state_contract": state.model_dump() if state else None, "mode": "symbolic" if isinstance(table, dict) else "exhaustive", "rows": table if isinstance(table, list) else None, "symbolic": table if isinstance(table, dict) else None}


def fill_missing(original: BaseSpec, edited: dict) -> BaseSpec:
    """Users may fill missing values, never mutate already specified constraints."""
    updated = parse_spec(edited)
    before, after = original.model_dump(), updated.model_dump()
    def check(a, b, path):
        if a is None or a == "" or a == [] or a == {}:
            return
        if isinstance(a, dict):
            for k, v in a.items():
                check(v, b.get(k), path + "." + k)
        elif isinstance(a, list):
            if not isinstance(b, list) or len(b) < len(a):
                raise ValueError(f"Locked constraint changed: {path}")
            for i, v in enumerate(a):
                check(v, b[i], path + f".{i}")
        elif a != b:
            raise ValueError(f"Locked constraint changed: {path}")
    check(before, after, "spec")
    return updated


class PlanOutput(StrictModel):
    spec: Spec
    summary: str
    tasks: list[str] = Field(default_factory=list)


class WorkerOutput(StrictModel):
    summary: str
    recommendations: list[str]
    risks: list[str]


class CandidateFile(StrictModel):
    name: str
    content: str


class DesignOutput(StrictModel):
    summary: str
    files: list[CandidateFile]


class ReviewOutput(StrictModel):
    accepted: bool
    summary: str
    issues: list[str]
