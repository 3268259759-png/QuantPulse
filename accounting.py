"""Explicit linear-contract sizing and long-position funding reconstruction."""
import math
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR


def number(value, name, positive=True):
    try:
        result = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError('Invalid ' + name) from error
    if not result.is_finite() or (positive and result <= 0):
        raise ValueError('Invalid ' + name)
    return result


def contract_spec(raw, instrument):
    base = instrument.split('-')[0]
    if (raw.get('instId') != instrument or raw.get('instType') != 'SWAP'
            or raw.get('ctType') != 'linear' or raw.get('settleCcy') != 'USDT'
            or raw.get('ctValCcy') != base or raw.get('ctMult', '') not in ('', '1')):
        raise ValueError('Only matching base-denominated linear USDT swaps are supported')
    spec = {key: raw[key] for key in ('instId', 'instType', 'ctType', 'settleCcy', 'ctValCcy')}
    for key in ('ctVal', 'minSz', 'lotSz', 'tickSz'):
        spec[key] = str(number(raw[key], key))
    if raw.get('maxMktSz'):
        spec['maxMktSz'] = str(number(raw['maxMktSz'], 'maxMktSz'))
    return spec


def execution_price(raw_price, slippage, spec, buying):
    price = number(raw_price, 'price')
    slip = number(slippage, 'slippage', positive=False)
    if not 0 <= slip < 1:
        raise ValueError('Invalid slippage')
    price *= 1 + slip if buying else 1 - slip
    if spec:
        tick = number(spec['tickSz'], 'tickSz')
        rounding = ROUND_CEILING if buying else ROUND_FLOOR
        price = (price / tick).to_integral_value(rounding=rounding) * tick
    if price <= 0 or not math.isfinite(float(price)) or float(price) == 0:
        raise ValueError('Rounded execution price is not positive')
    return float(price)


def size_order(spec, price, budget):
    price = number(price, 'price')
    budget = number(budget, 'budget')
    lot = number(spec['lotSz'], 'lotSz')
    value = number(spec['ctVal'], 'ctVal')
    contracts = (budget / (price * value) / lot).to_integral_value(rounding=ROUND_FLOOR) * lot
    if spec.get('maxMktSz'):
        maximum = number(spec['maxMktSz'], 'maxMktSz')
        contracts = min(contracts, (maximum / lot).to_integral_value(rounding=ROUND_FLOOR) * lot)
    if contracts < number(spec['minSz'], 'minSz') or contracts <= 0:
        return None
    return dict(contracts=str(contracts), base_quantity=float(contracts * value),
                notional=float(contracts * value * price))


def funding_ledger(raw, instrument, source):
    """Validate supplied settlement observations, never replace a missing rate with zero."""
    if raw.get('instrument') != instrument or raw.get('source') != source:
        raise ValueError('Funding ledger instrument/source does not match candles')
    if not isinstance(raw.get('events'), list):
        raise ValueError('Settlement events with mark prices required; a rate-only archive is insufficient')
    if raw.get('complete') is False or raw.get('error'):
        raise ValueError('Incomplete or failed settlement dataset')
    start, end = raw['coverage_start'], raw['coverage_end']
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end:
        raise ValueError('Invalid declared funding coverage')
    events = []
    previous = None
    for event in raw['events']:
        ts = event['ts']
        if (not isinstance(ts, int) or not start <= ts <= end
                or (previous is not None and ts <= previous)):
            raise ValueError('Funding settlements must be sorted, unique and inside coverage')
        # realized_rate and settlement mark are required; predicted rates are not accepted.
        rate = float(number(event['realized_rate'], 'realized_rate', positive=False))
        mark = float(number(event['mark_price'], 'mark_price'))
        if not math.isfinite(rate) or not math.isfinite(mark):
            raise ValueError('Non-finite funding values')
        events.append(dict(ts=ts, realized_rate=rate, mark_price=mark))
        previous = ts
    return dict(instrument=instrument, source=source, coverage_start=start,
                coverage_end=end, events=events, coverage_status='declared_by_input',
                mark_price_model=raw.get('mark_price_model', 'declared_settlement_mark'))


def settlement_cost(event, quantity):
    return (number(quantity, 'quantity') * number(event['mark_price'], 'mark_price')
            * number(event['realized_rate'], 'realized_rate', positive=False))


def funding_charge(ledger, entry_ts, exit_ts, quantity):
    if not ledger['coverage_start'] <= entry_ts <= exit_ts <= ledger['coverage_end']:
        raise ValueError('Trade lies outside declared funding coverage')
    qty = number(quantity, 'quantity')
    events = [e for e in ledger['events'] if entry_ts < e['ts'] <= exit_ts]
    charge = sum((settlement_cost(e, qty) for e in events), Decimal(0))
    return float(charge)
