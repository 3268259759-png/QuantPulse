"""Start, inspect or stop the local cash-observation experiment."""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import lab

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / 'reports' / 'forward-cash-v03'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['start', 'status', 'stop'])
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    folder = args.out.resolve()
    if args.command == 'start':
        status = lab.paper_status(folder)
        if status['status'] in ('running', 'starting', 'unresponsive', 'data_error'):
            print(json.dumps(status, ensure_ascii=False, indent=2))
            return 0
        folder.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, str(ROOT / 'lab.py'), 'paper', '--strategy', 'cash', '--out', str(folder)]
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        with (folder / 'console.log').open('ab') as log:
            child = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=log, **options)
        for _ in range(20):
            if child.poll() is not None:
                print('Start failed; inspect ' + str(folder / 'console.log'))
                return 2
            status = lab.paper_status(folder)
            if status['status'] != 'not_started' and status['status'] != 'stopped':
                break
            time.sleep(.1)
        print(json.dumps(dict(pid=child.pid, report=str(folder / 'latest.html'), **status),
                         ensure_ascii=False, indent=2))
    elif args.command == 'stop':
        if not folder.exists():
            print('No experiment to stop.')
            return 0
        (folder / 'stop.request').touch()
        print('Stop requested. In-flight public requests finish before the process exits.')
    else:
        print(json.dumps(lab.paper_status(folder), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
