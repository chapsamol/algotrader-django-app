# trading/brokers.py

from kiteconnect import KiteConnect
from dhanhq import dhanhq
import logging
import json
# REMOVED: No longer need to import from utils at the top level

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
        self.dhan = dhanhq(account.dhan_client_id, account.access_token)
        
        # --- FIX: Import and get the redis client here to break the circular import ---
        from trading.utils import get_redis_connection
        redis_client = get_redis_connection()
        
        try:
            # Ensure redis_client is not None before using it
            if redis_client:
                instruments_json = redis_client.get('dhan_instruments')
                self.instrument_list = json.loads(instruments_json) if instruments_json else []
            else:
                self.instrument_list = []
        except (TypeError, FileNotFoundError):
            logger.warning("Dhan instrument list not found in Redis. This should be pre-cached daily.")
            self.instrument_list = []

    def _get_instrument_details(self, symbol, exchange='NSE'):
        """A fast, in-memory search for a symbol's full details."""
        for instrument in self.instrument_list:
            if instrument.get('SEM_SM_SYMBOL') == symbol and instrument.get('SEM_EXCH_SEGMENT') == exchange:
                return {
                    'instrument_token': instrument.get('SEM_INSTRUMENT_ID'),
                    'tradingsymbol': instrument.get('SEM_TRADING_SYMBOL'),
                    'name': instrument.get('SEM_SM_SYMBOL'),
                    'strike': float(instrument.get('SEM_STRIKE_PRICE', 0)),
                    'instrument_type': instrument.get('SEM_OPTION_TYPE'),
                    'expiry': instrument.get('SEM_EXPIRY_DATE'),
                    'lot_size': int(instrument.get('SEM_LOT_UNITS', 1)),
                    'security_id': instrument.get('SEM_INSTRUMENT_ID')
                }
        return None

    def place_order(self, **kwargs):
        instrument_details = self._get_instrument_details(kwargs['tradingsymbol'], kwargs['exchange'])
        if not instrument_details:
            raise ValueError(f"Could not find security ID for symbol: {kwargs['tradingsymbol']}")

        product_map = {'MIS': self.dhan.INTRA, 'NRML': self.dhan.NORMAL, 'CNC': self.dhan.CNC}
        exchange_map = {'NSE': self.dhan.NSE, 'NFO': self.dhan.NSE_FNO, 'BSE': self.dhan.BSE}

        order_params = {
            "security_id": instrument_details['security_id'],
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
        quote_data = self.quote(kwargs.get('instrument'))
        return {
            kwargs.get('instrument'): {
                'last_price': quote_data.get(kwargs.get('instrument'), {}).get('last_price', 0)
            }
        }

    def instruments(self, exchange=None):
        """
        Returns a list of instruments filtered by exchange, with keys mapped to the standard format.
        """
        if not exchange:
            return self.instrument_list
            
        filtered_list = []
        for inst in self.instrument_list:
            if inst.get('SEM_EXCH_SEGMENT') == exchange:
                filtered_list.append({
                    'instrument_token': inst.get('SEM_INSTRUMENT_ID'),
                    'tradingsymbol': inst.get('SEM_TRADING_SYMBOL'),
                    'name': inst.get('SEM_SM_SYMBOL'),
                    'strike': float(inst.get('SEM_STRIKE_PRICE', 0)),
                    'instrument_type': inst.get('SEM_OPTION_TYPE'),
                    'expiry': inst.get('SEM_EXPIRY_DATE'),
                    'lot_size': int(inst.get('SEM_LOT_UNITS', 1))
                })
        return filtered_list
    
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
            instrument_details = self._get_instrument_details(symbol, exchange)
            if not instrument_details:
                result[instrument] = {}
                continue

            try:
                quote_data = self.dhan.get_quotes(instrument_details['security_id'])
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
                        'depth': {
                            'buy': [{'price': data.get('bid_price', 0)}],
                        }
                    }
                else:
                    result[instrument] = {}
            except Exception as e:
                logger.error(f"Failed to fetch quote for {instrument}: {e}")
                result[instrument] = {}
        return result
            
    def order_history(self, order_id):
        """
        Fetches the order status from Dhan to reconcile trades.
        """
        try:
            order_details = self.dhan.get_order_by_id(order_id)
            if order_details and order_details['status'] == 'success' and order_details['data']:
                data = order_details['data']
                status_map = {
                    'TRADED': 'COMPLETE',
                    'REJECTED': 'REJECTED',
                    'CANCELLED': 'CANCELLED',
                }
                return [{
                    'status': status_map.get(data['status'], 'PENDING'),
                    'average_price': data.get('average_price', 0),
                    'status_message': data.get('status_message', '')
                }]
            return []
        except Exception as e:
            logger.error(f"Failed to fetch order history for order {order_id}: {e}")
            return []
