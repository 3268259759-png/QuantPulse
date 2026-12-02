"""QuantPulse research, public-data diagnostics and persistent local paper trading."""
import argparse
import hashlib
import html
import json
import math
import sqlite3
import statistics
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import quantpulse as baseline

VERSION = '0.2.0'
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
    url = 'https://www.okx.com/api/v5/' + section + '/' + endpoint + '?' + urlencode(params)
    try:
        with urlopen(Request(url, headers={'User-Agent': 'QuantPulse/' + VERSION}), timeout=15) as response:
            result = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f'OKX HTTP {error.code}: public market access unavailable') from error
    if result.get('code') != '0' or not isinstance(result.get('data'), list):
        raise RuntimeError('Invalid public API response')
    return result['data']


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


def simulate(rows, settings):
    settings.validate()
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
        entry = rows[index]['open'] * (1 + settings.spread / 2) * (1 + settings.slippage)
        notional = min(25.0, equity / (1 + settings.fee))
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
        exit_price = raw_exit * (1 - settings.slippage)
        net, fees, funding = net_pnl(entry, exit_price, notional, exit_ts - rows[index]['ts'], settings)
        equity += net
        peak = max(peak, equity)
        halted = equity <= peak * .90
        counts[current_day] = counts.get(current_day, 0) + 1
        exit_day = baseline.day(exit_ts)
        losses[exit_day] = losses.get(exit_day, 0) - net
        trades.append(dict(entry_ts=rows[index]['ts'], exit_ts=exit_ts, entry=entry, exit=exit_price,
                           notional=notional, net=net, fees=fees, funding=funding, reason=reason))
        index = cursor + 1
    result = baseline.stats(trades)
    positive = [trade['net'] for trade in trades if trade['net'] > 0]
    result.update(funding=sum(trade['funding'] for trade in trades),
                  largest_win_share=max(positive) / sum(positive) if positive else None,
                  trades_log=trades)
    return result


def compare(rows, source, settings):
    validate_bars(rows)
    if len(rows) < 300:
        raise ValueError('Need at least 300 continuous minutes')
    split = int(len(rows) * .7)
    # No position or label crosses the split. Both partitions start with warmup.
    partitions = {'development': rows[:split], 'holdout': rows[split:]}
    results = {}
    for strategy in STRATEGIES:
        config = Settings(**{**asdict(settings), 'strategy': strategy})
        results[strategy] = {}
        for name, partition in partitions.items():
            results[strategy][name] = simulate(partition, config)
        stressed = Settings(**{**asdict(config), 'slippage': config.slippage * 3})
        results[strategy]['holdout_stressed'] = simulate(partitions['holdout'], stressed)
    winner = max(STRATEGIES, key=lambda name: results[name]['development']['net_pnl'])
    return dict(version=VERSION, source=source, settings=asdict(settings), split_ts=rows[split]['ts'],
                data_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
                selected_on_development=winner, strategies=results,
                live_approved=False, limitations=['OHLC fills assumed', 'funding is a scenario input',
                'drawdown measured at closed trades', 'single holdout is not statistical proof'])


def minimum_order(instrument, ask):
    base = instrument.get('baseCcy') or instrument.get('instId', '').split('-')[0]
    if instrument.get('ctValCcy') != base:
        raise ValueError('Only base-denominated linear contracts supported for sizing')
    amount = Decimal(instrument['minSz']) * Decimal(instrument['ctVal']) * Decimal(str(ask))
    return float(amount)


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


def connect(path):
    connection = sqlite3.connect(path, timeout=5)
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
            exit_price = bid * (1 - settings.slippage)
            net, fees, funding = net_pnl(position['entry'], exit_price, position['notional'], now - position['entry_ts'], settings)
            state['equity'] += net
            state['trades'].append(dict(**position, exit_ts=now, exit=exit_price, net=net, fees=fees, funding=funding, reason=reason))
            state['position'] = None
        state['peak'] = max(state['peak'], state['equity'])
        unrealized = 0 if not state['position'] else net_pnl(position['entry'], bid * (1 - settings.slippage), position['notional'], now - position['entry_ts'], settings)[0]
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
    state['position'] = dict(entry_ts=now, entry=ask * (1 + settings.slippage), notional=min(25, state['equity'] / (1 + settings.fee)))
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
        unrealized = net_pnl(p['entry'], state['quote']['bid'] * (1 - state['settings']['slippage']), p['notional'], now - p['entry_ts'], Settings(**state['settings']))[0]
    payload = dict(date_utc=day, mode='LOCAL_PAPER', strategy=state['settings']['strategy'],
                   realized_net=net, fees=fees, cumulative_realized_balance=state['equity'],
                   unrealized=unrealized, quote_age_seconds=(now - state['quote']['ts']) / 1000 if state['quote'] else None,
                   successful_polls=state['polls'].get(day, 0), errors=state['errors'],
                   last_error=state['last_error'], last_action=state.get('last_action'),
                   halted=state['halted'], position=state['position'], trades=trades)
    baseline.save_json(folder / (day + '.json'), payload)
    text = '\n'.join([f'# QuantPulse 模拟日报 {day} UTC', '', '模式：本地模拟，策略：' + payload['strategy'],
                      f'今日平仓 {len(trades)} 笔，净盈亏 {net:.4f} USDT，费用 {fees:.4f} USDT。',
                      f'累计已实现余额 {state["equity"]:.4f}，未实现盈亏 {unrealized}。',
                      f'有效采样 {payload["successful_polls"]} 次，累计错误 {state["errors"]} 次。',
                      '采样次数不能证明持续在线；无采样时段未补造交易。',
                      '最近动作：' + str(payload['last_action']), '最近错误：' + str(state['last_error'])])
    (folder / (day + '.md')).write_text(text, encoding='utf-8')
    (folder / 'latest.html').write_text('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>QuantPulse</title><pre style="white-space:pre-wrap;font:18px sans-serif">' + html.escape(text) + '</pre>', encoding='utf-8')
    return payload


def paper(settings, folder, poll, once):
    settings.validate()
    if poll < 5:
        raise ValueError('Polling interval must be >=5 seconds')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # Hold a transaction through each poll: concurrent instances fail before reading state.
    with connect(folder / 'paper.sqlite') as db:
        while True:
            db.execute('BEGIN IMMEDIATE')
            saved = db.execute('SELECT body FROM state WHERE id=1').fetchone()
            state = json.loads(saved[0]) if saved else fresh_state(settings)
            if state['settings'] != asdict(settings):
                raise ValueError('Settings changed: use a new output folder to track the new experiment')
            now = int(time.time() * 1000)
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
            except (OSError, ValueError, RuntimeError, KeyError, IndexError) as error:
                state['errors'] += 1
                state['last_error'] = str(error)
                state['last_action'] = 'data_error'
            db.execute('INSERT INTO decisions(received,body) VALUES (?,?)', (now, json.dumps(dict(action=state.get('last_action'), error=state['last_error'], quote=state['quote'], position=state['position'], equity=state['equity']))))
            db.execute('INSERT OR REPLACE INTO state VALUES (1,?)', (json.dumps(state),))
            db.commit()
            write_report(state, folder, now)
            print(state.get('last_action'), state['last_error'], flush=True)
            if once:
                return
            time.sleep(poll)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check', 'fetch', 'compare', 'paper'])
    parser.add_argument('--instrument', default='NVDA-USDT-SWAP')
    parser.add_argument('--input')
    parser.add_argument('--source', choices=['synthetic', 'exchange'])
    parser.add_argument('--out', default='reports/lab')
    parser.add_argument('--strategy', choices=STRATEGIES, default='cash')
    parser.add_argument('--rows', type=int, default=10000)
    parser.add_argument('--poll', type=int, default=10)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--funding-per-hour', type=float, default=0)
    args = parser.parse_args()
    settings = Settings(instrument=args.instrument, strategy=args.strategy, funding_per_hour=args.funding_per_hour)
    settings.validate()
    folder = Path(args.out)
    folder.mkdir(parents=True, exist_ok=True)
    if args.command == 'check':
        result = diagnose(settings)
        baseline.save_json(folder / 'health.json', result)
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'available' else 2
    if args.command == 'fetch':
        if not 1 <= args.rows <= 100000:
            parser.error('--rows must be 1..100000')
        records = {}
        after = None
        while len(records) < args.rows:
            params = dict(instId=args.instrument, bar='1m', limit=100)
            if after is not None:
                params['after'] = after
            page = public_api('market', 'history-candles', **params)
            if not page:
                break
            records.update({row['ts']: row for row in baseline.candles(page)})
            oldest = min(int(row[0]) for row in page)
            if after is not None and oldest >= after:
                break
            after = oldest
            time.sleep(.25)
        rows = sorted(records.values(), key=lambda row: row['ts'])[-args.rows:]
        baseline.write_csv(folder / 'candles.csv', rows)
        baseline.save_json(folder / 'quality.json', dict(requested=args.rows, **validate_bars(rows, continuous=False)))
    elif args.command == 'compare':
        if not args.input or not args.source:
            parser.error('compare requires --input and explicit --source')
        result = compare(baseline.load_csv(args.input), args.source, settings)
        baseline.save_json(folder / 'comparison.json', result)
        print('Selected using development data:', result['selected_on_development'])
    else:
        paper(settings, folder, args.poll, args.once)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
