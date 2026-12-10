"""Reconstruct a completed UTC day's funding against persisted paper positions."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import accounting
import funding
from audit import report_html
from quantpulse import save_json
from runtime import single_instance

DAY_MS = 86_400_000


def account_snapshot(folder, start, end):
    path = (folder / 'paper.sqlite').resolve()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        db.execute('BEGIN')
        row = db.execute('SELECT body FROM state WHERE id=1').fetchone()
        if not row:
            raise ValueError('No persisted paper account')
        state = json.loads(row[0])
        attempts = db.execute('SELECT COUNT(*) FROM decisions WHERE received>=? AND received<?',
                              (start, end)).fetchone()[0]
    monitor = state['monitor']
    if not monitor['started_at'] <= start < end <= monitor['last_attempt']:
        raise ValueError('Saved account history does not span the full UTC day')
    return state, attempts


def day_positions(state, start, end):
    """Local lab positions are long, single-entry and fully closed in one fill."""
    trades = state['trades']
    if not isinstance(trades, list):
        raise ValueError('Invalid paper trades')
    positions = []
    previous_exit = None
    for idx, trade in enumerate(trades + ([state['position']] if state['position'] is not None else [])):
        entered = trade['entry_ts']
        exited = trade['exit_ts'] if idx < len(trades) else None
        if (type(entered) is not int or entered < 0 or (idx < len(trades) and
                (type(exited) is not int or exited < entered))
                or (previous_exit is not None and entered < previous_exit)):
            raise ValueError('Invalid or overlapping paper positions')
        previous_exit = exited
        if entered >= end or (exited is not None and exited < start):
            continue
        notional = accounting.number(trade['notional'], 'notional')
        entry = accounting.number(trade['entry'], 'entry')
        qty = (accounting.number(trade['base_quantity'], 'base_quantity')
               if 'base_quantity' in trade else notional / entry)
        positions.append((entered, exited, qty, notional))
    return positions


def reconcile(state, raw, start, end):
    instrument = state['settings']['instrument']
    if not instrument.endswith('-USDT-SWAP'):
        raise ValueError('Expected a linear USDT paper swap')
    if raw.get('complete') is not True or raw.get('mark_price_model') != 'confirmed_1m_mark_candle_open_at_nominal_settlement':
        raise ValueError('Complete settled rates and confirmed settlement minute marks required')
    ledger = accounting.funding_ledger(raw, instrument, 'exchange')
    if not ledger['coverage_start'] <= start < end - 1 <= ledger['coverage_end']:
        raise ValueError('Settlement dataset does not cover the full UTC day')
    positions = day_positions(state, start, end)
    hourly = accounting.number(state['settings']['funding_per_hour'], 'hourly rate', positive=False)
    scenario = Decimal(0)
    for entered, exited, _, notional in positions:
        duration = min(end, exited if exited is not None else end) - max(start, entered)
        scenario += notional * hourly * duration / 3_600_000
    events = []
    total = Decimal(0)
    for event in raw['events']:
        ts = event['ts']
        if not start <= ts < end:
            continue
        held = next(((entered, qty) for entered, exited, qty, _ in positions
                     if entered < ts and (exited is None or ts <= exited)), None)
        charge = accounting.settlement_cost(event, held[1]) if held else Decimal(0)
        total += charge
        events.append(dict(**event, entry_ts=held[0] if held else None,
                           base_quantity=str(held[1]) if held else '0', cost_usdt=str(charge)))
    return dict(events=events, reconstructed_cost_usdt=str(total), hourly_cost_usdt=str(scenario),
                difference_usdt=str(total - scenario), positions_in_window=len(positions),
                mark_price_model=raw['mark_price_model'])


def generate(folder, day, api):
    start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()) * 1000
    end = start + DAY_MS
    if end > datetime.now(timezone.utc).timestamp() * 1000:
        raise ValueError('Choose a completed UTC day')
    folder = Path(folder)
    output = folder / 'funding-audit' / day.isoformat()
    output.mkdir(parents=True, exist_ok=True)
    with single_instance(output):
        result = dict(day_utc=day.isoformat(), status='incomplete', live_approved=False)
        try:
            state, attempts = account_snapshot(folder, start, end)
            instrument = state['settings']['instrument']
            result.update(instrument=instrument, strategy=state['settings']['strategy'], recorded_polls=attempts)
            public = output / 'public'
            rates = funding.archive_rates(api, instrument, start, end - 1, public)
            if rates['error'] or not rates['complete']:
                raise ValueError(rates['error'] or 'Incomplete settled-rate history')
            marks = funding.build_ledger(api, rates, public)
            if [(e['ts'], e['realized_rate']) for e in marks['events']] != [(r['ts'], r['realized_rate']) for r in rates['rates']]:
                raise ValueError(marks.get('error') or 'Settlement marks do not match the archived rates')
            result.update(reconcile(state, marks, start, end), status='complete')
        except (ValueError, OSError, KeyError, TypeError, RuntimeError, sqlite3.Error) as error:
            result['error'] = str(error)
        save_json(output / 'reconciliation.json', result)
        lines = ['# 模拟持仓资金费核算', '', f'核算日 {day.isoformat()} UTC']
        if result['status'] == 'complete':
            lines += [f"合约 {instrument}，当日账本记录 {attempts} 次采样。",
                      f"公开结算重建费用 {result['reconstructed_cost_usdt']} USDT，原小时模型 {result['hourly_cost_usdt']} USDT，差额 {result['difference_usdt']} USDT。",
                      '正数为支付，负数为收取。金额按模拟持仓和结算分钟标记价开盘价重建。', '',
                      '| 名义结算时间（UTC） | 已结算费率 | 标记价 | 持仓数量（基础资产） | 费用（USDT） |',
                      '|---|---:|---:|---:|---:|']
            for e in result['events']:
                stamp = datetime.fromtimestamp(e['ts']/1000, timezone.utc).strftime('%H:%M:%S')
                lines.append(f"| {stamp} | {e['realized_rate']} | {e['mark_price']} | {e['base_quantity']} | {e['cost_usdt']} |")
        else:
            lines.append('核算资料不完整。' + result['error'])
        tmp = output / 'index.html.tmp'
        tmp.write_text(report_html(lines, title='QuantPulse 模拟资金费核算'), encoding='utf-8')
        tmp.replace(output / 'index.html')
        return result
