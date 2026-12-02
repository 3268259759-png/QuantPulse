"""Cash observation adapter; no entries are permitted in any mode."""
from pandas import DataFrame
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
