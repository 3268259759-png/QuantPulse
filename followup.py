"""Replay the first three days following the frozen v0.3.1 exchange dataset."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import accounting
import funding
import lab
import quantpulse
from runtime import single_instance

ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT / 'evidence' / 'research-v031-summary.json'
MINUTES = 3 * 24 * 60
PAPER_DB = ROOT / 'reports' / 'forward-cash-v03' / 'paper.sqlite'


def observed_minutes(path, instrument, first, end):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        saved = db.execute('SELECT body FROM state WHERE id=1').fetchone()
        if not saved:
            return []
        state = json.loads(saved[0])
        if state['settings']['instrument'] != instrument or state.get('transport', {}).get('origin') != lab.API_BASE:
            raise ValueError('Paper archive instrument or public origin differs from reference')
        rows = []
        for ts, body in db.execute('SELECT ts,body FROM bars WHERE ts>=? AND ts<? ORDER BY ts', (first, end)):
            row = json.loads(body)
            if row['ts'] != ts:
                raise ValueError('Paper archive timestamp mismatch')
            rows.append(row)
        return rows


def evaluate(reference, rows, ledger):
    """All candidates use the same later window, with no fitting or reselection."""
    lab.validate_bars(rows)
    first = reference['last_ts'] + 60000
    if len(rows) != MINUTES or rows[0]['ts'] != first or rows[-1]['ts'] != first + (MINUTES - 1) * 60000:
        raise ValueError('Expected the complete window immediately following the reference')
    settings = lab.Settings(**reference['settings'])
    if reference['source'] != 'exchange' or ledger.get('complete') is not True:
        raise ValueError('Complete exchange funding data required')
    ledger = accounting.funding_ledger(ledger, settings.instrument, 'exchange')
    if ledger['mark_price_model'] != reference['funding_mark_price_model']:
        raise ValueError('Funding mark model differs from the reference')
    spec = accounting.contract_spec(reference['contract_spec'], settings.instrument)
    results = {}
    for strategy in lab.STRATEGIES:
        config = replace(settings, strategy=strategy)
        scenarios = {}
        for name, slip in [('base', config.slippage), ('stressed', 3 * config.slippage)]:
            stats = lab.simulate(rows, replace(config, slippage=slip), ledger, spec)
            scenarios[name] = {k: v for k, v in stats.items() if k != 'trades_log'}
        results[strategy] = scenarios
    return dict(rows=len(rows), first_ts=first, last_ts=rows[-1]['ts'],
                funding_events=sum(first < e['ts'] <= rows[-1]['ts'] + 60000 for e in ledger['events']),
                selected_in_reference=reference['selected_on_development'], strategies=results)


def run(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with single_instance(folder):
        reference_bytes = REFERENCE.read_bytes()
        reference = json.loads(reference_bytes)
        settings = lab.Settings(**reference['settings'])
        first = reference['last_ts'] + 60000
        end = first + MINUTES * 60000
        history = folder / 'history'
        result = dict(version=lab.VERSION, status='incomplete', source='exchange',
                      instrument=settings.instrument, first_ts=first, end_before=end, requested=MINUTES,
                      reference_sha256=hashlib.sha256(reference_bytes).hexdigest(), live_approved=False)
        observed = observed_minutes(PAPER_DB, settings.instrument, first, end)
        quality = lab.fetch_history(settings, history, MINUTES, end_before=end, observed_rows=observed)
        result.update(confirmed_minutes=quality['rows'], from_observer=quality.get('from_observer', 0),
                      missing_minutes=MINUTES - quality['rows'], csv_sha256=quality['csv_sha256'])
        if quality['error'] or not quality['complete'] or quality['gaps']:
            result.update(stage='candles', error=quality['error'] or 'Incomplete candle window')
        else:
            archive_dir = folder / 'funding'
            archive = funding.archive_rates(lab.public_api, settings.instrument, first, end, archive_dir)
            if not archive['complete'] or archive['error']:
                result.update(stage='rates', error=archive['error'] or 'Incomplete funding archive')
            else:
                ledger = funding.build_ledger(lab.public_api, archive, archive_dir)
                if not ledger['complete'] or ledger['error']:
                    result.update(stage='marks', error=ledger['error'] or 'Incomplete funding marks')
                else:
                    results = evaluate(reference, quantpulse.load_csv(history / 'candles.csv'), ledger)
                    result.update(**results, status='complete',
                                  funding_sha256=hashlib.sha256((archive_dir / 'funding-ledger.json').read_bytes()).hexdigest())
        result['checked_at_utc'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
        quantpulse.save_json(folder / 'followup.json', result)
        write_report(folder, result)
        return result


def write_report(folder, result):
    def utc_minute(ts):
        return datetime.fromtimestamp(ts / 1000, timezone.utc).strftime('%Y-%m-%d %H:%M')

    lines = ['# QuantPulse 三天样本外回放', '',
             f"{result['instrument']}，UTC {utc_minute(result['first_ts'])} 至 {utc_minute(result['end_before'] - 60000)}（含）。",
             f"已确认 {result['confirmed_minutes']} / {result['requested']} 根分钟线，其中 {result['from_observer']} 根来自本机模拟记录。",
             f"最近检查 {result['checked_at_utc']}。", '']
    if result['status'] == 'complete':
        lines += ['每个场景从 50 虚拟 USDT 空仓起算，沿用原研究的手续费、价差、合约规格和策略参数。',
                  f"资金费按 {result['funding_events']} 次公开结算费率和对应分钟标记价开盘价重建。", '',
                  '| 策略 | 基准净盈亏（USDT） | 三倍滑点净盈亏（USDT） | 基准交易数 |',
                  '|---|---:|---:|---:|']
        for key, label in [('cash', '空仓'), ('momentum', '动量'), ('trend', '趋势突破'), ('reversion', '均值回归')]:
            stats = result['strategies'][key]
            lines.append(f"| {label} | {stats['base']['net_pnl']:.6f} | {stats['stressed']['net_pnl']:.6f} | {stats['base']['trades']} |")
    else:
        stage = {'candles': '分钟线', 'rates': '已结算费率', 'marks': '结算标记价'}[result['stage']]
        lines += [f"验证待完成。缺少 {result['missing_minutes']} 根分钟线，当前停在{stage}采集。", '',
                  result['error']]
    temp = folder / 'followup.md.tmp'
    temp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    temp.replace(folder / 'followup.md')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'reports' / 'followup-v034')
    result = run(parser.parse_args().out)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['status'] == 'complete' else 2


if __name__ == '__main__':
    raise SystemExit(main())
