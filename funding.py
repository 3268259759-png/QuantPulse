"""Resumable public settled-rate archive; settlement marks are separate inputs."""
import json
import time
from pathlib import Path

from accounting import number
from quantpulse import save_json
from runtime import single_instance


def archive_rates(api, instrument, start, end, folder):
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end:
        raise ValueError('Invalid funding time range')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'funding-rates.json'
    with single_instance(folder):
        state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(
            instrument=instrument, source='exchange', coverage_start=start, coverage_end=end,
            endpoint='/api/v5/public/funding-rate-history', after=end + 1, rates=[],
            complete=False, error=None, started_at=int(time.time() * 1000))
        if (state.get('source') != 'exchange' or state.get('endpoint') != '/api/v5/public/funding-rate-history'
                or (state['instrument'], state['coverage_start'], state['coverage_end']) != (instrument, start, end)):
            raise ValueError('Funding archive range/instrument changed: use a new output folder')
        rates = {row['ts']: row for row in state['rates']}
        state['error'] = None
        state['mark_prices_included'] = False
        state['ready_for_fee_reconstruction'] = False
        try:
            while not state['complete']:
                page = api('public', 'funding-rate-history', instId=instrument,
                           after=state['after'], limit=400)
                if not page:
                    raise ValueError('Funding history ended before requested start; coverage unverified')
                page_times = [int(row['fundingTime']) for row in page]
                oldest = min(page_times)
                if oldest >= state['after']:
                    raise ValueError('Funding pagination did not advance')
                batch = {}
                for row, ts in zip(page, page_times):
                    if row['instId'] != instrument:
                        raise ValueError('Funding response instrument mismatch')
                    if start <= ts <= end:
                        # fundingRate is a forecast; require the separately reported actual rate.
                        rate = str(number(row['realizedRate'], 'realizedRate', positive=False))
                        record = dict(ts=ts, realized_rate=rate)
                        if (ts in rates and rates[ts] != record) or (ts in batch and batch[ts] != record):
                            raise ValueError('Conflicting duplicate funding settlement')
                        batch[ts] = record
                rates.update(batch)
                state['rates'] = sorted(rates.values(), key=lambda row: row['ts'])
                state['after'] = oldest
                state['complete'] = oldest <= start
                state['updated_at'] = int(time.time() * 1000)
                save_json(path, state)
                if not state['complete']:
                    time.sleep(.25)
        except (OSError, ValueError, RuntimeError, KeyError, IndexError) as error:
            state['error'] = str(error)
            state['updated_at'] = int(time.time() * 1000)
            save_json(path, state)
    return state


def build_ledger(api, archive, folder):
    """Reconstruct nominal settlements with confirmed minute mark-candle opens."""
    if not archive['complete'] or archive['error']:
        raise ValueError('Complete settled-rate archive required before fetching marks')
    folder = Path(folder)
    checkpoint = folder / 'funding-marks.json'
    with single_instance(folder):
        ledger = json.loads(checkpoint.read_text(encoding='utf-8')) if checkpoint.exists() else dict(
            instrument=archive['instrument'], source='exchange', coverage_start=archive['coverage_start'],
            coverage_end=archive['coverage_end'], events=[], complete=False, error=None,
            mark_price_model='confirmed_1m_mark_candle_open_at_nominal_settlement')
        if (ledger['instrument'], ledger['coverage_start'], ledger['coverage_end']) != (
                archive['instrument'], archive['coverage_start'], archive['coverage_end']):
            raise ValueError('Mark archive range/instrument changed')
        events = {e['ts']: e for e in ledger['events']}
        ledger['error'] = None
        ledger['complete'] = False
        try:
            for rate in archive['rates']:
                ts = rate['ts']
                if ts in events:
                    if events[ts]['realized_rate'] != rate['realized_rate']:
                        raise ValueError('Saved settled rate changed')
                    continue
                if ts % 60000:
                    raise ValueError('Nominal settlement is not minute-aligned')
                page = api('market', 'history-mark-price-candles', instId=archive['instrument'],
                           bar='1m', after=ts + 60000, limit=2)
                matches = [row for row in page if int(row[0]) == ts and len(row) >= 6 and row[5] == '1']
                if len(matches) != 1:
                    raise ValueError('Missing confirmed mark candle at funding settlement')
                mark = str(number(matches[0][1], 'mark candle open'))
                events[ts] = dict(ts=ts, realized_rate=rate['realized_rate'], mark_price=mark)
                ledger['events'] = sorted(events.values(), key=lambda e: e['ts'])
                save_json(checkpoint, ledger)
                time.sleep(.25)
            ledger['complete'] = True
        except (OSError, ValueError, RuntimeError, KeyError, IndexError) as error:
            ledger['error'] = str(error)
        ledger['updated_at'] = int(time.time() * 1000)
        save_json(checkpoint, ledger)
        output = folder / 'funding-ledger.json'
        if ledger['complete'] and not ledger['error']:
            save_json(output, ledger)
    return ledger
