"""Bounded, verified, anonymous GETs to one official public API origin."""
import copy
import json
import math
import time
from collections import Counter
from datetime import timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from runtime import error_category

ORIGIN = 'https://openapi.okx.com'
MAX_BODY = 2 * 1024 * 1024
RETRY_HTTP = {408, 429, 500, 502, 503, 504}


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        raise RuntimeError('Public API redirects are not accepted')


def retry_after(headers, wall_now):
    value = headers.get('Retry-After') if headers else None
    if value is None:
        return None
    try:
        seconds = float(value)
        return seconds if math.isfinite(seconds) and seconds >= 0 else None
    except ValueError:
        try:
            stamp = parsedate_to_datetime(value)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return max(0, stamp.timestamp() - wall_now)
        except (TypeError, ValueError, OverflowError):
            return None


class PublicClient:
    """Single-threaded client. Socket-operation timeouts are bounded, not an OS watchdog."""
    def __init__(self, user_agent='QuantPulse', max_attempts=3, budget=20, timeout=10,
                 opener=None, clock=None, sleep=None, wall_clock=None):
        if not isinstance(max_attempts, int) or not 1 <= max_attempts <= 3:
            raise ValueError('max_attempts must be 1..3')
        if not all(math.isfinite(v) and 0 < v <= 20 for v in (budget, timeout)):
            raise ValueError('Invalid request timeout or retry budget')
        self.open = opener or build_opener(RejectRedirects()).open
        self.clock = clock or time.monotonic
        self.sleep = sleep or time.sleep
        self.wall_clock = wall_clock or time.time
        self.user_agent = user_agent
        self.max_attempts, self.budget, self.timeout = max_attempts, budget, timeout
        self.cooldown_until, self.cooldown_code = 0, None
        self.stats = dict(process_started_at=int(self.wall_clock() * 1000), origin=ORIGIN,
                          requests=0, attempts=0, recovered_requests=0, failed_requests=0,
                          failures_by_category={}, last_request=None)

    def snapshot(self):
        result = copy.deepcopy(self.stats)
        result['cooldown_seconds'] = max(0, self.cooldown_until - self.clock())
        return result

    def get(self, section, endpoint, **params):
        if section not in ('market', 'public') or '/' in endpoint or '?' in endpoint:
            raise ValueError('Only public market endpoint names are supported')
        started = self.clock()
        deadline = started + self.budget
        self.stats['requests'] += 1
        trace = dict(endpoint=section + '/' + endpoint, attempts=0, success=False,
                     attempt_failures=[], elapsed_seconds=0)
        failure = RuntimeError('Public API retry budget exhausted')
        try:
            cooldown = self.cooldown_until - self.clock()
            if cooldown > 0:
                failure = RuntimeError(f'OKX HTTP {self.cooldown_code}: Retry-After cooldown active')
                if cooldown >= deadline - self.clock():
                    raise failure
                self.sleep(cooldown)
            for attempt in range(1, self.max_attempts + 1):
                remaining = deadline - self.clock()
                if remaining <= 0:
                    break
                trace['attempts'] += 1
                self.stats['attempts'] += 1
                delay = .5 * 2 ** (attempt - 1)
                retry = False
                url = ORIGIN + '/api/v5/' + section + '/' + endpoint + '?' + urlencode(params)
                try:
                    request = Request(url, headers={'User-Agent': self.user_agent}, method='GET')
                    # Default HTTPS verification is retained. No custom CA or insecure context.
                    with self.open(request, timeout=min(self.timeout, remaining)) as response:
                        body = response.read(MAX_BODY + 1)
                    if len(body) > MAX_BODY:
                        raise RuntimeError('Public API response exceeds size limit')
                    result = json.loads(body)
                    if not isinstance(result, dict) or result.get('code') != '0' or not isinstance(result.get('data'), list):
                        raise RuntimeError('Invalid public API response')
                    trace['success'] = True
                    if attempt > 1:
                        self.stats['recovered_requests'] += 1
                    return result['data']
                except HTTPError as error:
                    failure = RuntimeError(f'OKX HTTP {error.code}: public market access unavailable')
                    category = error_category(failure)
                    retry = error.code in RETRY_HTTP
                    after = retry_after(error.headers, self.wall_clock()) if retry else None
                    if after is not None:
                        delay = max(delay, after)
                        self.cooldown_until = max(self.cooldown_until, self.clock() + after)
                        self.cooldown_code = error.code
                    error.close()
                except (URLError, OSError, HTTPException) as error:
                    failure = RuntimeError(str(error))
                    category = error_category(error)
                    retry = True
                except (RuntimeError, ValueError, UnicodeError) as error:
                    failure = RuntimeError(str(error))
                    category = error_category(error)
                trace['attempt_failures'].append(dict(attempt=attempt, category=category))
                counts = self.stats['failures_by_category']
                counts[category] = counts.get(category, 0) + 1
                if not retry or attempt == self.max_attempts or delay >= deadline - self.clock():
                    break
                self.sleep(delay)
            raise failure
        except RuntimeError:
            self.stats['failed_requests'] += 1
            raise
        finally:
            trace['elapsed_seconds'] = round(self.clock() - started, 4)
            self.stats['last_request'] = trace


def counter_delta(before, after):
    result = {key: after[key] - before[key] for key in ('requests','attempts','recovered_requests','failed_requests')}
    result['failures_by_category'] = dict(Counter(after['failures_by_category']) - Counter(before['failures_by_category']))
    return result
