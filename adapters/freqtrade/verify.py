"""Run in the official Freqtrade image, with --network none for offline checks."""
import json
import logging
import tempfile
from copy import deepcopy
from pathlib import Path

import freqtrade
import pandas as pd
from freqtrade.configuration.config_validation import validate_config_consistency
from freqtrade.enums import RunMode
from freqtrade.exceptions import OperationalException
from freqtrade.resolvers import StrategyResolver


def main():
    logging.disable(logging.CRITICAL)
    folder = Path(__file__).resolve().parent
    config = json.loads((folder / 'config.cash.json').read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory() as directory:
        config.update(user_data_dir=Path(directory), strategy_path=str(folder), runmode=RunMode.DRY_RUN)
        strategy = StrategyResolver.load_strategy(config)
        validate_config_consistency(config)
        strategy.bot_start()
        frame = pd.DataFrame(dict(date=pd.date_range('2025-01-01', periods=100, freq='min', tz='UTC'),
                                  open=[100., 200., 50., 150.] * 25,
                                  high=[201.] * 100, low=[49.] * 100,
                                  close=[200., 50., 150., 100.] * 25, volume=[10.] * 100))
        metadata = {'pair': 'NVDA/USDT:USDT'}
        analyzed = strategy.populate_indicators(frame, metadata)
        snapshot = Path(directory) / 'quantpulse-candle.json'
        seen = json.loads(snapshot.read_text(encoding='utf-8'))
        assert seen['pair'] == metadata['pair'] and seen['timeframe'] == '1m'
        assert seen['open_ms'] == int(frame.iloc[-1]['date'].timestamp() * 1000)
        assert seen['close'] == frame.iloc[-1]['close'] and seen['volume'] == 10
        strategy.populate_indicators(frame.iloc[:0], metadata)
        assert json.loads(snapshot.read_text(encoding='utf-8'))['error'] == 'invalid_candle'
        snapshot.unlink()
        strategy.populate_indicators(frame, {'pair': 'OTHER'})
        assert not snapshot.exists()
        strategy.config['runmode'] = RunMode.BACKTEST
        strategy.populate_indicators(frame, metadata)
        assert not snapshot.exists()
        strategy.config['runmode'] = RunMode.DRY_RUN
        analyzed = strategy.populate_entry_trend(analyzed, metadata)
        analyzed = strategy.populate_exit_trend(analyzed, metadata)
        assert len(analyzed) == 100
        assert (analyzed[['enter_long', 'enter_short', 'exit_long', 'exit_short']] == 0).all().all()
        assert strategy.confirm_trade_entry() is False
        live = deepcopy(config)
        live['dry_run'] = False
        try:
            strategy.__class__(live).bot_start()
        except OperationalException:
            pass
        else:
            raise AssertionError('Live mode was accepted')
    print(json.dumps(dict(freqtrade_version=freqtrade.__version__, strategy='QuantPulseCash',
        schema_valid=True, candles_checked=100, entries=0, live_mode_rejected=True,
        strategy_candle_snapshot_checked=True,
        target_contract_compatibility='requires_separate_public_market_probe')))


if __name__ == '__main__':
    main()
