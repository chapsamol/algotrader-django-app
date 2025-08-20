# trading/brokers.py

import logging
import json

from kiteconnect import KiteConnect, exceptions as kite_exceptions
from dhanhq import dhanhq

logger = logging.getLogger(__name__)


class Broker:
    """
    A base class for all broker integrations. It defines the standard
    interface that the trading engine will use to interact with any broker.
    """
    def place_order(self, **kwargs):
        raise NotImplementedError

    def get_ltp(self, *args, **kwargs):
        raise NotImplementedError

    def instruments(self, exchange=None):
        raise NotImplementedError

    def quote(self, *args, **kwargs):
        raise NotImplementedError

    def order_history(self, order_id):
        raise NotImplementedError


class KiteBroker(Broker):
    """The implementation for Zerodha Kite Connect with defensive re-init on auth failures."""
    def __init__(self, account):
        """
        account: Django Account model instance (kept as reference; can be refreshed)
        """
        self.account = account
        self.kite = None
        # create client from current account values
        self._init_kite_client()

    def _init_kite_client(self):
        """Initialize kite client using freshest values from the account object."""
        try:
            api_key = (getattr(self.account, 'api_key', '') or "").strip()
            access_token = (getattr(self.account, 'access_token', '') or "").strip()
            if not api_key or not access_token:
                logger.warning("KiteBroker: missing api_key or access_token on account %s", getattr(self.account.user, 'username', None))
                self.kite = None
                return

            self.kite = KiteConnect(api_key=api_key)
            self.kite.set_access_token(access_token)
            logger.info("KiteBroker: initialized kite client for user %s (token_generated_at=%s)",
                        getattr(self.account.user, 'username', 'unknown'),
                        getattr(self.account, 'access_token_generated_at', None))
        except Exception:
            logger.exception("KiteBroker: failed to initialize Kite client")
            self.kite = None

    def _ensure_kite(self):
        """
        Ensure kite client exists and is created from current DB account values.
        Rebuilds client if None.
        """
        if not getattr(self, "kite", None):
            # refresh account values from DB before build (best-effort)
            try:
                self.account.refresh_from_db()
            except Exception:
                logger.exception("KiteBroker: failed to refresh account from DB before init")
            self._init_kite_client()

    def _mark_disconnected(self):
        """
        Try to notify higher-level logic that the account needs reconnection.
        Do not import trading.utils at module load time (circular import risk) -
        import lazily.
        """
        try:
            from trading.utils import mark_account_disconnected
            mark_account_disconnected(self.account)
        except Exception:
            # If the helper is missing, at least log
            logger.exception("KiteBroker: failed to mark account disconnected via mark_account_disconnected helper")

    def place_order(self, **kwargs):
        """
        Place an order with Kite. On auth failure, refresh DB, re-init once,
        retry once and then mark disconnected & raise.
        """
        self._ensure_kite()
        if not self.kite:
            raise RuntimeError("Kite client not initialized for account")

        try:
            return self.kite.place_order(**kwargs)

        except (kite_exceptions.InputException, kite_exceptions.TokenException) as exc:
            # Likely invalid/expired token. Try refresh -> re-init -> retry once.
            logger.warning("KiteBroker: auth error on place_order (first attempt) for user %s: %s",
                           getattr(self.account.user, 'username', 'unknown'), exc)

            # refresh account from DB and re-init kite client
            try:
                self.account.refresh_from_db()
            except Exception:
                logger.exception("KiteBroker: failed to refresh account from DB after auth error")

            self._init_kite_client()
            if not self.kite:
                logger.error("KiteBroker: re-init failed after auth error; marking disconnected")
                self._mark_disconnected()
                # re-raise original exception for caller
                raise

            try:
                return self.kite.place_order(**kwargs)
            except (kite_exceptions.InputException, kite_exceptions.TokenException) as exc2:
                logger.error("KiteBroker: auth error on place_order after re-init for user %s: %s",
                             getattr(self.account.user, 'username', 'unknown'), exc2)
                # mark disconnected so UI/worker can stop trying repeatedly
                self._mark_disconnected()
                # surface failure to caller
                raise

        except Exception:
            logger.exception("KiteBroker: unexpected error placing order")
            raise

    def get_ltp(self, instrument):
        """
        instrument: string like 'NSE:RELIANCE' or a list of such strings
        Returns a dict mapping instrument -> {'last_price': float}
        """
        self._ensure_kite()
        if not self.kite:
            return {str(instrument): {'last_price': 0.0}}

        try:
            # kite.ltp accepts a single instrument or list
            raw = self.kite.ltp(instrument)
            # expected format: {'NSE:RELIANCE': {'last_price': 2800.0, ...}, ...}
            output = {}
            if isinstance(raw, dict):
                for k, v in raw.items():
                    try:
                        lp = v.get('last_price') if isinstance(v, dict) else None
                        output[k] = {'last_price': float(lp) if lp is not None else 0.0}
                    except Exception:
                        output[k] = {'last_price': 0.0}
            else:
                output[str(instrument)] = {'last_price': 0.0}
            return output
        except Exception as e:
            logger.exception("KiteBroker: failed to fetch ltp for %s: %s", instrument, e)
            return {str(instrument): {'last_price': 0.0}}

    def instruments(self, exchange=None):
        self._ensure_kite()
        if not self.kite:
            return []
        try:
            return self.kite.instruments(exchange) if exchange else self.kite.instruments()
        except Exception as e:
            logger.exception("KiteBroker: failed to fetch instruments: %s", e)
            return []

    def quote(self, *args, **kwargs):
        self._ensure_kite()
        if not self.kite:
            return {}
        try:
            return self.kite.quote(*args, **kwargs)
        except Exception as e:
            logger.exception("KiteBroker: failed to fetch quote: %s", e)
            return {}

    def order_history(self, order_id):
        self._ensure_kite()
        if not self.kite:
            return []
        try:
            return self.kite.order_history(order_id)
        except Exception as e:
            logger.exception("KiteBroker: failed to fetch order_history: %s", e)
            return []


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
                # redis may return bytes; decode if needed
                if isinstance(instruments_json, (bytes, bytearray)):
                    instruments_json = instruments_json.decode('utf-8')
                self.instrument_list = json.loads(instruments_json) if instruments_json else []
            else:
                self.instrument_list = []
        except Exception:
            logger.warning("Dhan instrument list not found in Redis or failed to parse. This should be pre-cached daily.")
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
            # protect against malformed instrument strings
            try:
                exchange, symbol = instrument.split(':', 1)
            except ValueError:
                result[instrument] = {}
                continue

            instrument_details = self._get_instrument_details(symbol, exchange)
            if not instrument_details:
                result[instrument] = {}
                continue

            try:
                quote_data = self.dhan.get_quotes(instrument_details['security_id'])
                if quote_data and quote_data.get('status') == 'success':
                    data = quote_data.get('data', {})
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
                            'sell': [{'price': data.get('ask_price', 0)}]
                        }
                    }
                else:
                    result[instrument] = {}
            except Exception as e:
                logger.error(f"Failed to fetch quote for {instrument}: {e}", exc_info=True)
                result[instrument] = {}
        return result

    def order_history(self, order_id):
        """
        Fetches the order status from Dhan to reconcile trades.
        """
        try:
            order_details = self.dhan.get_order_by_id(order_id)
            if order_details and order_details.get('status') == 'success' and order_details.get('data'):
                data = order_details['data']
                status_map = {
                    'TRADED': 'COMPLETE',
                    'REJECTED': 'REJECTED',
                    'CANCELLED': 'CANCELLED',
                }
                return [{
                    'status': status_map.get(data.get('status'), 'PENDING'),
                    'average_price': data.get('average_price', 0),
                    'status_message': data.get('status_message', '')
                }]
            return []
        except Exception as e:
            logger.exception(f"Failed to fetch order history for order {order_id}: {e}")
            return []
