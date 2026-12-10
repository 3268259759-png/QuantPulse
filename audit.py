"""Read-only observation audit; engineering acceptance never authorizes trading."""
import html
import json
import math
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

from quantpulse import save_json
from runtime import data_health, error_category, single_instance

ROOT = Path(__file__).resolve().parent
USABLE_ACTIONS = {'no_signal', 'already_processed', 'risk_pause', 'wide_spread',
                  'paper_entry', 'position_managed', 'below_minimum_order'}
CATEGORY_NAMES = dict(tls_verification='证书校验失败', http_forbidden='接口拒绝访问',
    rate_limit='请求限流', server_error='接口服务错误', timeout='连接超时', invalid_quote='报价无效或过期',
    invalid_candles='分钟线数据异常', transport='网络连接失败', other='其他错误',
    unusable_data='行情不足或不可用')


def sample_usable(body, received):
    if ('usable' in body and body['usable'] is not True) or body.get('error') or body.get('action') not in USABLE_ACTIONS:
        return False
    try:
        quote = body['quote']
        bid, ask = float(quote['bid']), float(quote['ask'])
        return (math.isfinite(bid) and math.isfinite(ask) and 0 < bid <= ask
                and abs(received - int(quote['ts'])) <= 30000)
    except (TypeError, ValueError, KeyError):
        return False


def interval_limit(body):
    poll = body.get('poll_seconds', 10)
    if not isinstance(poll, (int, float)) or not math.isfinite(poll) or poll < 5:
        return 30000
    scaled = poll * 3000
    return max(30000, int(scaled)) if math.isfinite(scaled) else 30000


def merge_intervals(intervals):
    merged = []
    for left, right in sorted(intervals):
        if merged and left <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    return merged


def window_audit(records, started_at, now, hours=24):
    if not math.isfinite(hours) or not 0 < hours <= 720:
        raise ValueError('Audit window must be >0 and <=720 hours')
    requested_ms = int(hours * 3600000)
    start = max(now - requested_ms, min(started_at, now))
    intervals, errors = [], Counter()
    sampled_intervals = []
    attempts = usable = legacy = clock_reversals = future = 0
    transport_polls = 0
    transport, attempt_failures = Counter(), Counter()
    previous = None
    last_received = None
    latest_usable = False
    for received, body in records:
        if received > now:
            future += 1
            previous = None
            continue
        good = sample_usable(body, received)
        if last_received is not None and received < last_received:
            clock_reversals += 1
            previous = None
        last_received = received
        if received >= start:
            attempts += 1
            usable += int(good)
            legacy += int('usable' not in body)
            if not good:
                errors[error_category(body.get('error')) or 'unusable_data'] += 1
            latest_usable = good
            stats = body.get('transport')
            fields = ('requests','attempts','recovered_requests','failed_requests')
            if isinstance(stats, dict) and all(isinstance(stats.get(k), int) and stats[k] >= 0 for k in fields):
                if not isinstance(stats.get('failures_by_category', {}), dict):
                    raise ValueError('Invalid transport failure counters')
                transport_polls += 1
                transport.update({key: stats[key] for key in fields})
                attempt_failures.update({k:v for k,v in stats.get('failures_by_category', {}).items()
                                         if isinstance(v,int) and v >= 0})
        if previous is not None and not body.get('first_after_start'):
            before, previous_body, previous_good = previous
            if 0 < received - before <= min(interval_limit(body), interval_limit(previous_body)):
                left, right = max(start, before), min(now, received)
                if left < right:
                    sampled_intervals.append((left, right))
                    if previous_good and good:
                        intervals.append((left, right))
        previous = (received, body, good)
    # Merge overlapping intervals so a backwards clock cannot inflate coverage.
    merged = merge_intervals(intervals)
    gaps, cursor = [], start
    for left, right in merged:
        if left > cursor:
            gaps.append(dict(start=cursor, end=left, seconds=(left - cursor) / 1000))
        cursor = right
    if cursor < now:
        gaps.append(dict(start=cursor, end=now, seconds=(now - cursor) / 1000))
    observed = sum(right - left for left, right in merged) / 1000
    evaluated = (now - start) / 1000
    sampled = sum(right - left for left, right in merge_intervals(sampled_intervals)) / 1000
    return dict(window_hours=hours, evaluated_start=start, evaluated_end=now,
        session_elapsed_seconds=max(0, now - started_at) / 1000,
        evaluated_seconds=evaluated, observed_seconds=observed,
        sampled_but_unusable_seconds=round(sampled - observed, 3),
        without_adjacent_polls_seconds=round(evaluated - sampled, 3),
        observation_coverage_pct=round(observed / evaluated * 100, 4) if evaluated else 0,
        attempts=attempts, usable_samples=usable, legacy_samples=legacy,
        transport_recorded_polls=transport_polls, transport=dict(transport), transport_attempt_failures=dict(attempt_failures),
        error_categories=dict(errors), clock_reversals=clock_reversals, future_records=future,
        latest_decision_usable=latest_usable, last_received=last_received,
        outage_count=len(gaps), longest_outage_seconds=max((g['seconds'] for g in gaps), default=0),
        longest_outages=sorted(gaps, key=lambda g: g['seconds'], reverse=True)[:10])


def standard_snapshot(folder, now, hours=24, minimum_coverage=95):
    if not math.isfinite(minimum_coverage) or not 0 <= minimum_coverage <= 100:
        raise ValueError('Minimum coverage must be 0..100')
    folder = Path(folder)
    path = folder / 'paper.sqlite'
    if not path.exists():
        return dict(passed=False, source_error='Paper database not found')
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        db.execute('BEGIN')
        saved = db.execute('SELECT body FROM state WHERE id=1').fetchone()
        if not saved:
            return dict(passed=False, source_error='No persisted state')
        state = json.loads(saved[0])
        if not isinstance(state, dict) or not isinstance(state.get('settings'), dict):
            raise ValueError('Invalid persisted state structure')
        first = db.execute('SELECT MIN(received) FROM decisions').fetchone()[0]
        started = min(first, state.get('monitor', {}).get('started_at', first)) if first is not None else now
        requested_start = now - int(hours * 3600000)
        predecessor = db.execute('SELECT received,body FROM decisions WHERE received < ? ORDER BY id DESC LIMIT 1', (requested_start,)).fetchall()
        rows = db.execute('SELECT received,body FROM decisions WHERE received >= ? ORDER BY id', (requested_start,)).fetchall()
        records = [(ts, json.loads(body)) for ts, body in predecessor + rows]
        if any(not isinstance(body,dict) for _,body in records):
            raise ValueError('Invalid persisted decision structure')
    stats = window_audit(records, started, now, hours)
    try:
        with single_instance(folder):
            alive = False
    except RuntimeError:
        alive = True
    alive = alive and state.get('process', {}).get('status', 'running') == 'running'
    health = data_health(state, now)
    heartbeat_age = (now - stats['last_received']) / 1000 if stats['last_received'] is not None else None
    heartbeat_limit = max(60, state.get('monitor', {}).get('poll_seconds', 10) * 3)
    checks = dict(window_elapsed=stats['session_elapsed_seconds'] >= hours * 3600,
                  coverage=stats['observation_coverage_pct'] >= minimum_coverage,
                  runner_active=alive, heartbeat_fresh=heartbeat_age is not None and 0 <= heartbeat_age <= heartbeat_limit,
                  quote_fresh=health['quote_fresh'], latest_sample_usable=stats['latest_decision_usable'],
                  clock_order_valid=not stats['clock_reversals'] and not stats['future_records'])
    return dict(**stats, health=health, runner_active=alive, heartbeat_age_seconds=heartbeat_age,
                strategy=state['settings']['strategy'], realized_balance=state['equity'],
                trades=len(state['trades']), position=state['position'],
                checks=checks, minimum_coverage_pct=minimum_coverage, passed=all(checks.values()))


def docker_state():
    command = ['docker', 'inspect', '--format', '{{json .State}}', 'quantpulse-quantpulse-freqtrade-1']
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
    if result.returncode:
        return dict(running=None, error='Docker container status unavailable')
    state = json.loads(result.stdout)
    return dict(running=bool(state['Running']), status=state['Status'], started_at=state['StartedAt'])


def freqtrade_candle(folder, now, container):
    path = folder / 'quantpulse-candle.json'
    try:
        candle = json.loads(path.read_bytes())
        if not isinstance(candle, dict) or candle.get('pair') != 'NVDA/USDT:USDT' or candle.get('timeframe') != '1m':
            raise ValueError('Unexpected candle identity')
        if candle.get('error'):
            raise ValueError('Strategy received an invalid candle')
        opened, seen = candle['open_ms'], candle['observed_at_ms']
        if type(opened) is not int or type(seen) is not int or opened <= 0 or opened % 60000:
            raise ValueError('Invalid candle timestamp')
        closed = opened + 60000
        price, volume = candle['close'], candle['volume']
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (price, volume)):
            raise ValueError('Invalid candle values')
        if price <= 0 or volume < 0 or not closed <= seen <= now:
            raise ValueError('Invalid candle values or clock order')
        age = (now - closed) / 1000
        result = dict(candle_close_ms=closed, candle_seen_ms=seen, candle_close_age_seconds=age)
        if container.get('running') is not True or not container.get('started_at'):
            status = 'session_unconfirmed'
        else:
            started = datetime.fromisoformat(container['started_at'].replace('Z', '+00:00'))
            if started.tzinfo is None:
                raise ValueError('Unknown container time zone')
            if seen < int(started.timestamp() * 1000):
                status = 'previous_session'
            elif age > 120:
                status = 'stale'
            elif volume == 0:
                status = 'no_volume'
            else:
                status = 'fresh'
        return dict(**result, market_data_freshness=status)
    except FileNotFoundError:
        return dict(market_data_freshness='not_measured')
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        return dict(market_data_freshness='invalid', candle_error=str(error))


def freqtrade_snapshot(folder, now, inspect=docker_state):
    folder = Path(folder)
    result = dict(market_data_freshness='not_measured', heartbeat_fresh=False, running=None)
    try:
        result.update(inspect())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result['process_error'] = str(error)
    result.update(freqtrade_candle(folder, now, result))
    log = folder / 'freqtrade.log'
    try:
        if log.exists():
            with log.open('rb') as handle:
                handle.seek(max(0, log.stat().st_size - 524288))
                lines = handle.read().decode('utf-8', errors='replace').splitlines()
        else:
            lines = []
    except OSError as error:
        lines = []
        result['log_error'] = str(error)
    if lines:
        heartbeats = [line for line in lines if 'Bot heartbeat' in line]
        if heartbeats:
            line = heartbeats[-1]
            try:
                stamp = datetime.strptime(line[:23], '%Y-%m-%d %H:%M:%S,%f').replace(tzinfo=timezone.utc)
                age = (now - int(stamp.timestamp() * 1000)) / 1000
                result.update(heartbeat_age_seconds=age, heartbeat_fresh=0 <= age <= 120,
                              worker_state='RUNNING' if "state='RUNNING'" in line else 'OTHER')
            except ValueError:
                result['log_error'] = 'Unrecognized heartbeat timestamp'
    path = folder / 'trades.sqlite'
    if path.exists():
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
                db.execute('BEGIN')
                result['trades'] = db.execute('SELECT COUNT(*) FROM trades').fetchone()[0]
                result['orders'] = db.execute('SELECT COUNT(*) FROM orders').fetchone()[0]
                result['open_trades'] = db.execute('SELECT COUNT(*) FROM trades WHERE is_open=1').fetchone()[0]
        except sqlite3.Error as error:
            result['database_error'] = str(error)
    return result


def local_time(ts):
    return datetime.fromtimestamp(ts / 1000, timezone.utc).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')


def report_html(lines, title='QuantPulse运行验收'):
    parts, in_table, header = [], False, False
    for line in lines:
        if line.startswith('|'):
            cells = [c.strip() for c in line.strip('|').split('|')]
            if all(c and set(c) <= set('-:') for c in cells):
                continue
            if not in_table:
                parts.append('<div class="scroll"><table>')
                in_table, header = True, True
            tag = 'th' if header else 'td'
            parts.append('<tr>' + ''.join(f'<{tag}>' + html.escape(c) + f'</{tag}>' for c in cells) + '</tr>')
            header = False
            continue
        if in_table:
            parts.append('</table></div>')
            in_table = False
        if not line:
            continue
        tag, text = ('h2', line[3:]) if line.startswith('## ') else (('h1', line[2:]) if line.startswith('# ') else ('p', line))
        parts.append(f'<{tag}>' + html.escape(text) + f'</{tag}>')
    if in_table:
        parts.append('</table></div>')
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>' + html.escape(title) + '</title><style>body{max-width:960px;margin:24px auto;padding:0 16px;font:17px/1.7 sans-serif;color:#173047}h1{font-size:26px}h2{font-size:21px;border-bottom:2px solid #dbe7ee;margin-top:32px}p{overflow-wrap:anywhere}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;font-size:14px;width:100%}th,td{padding:8px;border-bottom:1px solid #dbe7ee;text-align:left}th{background:#edf4f8}</style>' + ''.join(parts) + '</html>'


def generate(paper_folder, freqtrade_folder=None, out=None, now=None, hours=24, minimum_coverage=95):
    now = int(time.time() * 1000) if now is None else now
    folder = Path(out) if out else Path(paper_folder) / 'audit'
    folder.mkdir(parents=True, exist_ok=True)
    try:
        standard = standard_snapshot(paper_folder, now, hours, minimum_coverage)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        standard = dict(passed=False, source_error=str(error))
    fq = freqtrade_snapshot(freqtrade_folder or ROOT / 'reports' / 'freqtrade', now)
    payload = dict(generated_at=now, standard=standard, freqtrade=fq, live_approved=False,
        acceptance_scope='standard_simulator_engineering_observation_only',
        limitations=['coverage estimates adjacent usable samples, not continuous availability',
                     'legacy records use a conservative 30-second interval limit',
                     'Freqtrade heartbeats do not measure market-data freshness',
                     'engineering thresholds do not authorize trading'])
    save_json(folder / 'latest.json', payload)
    lines = ['# QuantPulse 持续观察验收', '', '生成时间：' + local_time(now) + '（北京时间）',
             '本地模拟器验收：' + ('运行观察达到设定阈值' if standard['passed'] else '运行观察尚未达标'),
             '本报告不授权实盘；两个模拟账户分别统计。', '', '## 本地模拟器']
    if standard.get('source_error'):
        lines.append('数据暂不可读：' + standard['source_error'])
    else:
        lines += [f'检查窗口：最近 {hours:g} 小时；覆盖率阈值：{minimum_coverage:g}%（可配置的工程验收条件）。',
            f'累计运行跨度 {standard["session_elapsed_seconds"] / 3600:.2f} 小时；当前窗口实际可评估 {standard["evaluated_seconds"] / 3600:.2f} 小时。',
            f'有效观察估计 {standard["observed_seconds"] / 3600:.2f} 小时，覆盖率 {standard["observation_coverage_pct"]:.2f}%。',
            f'相邻采样中至少一端行情不可用的时长 {standard["sampled_but_unusable_seconds"] / 3600:.2f} 小时，缺少相邻采样记录的时长 {standard["without_adjacent_polls_seconds"] / 3600:.2f} 小时。',
            f'有效采样 {standard["usable_samples"]} / 尝试 {standard["attempts"]} 次；最长缺口 {standard["longest_outage_seconds"]:.1f} 秒。',
            '采样进程：' + ('运行中' if standard['runner_active'] else '已停止') + '；报价：' + ('有效' if standard['health']['quote_fresh'] else '不可用') + f'；报价年龄：{standard["health"]["quote_age_seconds"]} 秒。',
            f'策略 {standard["strategy"]}，已实现虚拟余额 {standard["realized_balance"]:.4f} USDT，累计交易 {standard["trades"]} 笔。',
            '未通过项：' + '、'.join({'window_elapsed':'观察时长不足','coverage':'覆盖率不足','runner_active':'进程未运行',
                'heartbeat_fresh':'采样心跳过期','quote_fresh':'报价不可用','latest_sample_usable':'最新采样不可用',
                'clock_order_valid':'时钟或记录顺序异常'}[k] for k,v in standard['checks'].items() if not v)]
        lines += ['', '错误分类：'] + [f'- {CATEGORY_NAMES.get(k,k)}：{v} 次' for k,v in standard['error_categories'].items()]
        transport = standard['transport']
        lines += ['', f'请求统计覆盖 {standard["transport_recorded_polls"]} 次新版本采样：请求 {transport.get("requests",0)} 次、尝试 {transport.get("attempts",0)} 次、重试恢复 {transport.get("recovered_requests",0)} 次、最终失败 {transport.get("failed_requests",0)} 次。',
                  '失败尝试单独保留，不与失败采样次数相加；旧记录不补造请求统计。']
        lines += ['', '最长观察缺口（北京时间）：', '| 开始 | 结束 | 秒 |', '|---|---|---:|']
        lines += [f'| {local_time(g["start"])} | {local_time(g["end"])} | {g["seconds"]:.1f} |' for g in standard['longest_outages']]
    fq_status = '运行中' if fq['running'] is True else ('已停止' if fq['running'] is False else '未确认')
    candle_status = {'fresh':'有效', 'stale':'过期', 'no_volume':'该分钟无成交量',
                     'not_measured':'尚无记录', 'invalid':'记录无效', 'previous_session':'上一次运行的记录',
                     'session_unconfirmed':'当前容器未确认'}[fq.get('market_data_freshness', 'not_measured')]
    lines += ['', '## Freqtrade 模拟器', f'进程：{fq_status}；心跳：' + ('有效' if fq['heartbeat_fresh'] else '过期或未取得') + '。',
              f'交易 {fq.get("trades", "未知")} 笔，订单 {fq.get("orders", "未知")} 笔；不与本地余额相加。',
              '策略读取的已收盘分钟线：' + candle_status + '。' +
              (f'距收盘 {fq["candle_close_age_seconds"]:.1f} 秒。' if 'candle_close_age_seconds' in fq else ''),
              '模拟器分别计量；分钟线与进程心跳均不计入主账户报价覆盖率。', '',
              '覆盖率只累计相邻有效采样之间的短间隔；断线、休眠、失败和旧报价不补记。',
              '不足一个完整检查窗口时仍显示实际已运行时段的覆盖率，时长检查保持未通过。']
    text = '\n'.join(lines)
    (folder / 'latest.md').write_text(text, encoding='utf-8')
    (folder / 'latest.html').write_text(report_html(lines), encoding='utf-8')
    return payload
