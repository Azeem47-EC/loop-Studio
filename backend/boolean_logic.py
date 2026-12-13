"""Bounded Boolean grammar and exhaustive combinational/state expectations.

Precedence: postfix ', !/~ /not, &/and, ^/xor, |/or. No Python evaluation,
attribute access, indexing, calls, arithmetic, or implicit multiplication.
"""
from itertools import product
import re


class BooleanSyntaxError(ValueError):
    pass


class Expression:
    def __init__(self, source: str):
        if not isinstance(source, str) or not source.strip() or len(source) > 4096:
            raise BooleanSyntaxError("Boolean expression must contain 1–4096 characters")
        self.tokens = []
        cursor = 0
        pattern = re.compile(r"\s*(?:(?P<id>[A-Za-z_][A-Za-z0-9_]*)|(?P<op>\&\&|\|\||[01!~&^|()']))")
        while cursor < len(source.rstrip()):
            match = pattern.match(source, cursor)
            if not match:
                raise BooleanSyntaxError(f"Invalid Boolean token at character {cursor}")
            token = match.group("id") or match.group("op")
            self.tokens.append({"and": "&", "or": "|", "not": "!", "xor": "^", "&&": "&", "||": "|", "~": "!"}.get(token, token))
            cursor = match.end()
        if len(self.tokens) > 256:
            raise BooleanSyntaxError("Boolean expression exceeds 256 tokens")
        self.index = 0
        self.variables = set()
        self.tree = self._binary(0, 0)
        if self.index != len(self.tokens):
            raise BooleanSyntaxError("Unexpected token after Boolean expression")

    def _peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def _binary(self, minimum, depth):
        if depth > 32:
            raise BooleanSyntaxError("Boolean expression exceeds nesting limit")
        token = self._peek()
        self.index += 1
        if token == "!":
            left = ("not", self._binary(4, depth + 1))
        elif token == "(":
            left = self._binary(0, depth + 1)
            if self._peek() != ")":
                raise BooleanSyntaxError("Missing closing parenthesis")
            self.index += 1
        elif token in ("0", "1"):
            left = ("literal", int(token))
        elif token and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token):
            self.variables.add(token)
            left = ("variable", token)
        else:
            raise BooleanSyntaxError("Expected a signal, constant, negation, or parenthesis")
        while self._peek() == "'":
            self.index += 1
            left = ("not", left)
        precedence = {"|": 1, "^": 2, "&": 3}
        while self._peek() in precedence and precedence[self._peek()] >= minimum:
            operator = self._peek()
            self.index += 1
            left = (operator, left, self._binary(precedence[operator] + 1, depth + 1))
        return left

    def resolve(self, values):
        def visit(node):
            op = node[0]
            if op == "literal":
                return bool(node[1])
            if op == "variable":
                if node[1] not in values or values[node[1]] not in (0, 1, False, True):
                    raise BooleanSyntaxError(f"Missing binary value for {node[1]}")
                return bool(values[node[1]])
            if op == "not":
                return not visit(node[1])
            a, b = visit(node[1]), visit(node[2])
            return (a and b) if op == "&" else (a or b) if op == "|" else (a != b)
        return int(visit(self.tree))


def expectation_table(inputs, outputs, next_state=None, resets=None, enable=None):
    next_state = next_state or {}
    signals = [*inputs, *sorted(next_state)]
    if len(signals) != len(set(signals)):
        raise BooleanSyntaxError("State and input signals must be distinct")
    formulas = {k: Expression(v) for k, v in outputs.items()}
    transitions = {k: Expression(v) for k, v in next_state.items()}
    enabled = Expression(enable) if enable else None
    for expr in [*formulas.values(), *transitions.values(), *([enabled] if enabled else [])]:
        undeclared = expr.variables - set(signals)
        if undeclared:
            raise BooleanSyntaxError("Undeclared Boolean signals: " + ", ".join(sorted(undeclared)))
    if len(signals) > 12:
        # Preserve arbitrary widths without allocating an exponential host-side table.
        # A future functional/formal adapter must consume this contract; it is never a pass.
        return {"mode": "symbolic", "signals": signals,
                "outputs": {k: expr.tree for k, expr in formulas.items()},
                "next_state": {k: expr.tree for k, expr in transitions.items()},
                "enable": enabled.tree if enabled else None, "resets": resets or [],
                "coverage_required": "all input/state assignments"}
    rows = []
    for bits in product((0, 1), repeat=len(signals)):
        values = dict(zip(signals, bits))
        updated = {k: expr.resolve(values) if not enabled or enabled.resolve(values) else values[k] for k, expr in transitions.items()}
        output_values = dict(values)
        for reset in resets or []:  # Explicit list order is priority.
            if values[reset["signal"]] == reset["active_level"]:
                updated.update(reset["values"])
                if reset.get("asynchronous"):
                    output_values.update(reset["values"])
                break
        rows.append({"inputs": {k: values[k] for k in inputs}, "state": {k: values[k] for k in next_state},
                     "outputs": {k: expr.resolve(output_values) for k, expr in formulas.items()}, "next_state": updated})
    return rows
