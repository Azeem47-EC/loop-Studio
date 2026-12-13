"""Deterministic, conservative transistor stress and domain checks.

This is a nominal/off-state supply-envelope gate. It supplements extracted
ngspice functional sweeps; it does not claim transient oxide signoff.
"""
from __future__ import annotations
import re


def _devices(text: str, top: str):
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith('+') and lines:
            lines[-1] += ' ' + line[1:].strip()
        elif line and not line.startswith('*'):
            lines.append(line)
    inside = False
    found = False
    devices = []
    for line in lines:
        head = re.match(r'(?i)^\.subckt\s+(\S+)', line)
        if head:
            inside = head.group(1) == top
            found |= inside
            continue
        if re.match(r'(?i)^\.ends\b', line):
            inside = False
        elif inside and re.match(r'(?i)^[xm]\S+\s', line):
            tokens = line.split()
            positional = [t for t in tokens[1:] if '=' not in t]
            if len(positional) != 5:
                raise ValueError(f"Cannot determine four terminals and model for {tokens[0]}")
            devices.append({'name': tokens[0], 'drain': positional[0], 'gate': positional[1],
                            'source': positional[2], 'bulk': positional[3], 'model': positional[4]})
    if not found or not devices:
        raise ValueError('Top-cell transistor devices are missing')
    return devices


def validate_electrical(spec: dict, profile: dict, candidate_spice: str, extracted_spice: str) -> dict:
    """Fail closed on unreviewed models, terminal envelopes, or merged supply wells."""
    top = spec['top_cell']
    families = profile['device_families']
    model_map = {model: (name, 'nfet' if 'nfet' in model else 'pfet') for name, family in families.items() for model in family['models']}
    powers = {r['name'] for r in spec['rails'] if r['kind'] == 'power'}
    grounds = {r['name'] for r in spec['rails'] if r['kind'] == 'ground'}
    voltages = [float(v) for c in spec['corners'] for v in c['rail_voltages'].values()]
    voltages += [float(r.get('off_voltage_v') or 0.0) for r in spec['rails'] if r['kind'] == 'power']
    envelope = max(voltages) - min(voltages)
    operating_points = [dict(c['rail_voltages']) for c in spec['corners']]
    off_point = dict(spec['corners'][0]['rail_voltages'])
    for rail in spec['rails']:
        if rail['kind'] == 'power' and rail.get('off_voltage_v') is not None:
            off_point[rail['name']] = float(rail['off_voltage_v'])
    if off_point != operating_points[0]:
        operating_points.append(off_point)
    issues = []
    results = {}
    for label, text in (('candidate', candidate_spice), ('extracted', extracted_spice)):
        try:
            devices = _devices(text, top)
        except ValueError as exc:
            issues.append(f'{label}: {exc}')
            continue
        p_bulks = set()
        for device in devices:
            family_kind = model_map.get(device['model'])
            if not family_kind or family_kind[0] not in spec['device_families']:
                issues.append(f"{label} {device['name']}: unreviewed device model {device['model']}")
                continue
            family, kind = family_kind
            limits = families[family]
            if envelope > float(limits['max_supply_span_v']) + 1e-6:
                issues.append(f"{label} {device['name']}: {envelope:g} V rail envelope exceeds {family} stress limit")
            if kind == 'nfet' and device['bulk'] not in grounds:
                issues.append(f"{label} {device['name']}: nFET bulk is not tied to a declared ground rail")
            if kind == 'pfet':
                if device['bulk'] not in powers:
                    issues.append(f"{label} {device['name']}: pFET bulk is not tied to a declared power rail")
                p_bulks.add(device['bulk'])
            # Junction-bias bounds use exact declared terminal rails. Internal
            # source nodes are conservatively bounded by all supply rails.
            vbs_low, vbs_high = limits[kind]['vbs']
            for point in operating_points:
                low, high = min(point.values()), max(point.values())
                b_lo, b_hi = (point[device['bulk']], point[device['bulk']]) if device['bulk'] in point else (low, high)
                s_lo, s_hi = (point[device['source']], point[device['source']]) if device['source'] in point else (low, high)
                if b_lo - s_hi < vbs_low - 1e-6 or b_hi - s_lo > vbs_high + 1e-6:
                    issues.append(f"{label} {device['name']}: bulk-source junction stress may exceed {family} bounds")
                    break
        if len(powers) > 1 and len(p_bulks) < 2:
            issues.append(f'{label}: multi-rail pFET domains lack distinct well/bulk connections')
        results[label] = {'transistors': len(devices), 'p_bulk_rails': sorted(p_bulks)}
    return {'ok': not issues, 'issues': issues, 'rail_envelope_v': round(envelope, 5), 'netlists': results,
            'scope': 'conservative supply-envelope and well/bulk contract; ngspice checks outputs at operating scenarios'}
