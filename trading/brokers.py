# trading/brokers.py

from kiteconnect import KiteConnect
from dhanhq import DhanContext, dhanhq
import logging
import json

logger = logging.getLogger(__name__)

class Broker:
    """
    A base class for all broker integrations. It defines the standard
    interface that the trading engine will use to interact with any broker.
    """
    def place_order(self, **kwargs):
        raise NotImplementedError

    def get_ltp(self, **kwargs):
        raise NotImplementedError
    
    def instruments(self, exchange=None):
        raise NotImplementedError

    def quote(self, *args, **kwargs):
        raise NotImplementedError


class KiteBroker(Broker):
    """The implementation for Zerodha Kite Connect."""
    def __init__(self, account):
        self.kite = KiteConnect(api_key=account.api_key)
        self.kite.set_access_token(account.access_token)

    def place_order(self, **kwargs):
        return self.kite.place_order(**kwargs)

    def get_ltp(self, **kwargs):
        return self.kite.ltp(kwargs.get('instrument'))

    def instruments(self, exchange=None):
        return self.kite.instruments(exchange)
    
    def quote(self, *args, **kwargs):
        return self.kite.quote(*args, **kwargs)


class DhanBroker(Broker):
    """The implementation for Dhan HQ API."""
    def __init__(self, account):
        dhan_context = DhanContext(account.dhan_client_id, account.access_token)
        self.dhan = dhanhq(dhan_context)
        
        try:
            with open('dhan_instruments.json', 'r') as f:
                self.instrument_list = json.load(f)
        except FileNotFoundError:
            logger.warning("Dhan instrument list not found. Fetching live. This should only happen once.")
            self.instrument_list = self.instruments()

    def get_security_id(self, symbol):
        """A fast, in-memory search for a symbol's security ID."""
        for instrument in self.instrument_list:
            if instrument['SEM_SM_SYMBOL'] == symbol:
                return instrument['SEM_INSTRUMENT_ID']
        return None

    def place_order(self, **kwargs):
        security_id = self.get_security_id(kwargs['tradingsymbol'])
        if not security_id:
            raise ValueError(f"Could not find security ID for symbol: {kwargs['tradingsymbol']}")

        product_map = {
            'MIS': self.dhan.INTRA,
            'NRML': self.dhan.NORMAL,
            'CNC': self.dhan.CNC,
        }

        exchange_map = {
            'NSE': self.dhan.NSE,
            'NFO': self.dhan.NSE_FNO,
            'BSE': self.dhan.BSE,
        }

        order_params = {
            "security_id": security_id,
            "exchange_segment": exchange_map[kwargs['exchange']],
            "transaction_type": kwargs['transaction_type'],
            "quantity": kwargs['quantity'],
            "order_type": kwargs['order_type'],
            "product_type": product_map[kwargs['product']],
            "price": kwargs.get('price', 0)
        }
        return self.dhan.place_order(**order_params)

    def get_ltp(self, **kwargs):
        """Fetch the Last Traded Price (LTP) for a given instrument."""
        instrument = kwargs.get('instrument')
        if not instrument:
            raise ValueError("Instrument is required to fetch LTP")
        
        exchange, symbol = instrument.split(':')
        security_id = self.get_security_id(symbol)
        if not security_id:
            raise ValueError(f"Could not find security ID for instrument: {instrument}")

        try:
            # --- FIX: Use the correct get_quotes method ---
            quote_data = self.dhan.get_quotes(security_id)
            if quote_data and quote_data['status'] == 'success':
                return {instrument: {'last_price': quote_data['data']['ltp']}}
            else:
                logger.error(f"No LTP data returned for instrument: {instrument}")
                return {instrument: {'last_price': 0}}
        except Exception as e:
            logger.error(f"Failed to fetch LTP for {instrument}: {e}")
            raise

    def instruments(self, exchange=None):
        """Fetches the instrument list and caches it if needed."""
        try:
            instrument_list = self.dhan.fetch_security_list("compact")
            with open('dhan_instruments.json', 'w') as f:
                json.dump(instrument_list, f)
            return instrument_list
        except Exception as e:
            logger.error(f"Failed to fetch Dhan instrument list: {e}")
            return []
    
    def quote(self, *args, **kwargs):
        """Fetch detailed market quote for one or more instruments."""
        instruments = args if args else kwargs.get('instruments', [])
        if not instruments:
            raise ValueError("At least one instrument is required to fetch quotes")

        if isinstance(instruments, str):
            instruments = [instruments]

        result = {}
        for instrument in instruments:
            exchange, symbol = instrument.split(':')
            security_id = self.get_security_id(symbol)
            if not security_id:
                logger.warning(f"Could not find security ID for instrument: {instrument}")
                result[instrument] = {}
                continue

            try:
                # --- FIX: Use the correct get_quotes method ---
                quote_data = self.dhan.get_quotes(security_id)
                if quote_data and quote_data['status'] == 'success':
                    data = quote_data['data']
                    result[instrument] = {
                        'last_price': data.get('ltp', 0),
                        'ohlc': {
                            'open': data.get('open_price', 0),
                            'high': data.get('high_price', 0),
                            'low': data.get('low_price', 0),
                            'close': data.get('close_price', 0)
                        },
                        'volume': data.get('volume', 0),
                    }
                else:
                    logger.warning(f"No quote data returned for instrument: {instrument}")
                    result[instrument] = {}
            except Exception as e:
                logger.error(f"Failed to fetch quote for {instrument}: {e}")
                result[instrument] = {}

        return result
