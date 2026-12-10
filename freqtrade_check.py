"""Verify the optional Docker adapter; --market additionally probes public markets."""
import argparse
import json
import subprocess
import uuid
from pathlib import Path

from quantpulse import save_json

ROOT = Path(__file__).resolve().parent
IMAGE = 'freqtradeorg/freqtrade@sha256:ee69075f99d261fb16f8c2ff5f39d1bdc38b3ef0f648ac135fa0d3505fbafc71'


def run_container(arguments, offline):
    name = 'quantpulse-check-' + uuid.uuid4().hex[:10]
    command = ['docker', 'run', '--rm', '--pull', 'never', '--name', name,
               '--mount', f'type=bind,source={ROOT},target=/quantpulse,readonly']
    if offline:
        command += ['--network', 'none', '--entrypoint', 'python']
    else:
        cache = ROOT / 'reports' / 'freqtrade-check' / 'user_data'
        cache.mkdir(parents=True, exist_ok=True)
        command += ['--mount', f'type=bind,source={cache},target=/freqtrade/user_data']
        command += ['--entrypoint', 'python']
    command += [IMAGE] + arguments
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=240)
    except subprocess.TimeoutExpired:
        subprocess.run(['docker', 'stop', '-t', '2', name], capture_output=True, timeout=15)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--market', action='store_true')
    args = parser.parse_args()
    folder = ROOT / 'reports' / 'freqtrade-check'
    folder.mkdir(parents=True, exist_ok=True)
    result = dict(image=IMAGE, live_approved=False, market_status='not_checked')
    try:
        offline = run_container(['/quantpulse/adapters/freqtrade/verify.py'], True)
        (folder / 'offline.log').write_text(offline.stdout + offline.stderr, encoding='utf-8')
        if offline.returncode:
            raise RuntimeError('Offline adapter verification failed; see reports/freqtrade-check/offline.log')
        result['offline'] = json.loads(offline.stdout)
        if args.market:
            probe = run_container(['/quantpulse/adapters/freqtrade/probe_market.py'], False)
            (folder / 'market.log').write_text(probe.stdout + probe.stderr, encoding='utf-8')
            result['market_details'] = json.loads(probe.stdout)
            result['market_status'] = result['market_details']['market_status']
            if probe.returncode:
                raise RuntimeError('Public-market probe failed; see reports/freqtrade-check/market.log')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        result['error'] = str(error)
    save_json(folder / 'verification.json', result)
    print(json.dumps(result, indent=2))
    return 0 if not result.get('error') and (not args.market or result['market_status'] == 'available') else 2


if __name__ == '__main__':
    raise SystemExit(main())
