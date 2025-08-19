# trading/brokers.py

from kiteconnect import KiteConnect
from dhanhq import dhanhq # <-- MODIFIED: Simplified import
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
        
    def order_history(self, order_id):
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
        
    def order_history(self, order_id):
        return self.kite.order_history(order_id)


class DhanBroker(Broker):
    """The implementation for Dhan HQ API."""
    def __init__(self, account):
        # --- MODIFIED: Use the new, simplified initialization ---
        self.dhan = dhanhq(account.dhan_client_id, account.access_token)
        
        try:
            with open('dhan_instruments.json', 'r') as f:
                self.instrument_list = json.load(f)
        except FileNotFoundError:
            logger.warning("Dhan instrument list not found. Fetching live.")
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

        product_map = {'MIS': self.dhan.INTRA, 'NRML': self.dhan.NORMAL, 'CNC': self.dhan.CNC}
        exchange_map = {'NSE': self.dhan.NSE, 'NFO': self.dhan.NSE_FNO, 'BSE': self.dhan.BSE}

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
            # --- MODIFIED: Use the new ohlc_data method ---
            quote_data = self.dhan.ohlc_data(securities={f"{exchange}_EQ": [security_id]})
            if quote_data and quote_data['status'] == 'success':
                # The structure of the response needs to be parsed correctly
                ltp = quote_data['data'][f"{exchange}_EQ"][str(security_id)]['ltp']
                return {instrument: {'last_price': ltp}}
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
        securities_to_fetch = {}
        for instrument in instruments:
            exchange, symbol = instrument.split(':')
            security_id = self.get_security_id(symbol)
            if security_id:
                key = f"{exchange}_EQ"
                if key not in securities_to_fetch:
                    securities_to_fetch[key] = []
                securities_to_fetch[key].append(security_id)
        
        try:
            # --- MODIFIED: Use the new ohlc_data method for batch quotes ---
            quote_data = self.dhan.ohlc_data(securities=securities_to_fetch)
            if quote_data and quote_data['status'] == 'success':
                for key, security_data in quote_data['data'].items():
                    for sec_id, data in security_data.items():
                        # Find the original instrument string
                        original_instrument = next((inst for inst in instruments if self.get_security_id(inst.split(':')[-1]) == int(sec_id)), None)
                        if original_instrument:
                            result[original_instrument] = {
                                'last_price': data.get('ltp', 0),
                                'ohlc': {
                                    'open': data.get('open_price', 0),
                                    'high': data.get('high_price', 0),
                                    'low': data.get('low_price', 0),
                                    'close': data.get('close_price', 0)
                                },
                            }
            return result
        except Exception as e:
            logger.error(f"Failed to fetch quote: {e}")
            return {}
            
    def order_history(self, order_id):
        """
        NEW: Fetches the trade book for a specific order to reconcile trades.
        """
        try:
            trade_book = self.dhan.get_trade_book(order_id)
            if trade_book and trade_book['status'] == 'success' and trade_book['data']:
                # The trade book can have multiple entries for a single order (if partially filled)
                # We'll create a summary that looks like Kite's order_history
                last_trade = trade_book['data'][-1]
                return [{
                    'status': 'COMPLETE', # Assuming if it's in the trade book, it's complete
                    'average_price': last_trade['trade_price'],
                }]
            return []
        except Exception as e:
            logger.error(f"Failed to fetch trade book for order {order_id}: {e}")
            return []
