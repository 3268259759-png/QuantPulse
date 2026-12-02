import io
import json
import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import lab
import quantpulse
from public_client import MAX_BODY, ORIGIN, PublicClient, RejectRedirects, counter_delta, retry_after


class Clock:
    def __init__(self):
        self.value, self.delays = 0, []

    def now(self):
        return self.value

    def sleep(self, delay):
        self.delays.append(delay)
        self.value += delay


def response(data=None):
    return io.BytesIO(json.dumps(dict(code='0', data=data or [])).encode())


def tls_error():
    return URLError(ssl.SSLCertVerificationError(1, 'CERTIFICATE_VERIFY_FAILED'))


class TestPublicClient(unittest.TestCase):
    def client(self, opener, **options):
        self.clock = Clock()
        return PublicClient(opener=opener, clock=self.clock.now, sleep=self.clock.sleep,
                            wall_clock=lambda: 0, **options)

    def test_tls_recovery_keeps_same_origin_and_records_every_failure(self):
        opener = Mock(side_effect=[tls_error(), tls_error(), response([{'price':100}])])
        client = self.client(opener)
        self.assertEqual(client.get('market','ticker',instId='NVDA-USDT-SWAP'), [{'price':100}])
        for call in opener.call_args_list:
            self.assertTrue(call.args[0].full_url.startswith(ORIGIN+'/api/v5/market/ticker?'))
            self.assertEqual(call.args[0].get_method(),'GET')
            self.assertNotIn('context',call.kwargs)
        stats = client.snapshot()
        self.assertEqual(stats['attempts'],3)
        self.assertEqual(stats['recovered_requests'],1)
        self.assertEqual(stats['failures_by_category']['tls_verification'],2)
        self.assertEqual(self.clock.delays,[.5,1])

    def test_invalid_tls_never_becomes_valid_data(self):
        opener = Mock(side_effect=tls_error())
        client = self.client(opener)
        with self.assertRaises(RuntimeError):
            client.get('market','ticker')
        self.assertEqual(opener.call_count,3)
        self.assertEqual(client.snapshot()['failed_requests'],1)

    def test_forbidden_is_not_retried(self):
        opener = Mock(side_effect=HTTPError(ORIGIN,403,'Forbidden',{},None))
        client = self.client(opener)
        with self.assertRaisesRegex(RuntimeError,'HTTP 403'):
            client.get('market','ticker')
        self.assertEqual(opener.call_count,1)
        self.assertEqual(self.clock.delays,[])

    def test_rate_limit_waits_and_long_cooldown_survives_next_call(self):
        opener = Mock(side_effect=[HTTPError(ORIGIN,429,'Rate limit',{'Retry-After':'2'},None),response()])
        client = self.client(opener)
        client.get('market','ticker')
        self.assertEqual(self.clock.delays,[2])
        opener = Mock(side_effect=[HTTPError(ORIGIN,429,'Rate limit',{'Retry-After':'60'},None),response()])
        client = self.client(opener)
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError,'HTTP 429'):
                client.get('market','ticker')
        self.assertEqual(opener.call_count,1)
        self.clock.value=60
        client.get('market','ticker')
        self.assertEqual(opener.call_count,2)

    def test_server_error_is_retried(self):
        client = self.client(Mock(side_effect=[HTTPError(ORIGIN,503,'Unavailable',{},None),response()]))
        client.get('market','ticker')
        self.assertEqual(client.snapshot()['recovered_requests'],1)
        self.assertEqual(client.snapshot()['failures_by_category'],{'server_error':1})

    def test_retry_budget_stops_later_attempts_and_caps_socket_timeout(self):
        timeouts=[]
        def timeout(request, **kwargs):
            timeouts.append(kwargs['timeout'])
            self.clock.value+=kwargs['timeout']
            raise TimeoutError('timed out')
        client = self.client(timeout)
        with self.assertRaises(RuntimeError):
            client.get('market','ticker')
        self.assertEqual(timeouts,[10,9.5])
        self.assertEqual(client.snapshot()['last_request']['elapsed_seconds'],20)

    def test_invalid_envelopes_and_oversized_body_are_not_retried(self):
        for body in [b'not json',b'{"code":"50011","data":[]}',b'[]',b'{"code":"0","data":"wrong"}',b'x'*(MAX_BODY+1)]:
            opener=Mock(return_value=io.BytesIO(body))
            client=self.client(opener)
            with self.assertRaises(RuntimeError):
                client.get('public','instruments')
            self.assertEqual(opener.call_count,1)

    def test_metrics_delta_and_snapshot_isolation(self):
        client=self.client(Mock(side_effect=[tls_error(),response()]))
        before=client.snapshot()
        client.get('market','ticker')
        after=client.snapshot()
        delta=counter_delta(before,after)
        self.assertEqual(delta['attempts'],2)
        self.assertEqual(delta['recovered_requests'],1)
        after['last_request']['attempt_failures'].clear()
        self.assertEqual(len(client.snapshot()['last_request']['attempt_failures']),1)

    def test_redirects_and_non_public_sections_are_rejected(self):
        with self.assertRaises(RuntimeError):
            RejectRedirects().redirect_request(None,None,302,'Found',{},'https://other.example/data')
        client=self.client(Mock())
        with self.assertRaises(ValueError):
            client.get('trade','order')
        with self.assertRaises(ValueError):
            PublicClient(max_attempts=4)

    def test_retry_after_date_and_invalid_values(self):
        self.assertEqual(retry_after({'Retry-After':'Thu, 01 Jan 1970 00:01:00 GMT'},0),60)
        for value in ('nan','-1','invalid'):
            self.assertIsNone(retry_after({'Retry-After':value},0))

    def test_recovered_attempt_is_persisted_without_counting_failed_poll(self):
        now=int(time.time()*1000)
        rows=quantpulse.demo(100)
        offset=(now//60000-100)*60000-rows[0]['ts']
        raw=[[str(r['ts']+offset),str(r['open']),str(r['high']),str(r['low']),str(r['close']),str(r['volume']),'0','0','1'] for r in reversed(rows)]
        ticker=dict(ts=str(now),bidPx='100',askPx='100.01')
        client=self.client(Mock(side_effect=[tls_error(),response(raw),response([ticker])]))
        with tempfile.TemporaryDirectory() as directory, patch('lab.PUBLIC_CLIENT',client):
            lab.paper(lab.Settings(),directory,5,True)
            with lab.connect(Path(directory)/'paper.sqlite') as db:
                state=json.loads(db.execute('SELECT body FROM state').fetchone()[0])
                decision=json.loads(db.execute('SELECT body FROM decisions').fetchone()[0])
            self.assertEqual(state['errors'],0)
            self.assertEqual(state['equity'],50)
            self.assertTrue(decision['usable'])
            self.assertEqual(decision['transport']['attempts'],3)
            self.assertEqual(decision['transport']['failures_by_category'],{'tls_verification':1})


if __name__ == '__main__':
    unittest.main()
