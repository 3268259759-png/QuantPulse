"""Cash observation adapter; no entries are permitted in any mode."""
import json
import logging
import time
from pathlib import Path

from pandas import DataFrame
from freqtrade.enums import RunMode
from freqtrade.exceptions import OperationalException
from freqtrade.strategy import IStrategy


class QuantPulseCash(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = '1m'
    startup_candle_count = 31
    can_short = False
    process_only_new_candles = True
    minimal_roi = {'0': .02}
    stoploss = -.01

    def bot_start(self, **kwargs):
        if self.config.get('dry_run') is not True:
            raise OperationalException('QuantPulseCash supports dry-run observation only')

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        if (self.config.get('runmode') == RunMode.DRY_RUN and self.config.get('dry_run') is True
                and metadata.get('pair') == 'NVDA/USDT:USDT' and self.timeframe == '1m'):
            record = dict(pair=metadata['pair'], timeframe=self.timeframe,
                          observed_at_ms=time.time_ns() // 1_000_000)
            try:
                last = dataframe.iloc[-1]
                stamp = last['date']
                if stamp.tzinfo is None:
                    raise ValueError('Candle has no timezone')
                record.update(open_ms=int(stamp.timestamp() * 1000), close=float(last['close']),
                              volume=float(last['volume']))
                body = json.dumps(record, allow_nan=False)
            except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
                body = json.dumps(dict(pair=metadata['pair'], timeframe=self.timeframe,
                                       observed_at_ms=record['observed_at_ms'], error='invalid_candle'))
            path = Path(self.config['user_data_dir']) / 'quantpulse-candle.json'
            try:
                tmp = path.with_suffix('.tmp')
                tmp.write_text(body, encoding='utf-8')
                tmp.replace(path)
            except OSError as error:
                logging.getLogger(__name__).warning('Cannot write candle observation: %s', error)
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe['enter_long'] = 0
        dataframe['enter_short'] = 0
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe['exit_long'] = 0
        dataframe['exit_short'] = 0
        return dataframe

    def confirm_trade_entry(self, **kwargs) -> bool:
        return False
