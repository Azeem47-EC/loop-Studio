"""Installed-profile check and optional bounded live intake smoke (no physical signoff)."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from core import Harness, normalize_config, atomic_json
from pdk_profiles import load_profile, discover_tools


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--capabilities', action='store_true')
    parser.add_argument('--structured', action='store_true')
    args = parser.parse_args()
    config = normalize_config({'max_calls': 3, 'max_retries': 0, 'max_iterations': 1, 'workers': 1, 'wall_timeout': 120, 'timeout': 60})
    profile = load_profile(config['pdk_root'], config['pdk'])
    result = {'pdk': profile['pdk'], 'snapshot': profile['snapshot'], 'pinned_files_validated': len(profile['files'])}
    if args.capabilities:
        result['capabilities'] = discover_tools(config)
    if args.live:
        for role in config['roles'].values():
            if 'generativelanguage.googleapis.com' in role['base_url']:
                role.update(base_url='https://generativelanguage.googleapis.com/v1beta', provider='gemini')
        if args.structured:
            for role in config['roles'].values(): role['json_mode'] = 'json_schema'
        root = Path(__file__).resolve().parents[1] / 'validation' / 'phase-a' / 'live-runs'
        report = Harness(root, lambda e: print(json.dumps({k:e[k] for k in ('stage','status','message')}), flush=True)).run({
            'prompt': 'Design a novel cell named ARC_MEMORY_X2_5 with drive strength 2.5 and a rising-edge state bit Q that captures D on CLK. Reset, power rails, clock period, setup/hold limits, load, slew and PVT were intentionally not specified. Preserve these missing inputs; do not choose defaults. Use sky130A. Return needs_information through the normal intake flow.',
            'config': config})
        result['live'] = {k:report.get(k) for k in ('id','status','verified','calls','tokens','reasons','error')}
        assert report['status'] == 'needs_information', result['live']
        assert report['spec']['drive_strength'] == 2.5 and report['spec']['sequential']
        assert not report['verified'] and report['calls'] == 1
    output = Path(__file__).resolve().parents[1] / 'validation' / 'phase-a'
    output.mkdir(parents=True, exist_ok=True)
    atomic_json(output / (('live-structured-intake.json' if args.structured else 'live-intake.json') if args.live else 'capabilities.json' if args.capabilities else 'installed-profile.json'), result)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
