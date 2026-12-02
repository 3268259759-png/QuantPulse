"""Process lifetime locks and conservative observation coverage (standard library)."""
import os
import math
from contextlib import contextmanager
from pathlib import Path


def error_category(error):
    message = str(error or '').lower()
    if not message:
        return None
    for needles, category in [
        (('certificate_verify_failed', 'certificate verify failed'), 'tls_verification'),
        (('http 403', 'http error 403'), 'http_forbidden'),
        (('http 429', 'http error 429'), 'rate_limit'),
        (('http 500', 'http 502', 'http 503', 'http 504', 'http error 500', 'http error 502', 'http error 503', 'http error 504'), 'server_error'),
        (('timed out', 'timeout'), 'timeout'),
        (('stale or invalid quote',), 'invalid_quote'),
        (('missing minutes', 'candle timestamp', 'ohlcv'), 'invalid_candles'),
        (('offline', 'connection', 'urlopen error'), 'transport')]:
        if any(needle in message for needle in needles):
            return category
    return 'other'


def data_health(state, now):
    quote = state.get('quote')
    age = (now - quote['ts']) / 1000 if quote else None
    fresh = age is not None and math.isfinite(age) and -30 <= age <= 30
    status = 'fresh' if fresh else ('stale' if quote else 'absent')
    if state.get('last_error'):
        status = 'data_error'
    elif state.get('last_action') == 'missing_or_stale_candles':
        status = 'insufficient_candles'
    return dict(status=status, quote_fresh=fresh, quote_age_seconds=age,
                error_category=error_category(state.get('last_error')))


@contextmanager
def single_instance(folder):
    """Kernel releases this lock even after a crash; keep the lock inode in place."""
    path = Path(folder) / 'paper.lock'
    with path.open('a+b') as handle:
        if path.stat().st_size == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError('Paper process already running in this output folder') from error
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def observe(state, now, poll, usable):
    """Only adjacent usable samples within 3 polls (minimum 30s) cover time."""
    monitor = state.setdefault('monitor', dict(started_at=now, last_attempt=None,
                                               last_usable=None, days={}))
    from quantpulse import day
    daily = monitor['days'].setdefault(day(now), dict(attempts=0, usable=0, observed_ms=0))
    daily['attempts'] += 1
    daily['usable'] += int(usable)
    previous = monitor['last_usable']
    if usable and previous is not None and 0 < now - previous <= max(30000, poll * 3000):
        cursor = previous
        while cursor < now:
            boundary = (cursor // 86400000 + 1) * 86400000
            end = min(now, boundary)
            bucket = monitor['days'].setdefault(day(cursor), dict(attempts=0, usable=0, observed_ms=0))
            bucket['observed_ms'] += end - cursor
            cursor = end
    monitor['last_attempt'] = now
    monitor['last_usable'] = now if usable else None
    monitor['poll_seconds'] = poll


def coverage(state, now):
    monitor = state.get('monitor')
    if not monitor:
        return dict(elapsed_seconds=0, observed_seconds=0, observation_coverage_pct=0)
    elapsed = max(0, now - monitor['started_at']) / 1000
    observed = sum(bucket['observed_ms'] for bucket in monitor['days'].values()) / 1000
    return dict(elapsed_seconds=elapsed, observed_seconds=observed,
                observation_coverage_pct=round(min(100, observed / elapsed * 100), 2) if elapsed else 0)
