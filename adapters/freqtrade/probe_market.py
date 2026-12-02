"""Check Freqtrade's public market mapping without all-market leverage tiers."""
import json
import logging
from pathlib import Path

import freqtrade
from freqtrade.configuration.config_validation import validate_config_consistency
from freqtrade.enums import RunMode
from freqtrade.resolvers import ExchangeResolver, StrategyResolver


def main():
    logging.disable(logging.CRITICAL)
    folder = Path(__file__).resolve().parent
    config = json.loads((folder / 'config.cash.json').read_text(encoding='utf-8'))
    config.update(user_data_dir=Path('/freqtrade/user_data'), strategy_path=str(folder), runmode=RunMode.DRY_RUN)
    StrategyResolver.load_strategy(config)
    validate_config_consistency(config)
    result = dict(freqtrade_version=freqtrade.__version__, pair='NVDA/USDT:USDT',
                  leverage_tiers_checked=False, trading_loop_verified=False,
                  live_approved=False, market_status='blocked_or_unverified')
    exchange = None
    try:
        exchange = ExchangeResolver.load_exchange(config, validate=True, load_leverage_tiers=False)
        market = exchange.markets.get(result['pair'])
        supported = bool(market and market.get('active') and market.get('swap')
                         and market.get('linear') and market.get('settle') == 'USDT')
        result['market_status'] = 'available' if supported else 'not_found_or_unsupported'
        if market:
            result['market'] = {key: market.get(key) for key in
                                ('id', 'symbol', 'active', 'swap', 'linear', 'settle',
                                 'contractSize', 'precision', 'limits')}
    except Exception as error:
        result['error'] = type(error).__name__ + ': ' + str(error)
    finally:
        if exchange is not None:
            exchange.close()
    print(json.dumps(result))
    return 0 if result['market_status'] == 'available' else 2


if __name__ == '__main__':
    raise SystemExit(main())
