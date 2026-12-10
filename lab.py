"""QuantPulse research, public-data diagnostics and persistent local paper trading."""
import argparse
import hashlib
import html
import json
import math
import os
import sqlite3
import statistics
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from contextlib import closing

import quantpulse as baseline
import accounting
from public_client import ORIGIN, PublicClient, counter_delta
from runtime import coverage, data_health, error_category, observe, single_instance

VERSION = '0.3.7'
API_BASE = ORIGIN
PUBLIC_CLIENT = PublicClient(user_agent='QuantPulse/' + VERSION)
STRATEGIES = ('cash', 'momentum', 'trend', 'reversion')


@dataclass(frozen=True)
class Settings:
    instrument: str = 'NVDA-USDT-SWAP'
    strategy: str = 'cash'
    fee: float = 0.0005
    slippage: float = 0.0002
    spread: float = 0.0004  # Historical full spread assumption; paper uses observed quotes.
    stop: float = 0.01
    target: float = 0.02
    hold_minutes: int = 60
    funding_per_hour: float = 0.0  # Scenario assumption, not observed exchange funding.

    def validate(self):
        if self.strategy not in STRATEGIES or self.hold_minutes < 1:
            raise ValueError('Invalid strategy or holding duration')
        for key in ('fee', 'slippage', 'spread', 'stop', 'target'):
            value = getattr(self, key)
            if not math.isfinite(value) or not 0 <= value < 1:
                raise ValueError('Invalid cost or exit setting: ' + key)
        if not self.stop or not self.target or not math.isfinite(self.funding_per_hour):
            raise ValueError('Invalid exit or funding assumption')


def public_api(section, endpoint, **params):
    return PUBLIC_CLIENT.get(section, endpoint, **params)


def validate_bars(rows, continuous=True):
    gaps = []
    previous = None
    for row in rows:
        values = [row[key] for key in ('open', 'high', 'low', 'close', 'volume')]
        if not all(math.isfinite(value) for value in values):
            raise ValueError('Non-finite OHLCV')
        if min(values[:4]) <= 0 or row['volume'] < 0:
            raise ValueError('Invalid OHLCV')
        if row['low'] > min(row['open'], row['close']) or row['high'] < max(row['open'], row['close']):
            raise ValueError('Inconsistent OHLCV')
        if row['ts'] % 60000:
            raise ValueError('Candle timestamp is not minute-aligned')
        if previous is not None:
            delta = row['ts'] - previous
            if delta <= 0:
                raise ValueError('Duplicate or unsorted candles')
            if delta != 60000:
                gaps.append({'after': previous, 'before': row['ts']})
        previous = row['ts']
    if continuous and gaps:
        raise ValueError('Missing minutes: split into continuous sections before research')
    return {'rows': len(rows), 'gaps': gaps}


def buy_signal(rows, strategy):
    if len(rows) < 31 or not rows[-1]['volume']:
        return False
    closes = [row['close'] for row in rows[-31:]]
    if strategy == 'cash':
        return False
    if strategy == 'momentum':
        return bool(baseline.signal(rows[-6:]))
    if strategy == 'trend':
        return closes[-1] > max(row['high'] for row in rows[-21:-1]) and statistics.mean(closes[-10:]) > statistics.mean(closes[-30:])
    mean = statistics.mean(closes[-21:-1])
    deviation = statistics.pstdev(closes[-21:-1])
    return deviation > 0 and closes[-2] < mean - 2 * deviation and closes[-1] > closes[-2]


def net_pnl(entry, exit_price, notional, duration_ms, settings):
    quantity = notional / entry
    fees = settings.fee * quantity * (entry + exit_price)
    funding = notional * settings.funding_per_hour * duration_ms / 3600000
    return quantity * (exit_price - entry) - fees - funding, fees, funding


def simulate(rows, settings, funding_ledger=None, contract_spec=None):
    settings.validate()
    if contract_spec is not None:
        contract_spec = accounting.contract_spec(contract_spec, settings.instrument)
    if funding_ledger and settings.funding_per_hour:
        raise ValueError('Settlement ledger and hourly funding scenario cannot be combined')
    if funding_ledger and rows and not (funding_ledger['coverage_start'] <= rows[0]['ts']
            and rows[-1]['ts'] + 60000 <= funding_ledger['coverage_end']):
        raise ValueError('Candles lie outside declared funding coverage')
    equity = 50.0
    peak = equity
    halted = False
    trades = []
    counts = {}
    losses = {}
    index = 31
    while index < len(rows):
        current_day = baseline.day(rows[index]['ts'])
        history = rows[max(0, index - 100):index]
        if halted or counts.get(current_day, 0) >= 10 or losses.get(current_day, 0) >= 1 or not buy_signal(history, settings.strategy):
            index += 1
            continue
        raw_entry = rows[index]['open'] * (1 + settings.spread / 2)
        entry = accounting.execution_price(raw_entry, settings.slippage, contract_spec, True) if contract_spec else raw_entry * (1 + settings.slippage)
        budget = min(25.0, equity / (1 + settings.fee))
        size = accounting.size_order(contract_spec, entry, budget) if contract_spec else dict(notional=budget)
        if size is None:
            index += 1
            continue
        notional = size['notional']
        end = min(len(rows), index + settings.hold_minutes)
        reason = 'end_of_data'
        for cursor in range(index, end):
            row = rows[cursor]
            # Convert historical trade prices into an assumed bid before testing exits.
            bid_open = row['open'] * (1 - settings.spread / 2)
            stop = entry * (1 - settings.stop)
            target = entry * (1 + settings.target)
            if row['low'] * (1 - settings.spread / 2) <= stop:
                raw_exit = min(stop, bid_open)
                reason = 'stop'
                break
            if row['high'] * (1 - settings.spread / 2) >= target:
                raw_exit = target
                reason = 'target'
                break
            raw_exit = row['close'] * (1 - settings.spread / 2)
            if cursor == index + settings.hold_minutes - 1:
                reason = 'timeout'
        exit_ts = rows[cursor]['ts'] + 60000
        exit_price = accounting.execution_price(raw_exit, settings.slippage, contract_spec, False) if contract_spec else raw_exit * (1 - settings.slippage)
        net, fees, funding = net_pnl(entry, exit_price, notional, exit_ts - rows[index]['ts'], settings)
        if funding_ledger:
            funding = accounting.funding_charge(funding_ledger, rows[index]['ts'], exit_ts, notional / entry)
            net -= funding
        equity += net
        peak = max(peak, equity)
        halted = equity <= peak * .90
        counts[current_day] = counts.get(current_day, 0) + 1
        exit_day = baseline.day(exit_ts)
        losses[exit_day] = losses.get(exit_day, 0) - net
        trades.append(dict(entry_ts=rows[index]['ts'], exit_ts=exit_ts, entry=entry, exit=exit_price,
                           **size, net=net, fees=fees, funding=funding, reason=reason))
        index = cursor + 1
    result = baseline.stats(trades)
    positive = [trade['net'] for trade in trades if trade['net'] > 0]
    result.update(funding=sum(trade['funding'] for trade in trades),
                  largest_win_share=max(positive) / sum(positive) if positive else None,
                  trades_log=trades)
    return result


def compare(rows, source, settings, funding_ledger=None, contract_spec=None):
    validate_bars(rows)
    if len(rows) < 300:
        raise ValueError('Need at least 300 continuous minutes')
    if funding_ledger is not None:
        funding_ledger = accounting.funding_ledger(funding_ledger, settings.instrument, source)
    if contract_spec is not None:
        contract_spec = accounting.contract_spec(contract_spec, settings.instrument)
    split = int(len(rows) * .7)
    # No position or label crosses the split. Both partitions start with warmup.
    partitions = {'development': rows[:split], 'holdout': rows[split:]}
    results = {}
    for strategy in STRATEGIES:
        config = Settings(**{**asdict(settings), 'strategy': strategy})
        results[strategy] = {}
        for name, partition in partitions.items():
            results[strategy][name] = simulate(partition, config, funding_ledger, contract_spec)
        stressed = Settings(**{**asdict(config), 'slippage': config.slippage * 3})
        results[strategy]['holdout_stressed'] = simulate(partitions['holdout'], stressed, funding_ledger, contract_spec)
    winner = max(STRATEGIES, key=lambda name: results[name]['development']['net_pnl'])
    return dict(version=VERSION, source=source, settings=asdict(settings), split_ts=rows[split]['ts'],
                rows=len(rows), first_ts=rows[0]['ts'], last_ts=rows[-1]['ts'],
                contract_spec=contract_spec, sizing_mode='frozen_contract_spec' if contract_spec else 'fractional_legacy',
                data_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
                selected_on_development=winner, strategies=results,
                funding_mode='settlement_reconstruction' if funding_ledger else 'unverified_hourly_scenario',
                funding_mark_price_model=funding_ledger['mark_price_model'] if funding_ledger else None,
                funding_ledger_sha256=hashlib.sha256(json.dumps(funding_ledger, sort_keys=True).encode()).hexdigest() if funding_ledger else None,
                live_approved=False, limitations=['OHLC fills assumed',
                'funding coverage and settlement marks are declared by input; not account bills' if funding_ledger else 'funding is a scenario input',
                'drawdown measured at closed trades', 'single holdout is not statistical proof'])


def minimum_order(instrument, ask):
    base = instrument.get('baseCcy') or instrument.get('instId', '').split('-')[0]
    if instrument.get('ctValCcy') != base:
        raise ValueError('Only base-denominated linear contracts supported for sizing')
    amount = Decimal(instrument['minSz']) * Decimal(instrument['ctVal']) * Decimal(str(ask))
    return float(amount)


def write_comparison_report(result, folder):
    folder = Path(folder)
    names = dict(cash='空仓', momentum='动量', trend='趋势突破', reversion='均值回归')
    lines = ['# QuantPulse 扩展历史研究', '',
             f'数据来源：{result["source"]}，分钟线 {result["rows"]} 根。',
             '仅按前70%开发段选择：' + names[result['selected_on_development']] + '。后台策略不会自动切换。', '',
             '| 策略 | 开发段净盈亏 | 留出段净盈亏 | 三倍滑点净盈亏 | 留出交易数 | 留出资金费 | 留出平仓回撤 |',
             '|---|---:|---:|---:|---:|---:|---:|']
    table_rows = []
    for strategy in STRATEGIES:
        record = result['strategies'][strategy]
        holdout = record['holdout']
        cells = [names[strategy], f'{record["development"]["net_pnl"]:.6f}',
                 f'{holdout["net_pnl"]:.6f}', f'{record["holdout_stressed"]["net_pnl"]:.6f}',
                 str(holdout['trades']), f'{holdout["funding"]:.6f}',
                 f'{holdout["max_realized_drawdown_pct"]:.4f}%']
        lines.append('| ' + ' | '.join(cells) + ' |')
        table_rows.append(cells)
    settings = result['settings']
    note = (f'每段独立以50虚拟USDT起算；单边手续费 {settings["fee"] * 10000:g} bps，'
            f'单边滑点 {settings["slippage"] * 10000:g} bps，完整价差 {settings["spread"] * 10000:g} bps。')
    mark_model = ('结算分钟标记价开盘价' if result.get('funding_mark_price_model') == 'confirmed_1m_mark_candle_open_at_nominal_settlement'
                  else '输入文件提供的结算标记价')
    funding_note = ('采用实际结算费率与' + mark_model + '重建资金费。'
                    if result['funding_mode'] == 'settlement_reconstruction' else '资金费采用未核实的小时费率假设。')
    limitations = '扩展历史可能包含先前查看过的数据，不自动视为新的独立验证。分钟线成交、结算时刻和价差仍含假设；结果不是实盘账单。'
    lines.extend(['', note, funding_note, limitations, '', '数据摘要：' + result['data_sha256']])
    sizing_note = '数量模型：' + ('按合约快照取整' if result['sizing_mode'] == 'frozen_contract_spec' else '按固定名义金额估算')
    sizing_note += '；合约快照不证明历史规格始终相同。'
    lines.insert(-2, sizing_note)
    (folder / 'comparison.md').write_text('\n'.join(lines), encoding='utf-8')
    headings = ['策略', '开发净盈亏', '留出净盈亏', '三倍滑点', '留出交易数', '留出资金费', '留出平仓回撤']
    table = '<table><thead><tr>' + ''.join('<th>' + html.escape(h) + '</th>' for h in headings) + '</tr></thead><tbody>'
    table += ''.join('<tr>' + ''.join('<td>' + html.escape(c) + '</td>' for c in row) + '</tr>' for row in table_rows) + '</tbody></table>'
    title = '<h1>QuantPulse 扩展历史研究</h1><p>' + html.escape(lines[2]) + '</p><p>' + html.escape(lines[3]) + '</p>'
    body = title + '<div style="overflow:auto">' + table + '</div>'
    body += ''.join('<p>' + html.escape(note) + '</p>' for note in (note, funding_note, limitations, sizing_note))
    (folder / 'comparison.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>QuantPulse研究</title><style>body{font:16px/1.6 sans-serif;max-width:1100px;margin:32px auto;padding:0 16px;color:#172a3a}table{border-collapse:collapse;width:100%;white-space:nowrap}th,td{padding:10px;border-bottom:1px solid #dbe4ea;text-align:right}th:first-child,td:first-child{text-align:left}th{background:#edf4f8}</style>' + body + '</html>', encoding='utf-8')


def diagnose(settings):
    result = {'instrument': settings.instrument, 'version': VERSION, 'checked_at': int(time.time() * 1000),
              'freqtrade_compatibility': 'unverified', 'live_approved': False}
    try:
        instruments = public_api('public', 'instruments', instType='SWAP', instId=settings.instrument)
        if not instruments:
            raise ValueError('Instrument not returned by exchange')
        ticker = public_api('market', 'ticker', instId=settings.instrument)[0]
        instrument = instruments[0]
        result.update(status='available', instrument_spec=instrument,
                      minimum_notional=minimum_order(instrument, float(ticker['askPx'])))
        result['fits_25_usdt'] = result['minimum_notional'] <= 25
    except (OSError, ValueError, RuntimeError, KeyError, IndexError) as error:
        result.update(status='blocked_or_unverified', error=str(error))
    return result


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def connect(path):
    connection = sqlite3.connect(path, timeout=5, factory=ClosingConnection)
    connection.execute('CREATE TABLE IF NOT EXISTS bars (ts INTEGER PRIMARY KEY, body TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS quotes (ts INTEGER PRIMARY KEY, received INTEGER, body TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY, received INTEGER, body TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)')
    return connection


def fresh_state(settings):
    return dict(settings=asdict(settings), equity=50.0, peak=50.0, halted=False, position=None,
                last_bar=0, entries={}, trades=[], errors=0, polls={}, last_received=None,
                quote=None, last_error=None)


def step(state, rows, ticker, now):
    settings = Settings(**state['settings'])
    spec = state.get('contract_spec')
    bid, ask, ts = float(ticker['bidPx']), float(ticker['askPx']), int(ticker['ts'])
    if not all(math.isfinite(value) for value in (bid, ask)) or not 0 < bid <= ask or abs(now - ts) > 30000:
        raise ValueError('Stale or invalid quote')
    state['quote'] = {'bid': bid, 'ask': ask, 'ts': ts}
    day = baseline.day(now)
    state['polls'][day] = state['polls'].get(day, 0) + 1
    state['last_received'] = now
    position = state['position']
    if position:
        reason = None
        if bid <= position['entry'] * (1 - settings.stop):
            reason = 'stop'
        elif bid >= position['entry'] * (1 + settings.target):
            reason = 'target'
        elif now - position['entry_ts'] >= settings.hold_minutes * 60000:
            reason = 'timeout'
        if reason:
            exit_price = accounting.execution_price(bid, settings.slippage, spec, False) if spec else bid * (1 - settings.slippage)
            net, fees, funding = net_pnl(position['entry'], exit_price, position['notional'], now - position['entry_ts'], settings)
            state['equity'] += net
            state['trades'].append(dict(**position, exit_ts=now, exit=exit_price, net=net, fees=fees, funding=funding, reason=reason))
            state['position'] = None
        liquidation = accounting.execution_price(bid, settings.slippage, spec, False) if spec else bid * (1 - settings.slippage)
        unrealized = 0 if not state['position'] else net_pnl(position['entry'], liquidation, position['notional'], now - position['entry_ts'], settings)[0]
        state['peak'] = max(state['peak'], state['equity'] + unrealized)
        if state['equity'] + unrealized <= state['peak'] * .90:
            state['halted'] = True
        return 'position_managed'
    validate_bars(rows)
    if len(rows) < 31 or not 0 <= now - rows[-1]['ts'] - 60000 <= 90000:
        return 'missing_or_stale_candles'
    if state['last_bar'] >= rows[-1]['ts']:
        return 'already_processed'
    state['last_bar'] = rows[-1]['ts']
    daily_net = sum(trade['net'] for trade in state['trades'] if baseline.day(trade['exit_ts']) == day)
    if state['halted'] or daily_net <= -1 or state['entries'].get(day, 0) >= 10:
        return 'risk_pause'
    if (ask - bid) / ask > .001:
        return 'wide_spread'
    if not buy_signal(rows, settings.strategy):
        return 'no_signal'
    budget = min(25, state['equity'] / (1 + settings.fee))
    entry = accounting.execution_price(ask, settings.slippage, spec, True) if spec else ask * (1 + settings.slippage)
    size = accounting.size_order(spec, entry, budget) if spec else dict(notional=budget)
    if size is None:
        return 'below_minimum_order'
    state['position'] = dict(entry_ts=now, entry=entry, **size)
    state['entries'][day] = state['entries'].get(day, 0) + 1
    return 'paper_entry'


def write_report(state, folder, now):
    folder = Path(folder)
    day = baseline.day(now)
    trades = [trade for trade in state['trades'] if baseline.day(trade['exit_ts']) == day]
    net = sum(trade['net'] for trade in trades)
    fees = sum(trade['fees'] for trade in trades)
    unrealized = None
    if state['position'] and state['quote']:
        p = state['position']
        spec = state.get('contract_spec')
        bid = state['quote']['bid']
        slip = state['settings']['slippage']
        liquidation = accounting.execution_price(bid, slip, spec, False) if spec else bid * (1 - slip)
        unrealized = net_pnl(p['entry'], liquidation, p['notional'], now - p['entry_ts'], Settings(**state['settings']))[0]
    payload = dict(date_utc=day, mode='LOCAL_PAPER', strategy=state['settings']['strategy'],
                   generated_at=now, version=VERSION, live_approved=False,
                   realized_net=net, fees=fees, cumulative_realized_balance=state['equity'],
                   unrealized=unrealized, quote_age_seconds=(now - state['quote']['ts']) / 1000 if state['quote'] else None,
                   successful_polls=state['polls'].get(day, 0), errors=state['errors'],
                   last_error=state['last_error'], last_action=state.get('last_action'),
                   halted=state['halted'], position=state['position'], trades=trades,
                   coverage=coverage(state, now), monitoring=state.get('monitor'),
                   process=state.get('process'), funding_mode='unverified_hourly_scenario')
    payload['contract_spec'] = state.get('contract_spec')
    payload['sizing_mode'] = 'frozen_contract_spec' if state.get('contract_spec') else 'fractional_legacy'
    payload['health'] = data_health(state, now)
    payload['transport'] = state.get('transport')
    daily = state.get('monitor', {}).get('days', {}).get(day, {})
    payload['usable_polls'] = daily.get('usable', 0)
    payload['attempted_polls'] = daily.get('attempts', 0)
    payload['consecutive_unusable_polls'] = state.get('consecutive_unusable_polls', 0)
    baseline.save_json(folder / (day + '.json'), payload)
    text = '\n'.join([f'# QuantPulse 模拟日报 {day} UTC', '', '模式：本地模拟，策略：' + payload['strategy'],
                      '行情状态：' + {'fresh':'有效','stale':'已过期，等待有效行情','absent':'尚无有效报价',
                          'data_error':'采样失败，等待恢复','insufficient_candles':'分钟线不足，暂停入场'}[payload['health']['status']],
                      f'报价年龄 {payload["quote_age_seconds"]} 秒，连续不可用 {payload["consecutive_unusable_polls"]} 次。',
                      f'今日平仓 {len(trades)} 笔，净盈亏 {net:.4f} USDT，费用 {fees:.4f} USDT。',
                      f'累计已实现余额 {state["equity"]:.4f}，未实现盈亏 {unrealized}。',
                      f'今日有效采样 {payload["usable_polls"]} / 尝试 {payload["attempted_polls"]} 次，累计错误 {state["errors"]} 次。',
                      f'观察覆盖估计 {payload["coverage"]["observation_coverage_pct"]:.2f}%，累计观察 {payload["coverage"]["observed_seconds"]:.0f} 秒。',
                      '覆盖估计仅累计相邻有效采样间隔；断网、休眠和错误不补造交易。',
                      '余额中的资金费按小时费率估算。可用 manage.py funding-audit 按公开已结算费率核算已结束的 UTC 日。',
                      '请求重试统计：' + (f'本次进程 {state["transport"]["requests"]} 次请求、{state["transport"]["attempts"]} 次尝试、{state["transport"]["recovered_requests"]} 次重试恢复。' if state.get('transport') else '尚未记录'),
                      '最近动作：' + str(payload['last_action']), '最近错误：' + str(state['last_error'])])
    (folder / (day + '.md')).write_text(text, encoding='utf-8')
    audit_link = '<p><a href="audit/latest.html">查看持续观察验收报告</a></p>' if (folder / 'audit' / 'latest.html').exists() else ''
    prior_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    funding_report = Path('funding-audit') / prior_day / 'index.html'
    if (folder / funding_report).is_file():
        audit_link += f'<p><a href="{funding_report.as_posix()}">查看 {prior_day} UTC 模拟资金费核算</a></p>'
    (folder / 'latest.html').write_text('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>QuantPulse</title>' + audit_link + '<pre style="white-space:pre-wrap;font:18px sans-serif">' + html.escape(text) + '</pre>', encoding='utf-8')
    baseline.save_json(folder / 'latest.json', payload)
    return payload


def paper(settings, folder, poll, once, max_polls=None, contract_spec=None, audit_reports=False,
          resume=False):
    settings.validate()
    if not math.isfinite(poll) or poll < 5:
        raise ValueError('Polling interval must be >=5 seconds')
    if max_polls is not None and max_polls < 1:
        raise ValueError('max_polls must be positive')
    if contract_spec is not None:
        contract_spec = accounting.contract_spec(contract_spec, settings.instrument)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with single_instance(folder):
        stop = folder / 'stop.request'
        if resume:
            ledger = folder / 'paper.sqlite'
            if stop.exists() or not ledger.is_file():
                return
            with closing(sqlite3.connect(ledger.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                if not db.execute('SELECT 1 FROM state WHERE id=1').fetchone():
                    raise ValueError('Existing paper ledger contains no saved account')
        else:
            stop.unlink(missing_ok=True)
        baseline.save_json(folder / 'runner.json', dict(pid=os.getpid(), started_at=int(time.time() * 1000)))
        _paper_loop(settings, folder, poll, once, max_polls, stop, contract_spec, audit_reports)


def _paper_loop(settings, folder, poll, once, max_polls, stop, contract_spec, audit_reports):
    completed = 0
    last_audit = 0
    state = None
    with connect(folder / 'paper.sqlite') as db:
        try:
            while not stop.exists():
                db.execute('BEGIN IMMEDIATE')
                saved = db.execute('SELECT body FROM state WHERE id=1').fetchone()
                state = json.loads(saved[0]) if saved else fresh_state(settings)
                if not saved:
                    state['contract_spec'] = contract_spec
                if state['settings'] != asdict(settings):
                    raise ValueError('Settings changed: use a new output folder to track the new experiment')
                if state.get('contract_spec') != contract_spec:
                    raise ValueError('Contract sizing changed: use a new output folder')
                now = int(time.time() * 1000)
                state['process'] = dict(pid=os.getpid(), status='running')
                transport_before = PUBLIC_CLIENT.snapshot()
                usable = False
                try:
                    bars = baseline.candles(public_api('market', 'candles', instId=settings.instrument, bar='1m', limit=100))
                    ticker = public_api('market', 'ticker', instId=settings.instrument)[0]
                    now = int(time.time() * 1000)
                    action = step(state, bars, ticker, now)
                    for row in bars:
                        db.execute('INSERT OR REPLACE INTO bars VALUES (?,?)', (row['ts'], json.dumps(row)))
                    db.execute('INSERT OR IGNORE INTO quotes VALUES (?,?,?)', (int(ticker['ts']), now, json.dumps(ticker)))
                    state['last_action'] = action
                    state['last_error'] = None
                    usable = action != 'missing_or_stale_candles'
                except (OSError, ValueError, RuntimeError, KeyError, IndexError) as error:
                    state['errors'] += 1
                    state['last_error'] = str(error)
                    state['last_action'] = 'data_error'
                now = int(time.time() * 1000)
                state['transport'] = PUBLIC_CLIENT.snapshot()
                transport_delta = counter_delta(transport_before, state['transport'])
                if completed == 0 and state.get('monitor'):
                    state['monitor']['last_usable'] = None
                observe(state, now, poll, usable)
                state['consecutive_unusable_polls'] = 0 if usable else state.get('consecutive_unusable_polls', 0) + 1
                if usable:
                    state['last_usable_received'] = now
                db.execute('INSERT INTO decisions(received,body) VALUES (?,?)', (now, json.dumps(dict(action=state.get('last_action'), error=state['last_error'], error_category=error_category(state['last_error']), usable=usable, first_after_start=completed == 0, poll_seconds=poll, transport=transport_delta, quote=state['quote'], position=state['position'], equity=state['equity']))))
                db.execute('INSERT OR REPLACE INTO state VALUES (1,?)', (json.dumps(state),))
                db.commit()
                write_report(state, folder, now)
                if audit_reports and now - last_audit >= 60000:
                    import audit
                    try:
                        audit.generate(folder, now=now)
                    except Exception as error:
                        print('Audit report unavailable:', error, flush=True)
                    last_audit = now
                print(state.get('last_action'), state['last_error'], flush=True)
                completed += 1
                if once or (max_polls is not None and completed >= max_polls):
                    break
                deadline = time.monotonic() + poll
                while not stop.exists() and time.monotonic() < deadline:
                    time.sleep(min(.5, max(0, deadline - time.monotonic())))
        except KeyboardInterrupt:
            pass
        finally:
            db.rollback()
            saved = db.execute('SELECT body FROM state WHERE id=1').fetchone()
            state = json.loads(saved[0]) if saved else None
            if state is not None and state.get('process', {}).get('pid') == os.getpid():
                state['process']['status'] = 'stopped'
                if state.get('monitor'):
                    state['monitor']['last_usable'] = None
                db.execute('INSERT OR REPLACE INTO state VALUES (1,?)', (json.dumps(state),))
                db.commit()
                write_report(state, folder, int(time.time() * 1000))
                if audit_reports:
                    import audit
                    try:
                        audit.generate(folder)
                    except Exception as error:
                        print('Final audit unavailable:', error, flush=True)


def paper_status(folder):
    folder = Path(folder)
    latest = folder / 'latest.json'
    if not folder.exists():
        return dict(status='not_started', live_approved=False)
    now = int(time.time() * 1000)
    try:
        with single_instance(folder):
            running = False
    except RuntimeError:
        running = True
    if not latest.exists():
        return dict(status='starting' if running else 'not_started', live_approved=False)
    report = json.loads(latest.read_text(encoding='utf-8'))
    runner_file = folder / 'runner.json'
    if running and runner_file.exists():
        runner = json.loads(runner_file.read_text(encoding='utf-8'))
        if runner.get('pid') != (report.get('process') or {}).get('pid'):
            return dict(status='starting', process=runner, live_approved=False)
    monitor = report.get('monitoring') or {}
    age = (now - monitor['last_attempt']) / 1000 if monitor.get('last_attempt') else None
    status = 'stopped'
    if running:
        status = 'running' if age is not None and age <= max(60, monitor.get('poll_seconds', 10) * 3) else 'unresponsive'
        if status == 'running' and report.get('last_error'):
            status = 'data_error'
    quote_age = report.get('quote_age_seconds')
    if quote_age is not None:
        quote_age += (now - report['generated_at']) / 1000
    health = data_health(dict(quote={'ts': now - quote_age * 1000} if quote_age is not None else None,
                             last_error=report.get('last_error'), last_action=report.get('last_action')), now)
    process = report.get('process')
    if not running and process:
        process = dict(process, status='stopped')
    return dict(status=status, process=process, heartbeat_age_seconds=age,
                last_error=report.get('last_error'), last_action=report.get('last_action'),
                strategy=report['strategy'], balance=report['cumulative_realized_balance'],
                errors=report['errors'], usable_observations=sum(d['usable'] for d in monitor.get('days', {}).values()),
                data_health=health,
                coverage=coverage({'monitor': monitor}, now),
                quote_age_seconds=quote_age,
                live_approved=False)


def fetch_history(settings, folder, requested, *, end_before=None, observed_rows=()):
    """Resume one frozen, paginated dataset without mixing instruments."""
    if not 1 <= requested <= 100000:
        raise ValueError('rows must be 1..100000')
    if observed_rows and end_before is None:
        raise ValueError('Observed candles require a fixed window')
    if end_before is not None:
        if type(end_before) is not int or end_before % 60000 or not requested * 60000 <= end_before <= time.time() * 1000:
            raise ValueError('Fixed window must contain only completed minutes')
        first_ts = end_before - requested * 60000
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    error = None
    with single_instance(folder), connect(folder / 'history.sqlite') as db:
        saved = db.execute('SELECT body FROM state WHERE id=1').fetchone()
        metadata = json.loads(saved[0]) if saved else dict(instrument=settings.instrument,
            api_base=API_BASE, source='exchange', started_at=int(time.time() * 1000), after=end_before)
        if metadata['instrument'] != settings.instrument or metadata['api_base'] != API_BASE:
            raise ValueError('Dataset source changed: use a new output folder')
        if saved and (metadata.get('end_before') != end_before or
                      (end_before is not None and metadata.get('fixed_rows') != requested)):
            raise ValueError('Dataset window changed: use a new output folder')
        if end_before is not None:
            metadata.update(end_before=end_before, fixed_rows=requested)
            validate_bars(observed_rows, continuous=False)
            for row in observed_rows:
                if not first_ts <= row['ts'] < end_before:
                    raise ValueError('Observed candle outside the fixed window')
                stored = db.execute('SELECT body FROM bars WHERE ts=?', (row['ts'],)).fetchone()
                if stored and json.loads(stored[0]) != row:
                    raise ValueError('Conflicting observed candle')
                if not stored:
                    db.execute('INSERT INTO bars VALUES (?,?)', (row['ts'], json.dumps(row)))
                    metadata['from_observer'] = metadata.get('from_observer', 0) + 1
            db.execute('INSERT OR REPLACE INTO state VALUES (1,?)', (json.dumps(metadata),))
            db.commit()
            present = {ts for ts, in db.execute('SELECT ts FROM bars')}
            missing = [ts for ts in range(first_ts, end_before, 60000) if ts not in present]
        try:
            while db.execute('SELECT COUNT(*) FROM bars').fetchone()[0] < requested:
                params = dict(instId=settings.instrument, bar='1m', limit=100)
                if end_before is not None:
                    # Work backwards within the last contiguous hole, preserving cached minutes.
                    tail = missing[-1]
                    count = 1
                    while count < min(100, len(missing)) and missing[-1-count] == tail - count * 60000:
                        count += 1
                    metadata['after'] = tail + 60000
                    params['limit'] = count
                if metadata['after'] is not None:
                    params['after'] = metadata['after']
                page = public_api('market', 'history-candles', **params)
                if not page:
                    break
                oldest = min(int(row[0]) for row in page)
                if metadata['after'] is not None and oldest >= metadata['after']:
                    raise ValueError('History pagination did not advance')
                batch = baseline.candles(page)
                validate_bars(batch, continuous=False)
                if end_before is not None:
                    cursor = metadata['after']
                    batch = [row for row in batch if cursor - count * 60000 <= row['ts'] < cursor]
                    if not batch or [row['ts'] for row in batch] != missing[-len(batch):] or batch[-1]['ts'] != tail:
                        raise ValueError('Missing confirmed minute in fixed history window')
                    del missing[-len(batch):]
                for row in batch:
                    db.execute('INSERT OR REPLACE INTO bars VALUES (?,?)', (row['ts'], json.dumps(row)))
                metadata['after'] = oldest
                db.execute('INSERT OR REPLACE INTO state VALUES (1,?)', (json.dumps(metadata),))
                db.commit()
                print('Confirmed candles:', db.execute('SELECT COUNT(*) FROM bars').fetchone()[0], flush=True)
                time.sleep(.25)
        except (OSError, ValueError, RuntimeError, KeyError, IndexError) as failure:
            error = str(failure)
        rows = [json.loads(row[0]) for row in db.execute('SELECT body FROM bars ORDER BY ts')][-requested:]
        temp = folder / 'candles.csv.tmp'
        baseline.write_csv(temp, rows)
        temp.replace(folder / 'candles.csv')
        quality = dict(**metadata, requested=requested, **validate_bars(rows, continuous=False),
                       complete=len(rows) >= requested, error=error,
                       first_ts=rows[0]['ts'] if rows else None, last_ts=rows[-1]['ts'] if rows else None,
                       exported_at=int(time.time() * 1000),
                       csv_sha256=hashlib.sha256((folder / 'candles.csv').read_bytes()).hexdigest())
        baseline.save_json(folder / 'quality.json', quality)
    return quality


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check', 'fetch', 'funding', 'compare', 'paper', 'status', 'stop'])
    parser.add_argument('--instrument', default='NVDA-USDT-SWAP')
    parser.add_argument('--input')
    parser.add_argument('--source', choices=['synthetic', 'exchange'])
    parser.add_argument('--out', default='reports/lab')
    parser.add_argument('--strategy', choices=STRATEGIES, default='cash')
    parser.add_argument('--rows', type=int, default=10000)
    parser.add_argument('--poll', type=int, default=10)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--resume', action='store_true', help='Resume an existing paper ledger unless manually stopped')
    parser.add_argument('--audit', action='store_true', help='Refresh a read-only observation audit each minute')
    parser.add_argument('--max-polls', type=int, help='Stop after this many polls (including errors)')
    parser.add_argument('--contract-spec', help='Frozen public instrument JSON for paper sizing')
    parser.add_argument('--funding-ledger', help='Settled rates and settlement marks for backtest funding')
    parser.add_argument('--with-mark-candles', action='store_true', help='Reconstruct funding with minute mark opens')
    parser.add_argument('--funding-per-hour', type=float, default=0)
    args = parser.parse_args()
    if args.resume and args.command != 'paper':
        parser.error('--resume requires paper command')
    if args.audit and args.command != 'paper':
        parser.error('--audit requires paper command')
    if args.funding_ledger and args.command != 'compare':
        parser.error('--funding-ledger is only supported for historical compare')
    if args.contract_spec and args.command not in ('paper', 'compare'):
        parser.error('--contract-spec is only supported for paper/compare')
    if args.with_mark_candles and args.command != 'funding':
        parser.error('--with-mark-candles requires funding command')
    settings = Settings(instrument=args.instrument, strategy=args.strategy, funding_per_hour=args.funding_per_hour)
    settings.validate()
    folder = Path(args.out)
    folder.mkdir(parents=True, exist_ok=True)
    if args.command == 'status':
        print(json.dumps(paper_status(folder), indent=2, ensure_ascii=False))
        return 0
    if args.command == 'stop':
        (folder / 'stop.request').touch()
        print('Stop requested; pending public requests and report writes finish before exit.')
        return 0
    if args.command == 'check':
        result = diagnose(settings)
        baseline.save_json(folder / 'health.json', result)
        if result.get('instrument_spec'):
            baseline.save_json(folder / 'instrument.json', result['instrument_spec'])
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'available' else 2
    if args.command == 'fetch':
        quality = fetch_history(settings, folder, args.rows)
        print(json.dumps(quality, indent=2))
        return 0 if quality['complete'] and not quality['gaps'] and not quality['error'] else 2
    elif args.command == 'funding':
        if not args.input:
            parser.error('funding requires --input candles.csv to fix the requested time range')
        from funding import archive_rates, build_ledger
        rows = baseline.load_csv(args.input)
        if not rows:
            parser.error('funding requires non-empty candles')
        result = archive_rates(public_api, settings.instrument, rows[0]['ts'], rows[-1]['ts'] + 60000, folder)
        print(json.dumps({key: value for key, value in result.items() if key != 'rates'}, indent=2))
        print('Archived settled rates:', len(result['rates']))
        if result['complete'] and not result['error'] and args.with_mark_candles:
            ledger = build_ledger(public_api, result, folder)
            print('Reconstructed settlements:', len(ledger['events']), 'error:', ledger['error'])
            return 0 if ledger['complete'] and not ledger['error'] else 2
        return 0 if result['complete'] and not result['error'] else 2
    elif args.command == 'compare':
        if not args.input or not args.source:
            parser.error('compare requires --input and explicit --source')
        ledger = json.loads(Path(args.funding_ledger).read_text(encoding='utf-8')) if args.funding_ledger else None
        spec = json.loads(Path(args.contract_spec).read_text(encoding='utf-8')) if args.contract_spec else None
        result = compare(baseline.load_csv(args.input), args.source, settings, ledger, spec)
        baseline.save_json(folder / 'comparison.json', result)
        write_comparison_report(result, folder)
        print('Selected using development data:', result['selected_on_development'])
    else:
        spec = json.loads(Path(args.contract_spec).read_text(encoding='utf-8')) if args.contract_spec else None
        paper(settings, folder, args.poll, args.once, args.max_polls, spec, args.audit, args.resume)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
