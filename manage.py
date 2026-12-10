"""Start, inspect or stop the local cash-observation experiment."""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import lab

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / 'reports' / 'forward-cash-v03'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['start', 'resume', 'status', 'stop', 'audit', 'funding-audit'])
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    parser.add_argument('--hours', type=float, default=24)
    parser.add_argument('--min-coverage', type=float, default=95)
    parser.add_argument('--day', type=date.fromisoformat, help='Completed UTC day for funding-audit (YYYY-MM-DD)')
    args = parser.parse_args()
    folder = args.out.resolve()
    if args.day and args.command != 'funding-audit':
        parser.error('--day requires funding-audit')
    if args.command == 'funding-audit':
        from paper_funding import generate
        today = datetime.now(timezone.utc).date()
        day = args.day or today - timedelta(days=1)
        if day >= today:
            parser.error('Choose a completed UTC day')
        result = generate(folder, day, lab.public_api)
        print(json.dumps(dict(report=str(folder / 'funding-audit' / day.isoformat() / 'index.html'),
                              **result), ensure_ascii=False, indent=2))
        return 0 if result['status'] == 'complete' else 2
    if args.command in ('start', 'resume'):
        if args.command == 'resume' and ((folder / 'stop.request').exists() or not (folder / 'paper.sqlite').is_file()):
            print('Resume skipped: experiment is paused or has no existing ledger.')
            return 0
        status = lab.paper_status(folder)
        if status['status'] in ('running', 'starting', 'unresponsive', 'data_error'):
            print(json.dumps(status, ensure_ascii=False, indent=2))
            return 0
        folder.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, str(ROOT / 'lab.py'), 'paper', '--strategy', 'cash', '--out', str(folder), '--audit']
        if args.command == 'resume':
            command.append('--resume')
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        with (folder / 'console.log').open('ab') as log:
            child = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=log, **options)
        runner_file = folder / 'runner.json'
        for _ in range(50):
            if child.poll() is not None:
                if args.command == 'resume' and (folder / 'stop.request').exists():
                    return 0
                if lab.paper_status(folder)['status'] in ('running', 'starting', 'unresponsive', 'data_error'):
                    return 0
                print('Start failed; inspect ' + str(folder / 'console.log'))
                return 2
            if runner_file.exists() and json.loads(runner_file.read_text(encoding='utf-8')).get('pid') == child.pid:
                status = lab.paper_status(folder)
                if status['status'] not in ('stopped', 'not_started'):
                    break
            time.sleep(.1)
        else:
            print('Startup has not been confirmed; inspect ' + str(folder / 'console.log'))
            return 2
        print(json.dumps(dict(pid=child.pid, report=str(folder / 'latest.html'), **status),
                         ensure_ascii=False, indent=2))
    elif args.command == 'audit':
        import audit
        result = audit.generate(folder, hours=args.hours, minimum_coverage=args.min_coverage)
        print(json.dumps(dict(passed=result['standard']['passed'], report=str(folder / 'audit' / 'latest.html'),
                              source_error=result['standard'].get('source_error'), live_approved=False), ensure_ascii=False, indent=2))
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
