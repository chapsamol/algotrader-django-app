# --------- NiftyStraddleClient (add near other client classes) ----------
import math
import json
import threading
import time
from datetime import datetime as dt, date as dt_date, time as dt_time, timedelta

from trading.websockets import get_instrument_map_from_cache, parse_date_safe
from trading.utils import get_kite, get_redis_connection
from django.conf import settings

REDIS = get_redis_connection()

class NiftyStraddleClient:
    """
    Short straddle engine for NIFTY - sell ATM CE + PE on nearest weekly expiry.
    Entry: 09:15:00
    Exit : 09:30:00
    Number of lots controlled by account.nifty_straddle_lots (fallback: settings.DEFAULT_STRADDLE_LOTS)
    """
    ENTRY_TIME = dt_time(9, 15, 0)
    EXIT_TIME  = dt_time(9, 30, 0)

    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.redis = REDIS
        self.is_running = True
        self.placed_today_key = lambda d: f"nifty_straddle:placed:{self.account.id}:{d.isoformat()}"
        self.squared_today_key = lambda d: f"nifty_straddle:squared:{self.account.id}:{d.isoformat()}"
        # internal state
        self.instrument_map = {}
        self.today = dt.now().date()
        self.order_state = {}  # holds {'CE': order_id, 'PE': order_id}
        self.lot_size = None

    def _load_instrument_map(self):
        """Loads instrument_map cached in redis (as produced by cache_instruments_for_day)."""
        try:
            # prefer helper if available
            inst_map = get_instrument_map_from_cache()
            if inst_map:
                self.instrument_map = {k: v for k, v in inst_map.items()}
            else:
                raw = self.redis.get('instrument_map')
                self.instrument_map = json.loads(raw) if raw else {}
        except Exception:
            self.instrument_map = {}
        return bool(self.instrument_map)

    def _get_nifty_spot(self):
        """Return current NIFTY index LTP from live_ohlc_data in Redis (spot)."""
        try:
            live = self.redis.get('live_ohlc_data')
            if not live:
                return None
            if isinstance(live, bytes):
                live = live.decode('utf-8')
            live_json = json.loads(live)
            # try to find a key that matches NIFTY in settings.INDEX_SYMBOLS
            for s in getattr(settings, 'INDEX_SYMBOLS', ['NIFTY']):
                entry = live_json.get(s)
                if entry and entry.get('ltp'):
                    return float(entry.get('ltp'))
            # fallback: search keys that startwith NIFTY
            for k, v in live_json.items():
                if k.upper().startswith('NIFTY') and v.get('ltp'):
                    return float(v.get('ltp'))
        except Exception:
            return None
        return None

    def _round_up_to_strike(self, price, step=50):
        """Round price up to nearest strike (default step 50 for NIFTY)."""
        try:
            step = int(getattr(settings, 'NIFTY_STRIKE_STEP', step))
            strike = int(math.ceil(price / step) * step)
            return strike
        except Exception:
            return int(price)

    def _nearest_option_expiry(self, underlying_prefix='NIFTY'):
        """Find the nearest expiry date (>= today) for the underlying in instrument_map."""
        expiries = set()
        today = dt.now().date()
        for token, data in self.instrument_map.items():
            try:
                sym = (data.get('symbol') or '').upper()
                itype = (data.get('instrument_type') or '').upper()
                if itype != 'OPT':
                    continue
                # Heuristic: underlying prefix match
                if not sym.startswith(underlying_prefix):
                    # Some symbols include prefix differently; also check name field
                    if underlying_prefix not in (data.get('symbol') or '') and underlying_prefix not in (data.get('name') or ''):
                        continue
                expiry_raw = data.get('expiry')
                expiry_date = parse_date_safe(expiry_raw)
                if expiry_date and expiry_date >= today:
                    expiries.add(expiry_date)
            except Exception:
                continue
        if not expiries:
            return None
        return min(sorted(list(expiries)))

    def _find_option_instruments(self, strike, expiry_date, underlying_prefix='NIFTY'):
        """
        Return dict with keys 'CE' and 'PE' containing instrument entries:
        { 'CE': {'token':..., 'symbol':..., 'lot_size':...}, 'PE': {...} }
        """
        results = {'CE': None, 'PE': None}
        for token, data in self.instrument_map.items():
            try:
                if (data.get('instrument_type') or '').upper() != 'OPT':
                    continue
                # expiry match
                expiry = parse_date_safe(data.get('expiry'))
                if expiry != expiry_date:
                    continue
                # strike numeric match
                s = data.get('strike')
                try:
                    s_val = float(s) if s not in (None, '', 'None') else None
                except Exception:
                    s_val = None
                if s_val is None or int(s_val) != int(strike):
                    continue
                sym = (data.get('symbol') or '').upper()
                if sym.endswith('CE'):
                    results['CE'] = {'token': int(token), 'symbol': data.get('symbol'), 'lot_size': data.get('lot_size', 1)}
                elif sym.endswith('PE'):
                    results['PE'] = {'token': int(token), 'symbol': data.get('symbol'), 'lot_size': data.get('lot_size', 1)}
            except Exception:
                continue
        return results

    def _publish_subscribe_tokens(self, tokens):
        """Publish tokens to 'subscribe_tokens' Redis channel to ask FNO websocket to subscribe."""
        try:
            if not tokens:
                return
            payload = json.dumps(list(tokens))
            self.redis.publish('subscribe_tokens', payload)
            self.redis.set('last_nifty_straddle_subscribe', payload, ex=60*5)
        except Exception as e:
            logger.error(f"STRADDLE ({self.account.user.username}): Failed to publish tokens for subscription: {e}", exc_info=True)

    def _place_sell_order(self, tradingsymbol, lot_count):
        """Place a SELL order for given option tradingsymbol with lot_count * lot_size quantity."""
        try:
            exchange = getattr(self.kite, 'EXCHANGE_NFO', 'NFO')
            qty = int(lot_count)
            # place market MIS (intraday) - note: some brokers / instrument rules may restrict market orders on options
            order_id = self.kite.place_order(
                variety=getattr(self.kite, 'VARIETY_REGULAR', 'regular'),
                exchange=exchange,
                tradingsymbol=tradingsymbol,
                transaction_type=getattr(self.kite, 'TRANSACTION_TYPE_SELL', 'SELL'),
                quantity=qty,
                product=getattr(self.kite, 'PRODUCT_MIS', 'MIS'),
                order_type=getattr(self.kite, 'ORDER_TYPE_MARKET', 'MARKET'),
            )
            return order_id
        except Exception as e:
            logger.error(f"STRADDLE ({self.account.user.username}): Failed to place SELL order for {tradingsymbol}: {e}", exc_info=True)
            return None

    def _cancel_order(self, order_id):
        try:
            if not order_id:
                return
            self.kite.cancel_order(order_id=order_id)
            logger.info(f"STRADDLE ({self.account.user.username}): Cancelled order {order_id}")
        except Exception as e:
            logger.debug(f"STRADDLE ({self.account.user.username}): Cancel order failed {order_id}: {e}")

    def run(self):
        """Main loop — run on a single thread."""
        if not self._load_instrument_map():
            logger.error(f"STRADDLE ({self.account.user.username}): instrument_map not available in Redis. Aborting straddle client.")
            self.is_running = False
            return

        while self.is_running:
            try:
                now = dt.now(IST)
                today = now.date()
                # reload instrument map at start of day or if changed
                if today != self.today:
                    self.instrument_map = {}
                    self._load_instrument_map()
                    self.today = today
                    # clear daily markers in memory
                    self.order_state = {}

                # Only run on weekdays
                if today.weekday() >= 5:
                    time.sleep(60)
                    continue

                # If already placed today, wait for exit time
                placed_flag = bool(self.redis.get(self.placed_today_key(today)))
                squared_flag = bool(self.redis.get(self.squared_today_key(today)))

                # Determine times in IST timezone
                current_time = now.time()

                # Place at exactly ENTRY_TIME (or first loop after it)
                if (not placed_flag) and current_time >= self.ENTRY_TIME and current_time < self.EXIT_TIME:
                    # 1. find Nifty spot
                    spot = self._get_nifty_spot()
                    if not spot:
                        logger.warning(f"STRADDLE ({self.account.user.username}): Cannot obtain NIFTY spot from Redis. Skipping today's entry.")
                        # retry next cycle
                        time.sleep(1)
                        continue

                    atm_strike = self._round_up_to_strike(spot)
                    expiry = self._nearest_option_expiry('NIFTY')
                    if not expiry:
                        logger.error(f"STRADDLE ({self.account.user.username}): Could not determine NIFTY option expiry. Aborting today's entry.")
                        time.sleep(1)
                        continue

                    opts = self._find_option_instruments(atm_strike, expiry, underlying_prefix='NIFTY')
                    if not opts['CE'] or not opts['PE']:
                        logger.error(f"STRADDLE ({self.account.user.username}): Option instruments not found for strike={atm_strike}, expiry={expiry}. Found: {opts}")
                        time.sleep(1)
                        continue

                    # publish tokens for websocket subscription (so we receive live ticks)
                    tokens = [opts['CE']['token'], opts['PE']['token']]
                    self._publish_subscribe_tokens(tokens)

                    # compute qty based on lot_size * lots from account
                    lots = int(getattr(self.account, 'nifty_straddle_lots', getattr(settings, 'DEFAULT_STRADDLE_LOTS', 1)))
                    ce_lot = int(opts['CE'].get('lot_size', 1))
                    pe_lot = int(opts['PE'].get('lot_size', 1))
                    ce_qty = ce_lot * lots
                    pe_qty = pe_lot * lots

                    # place SELL orders (short straddle)
                    logger.info(f"STRADDLE ({self.account.user.username}): Placing SHORT straddle CE={opts['CE']['symbol']} qty={ce_qty} PE={opts['PE']['symbol']} qty={pe_qty}")
                    ce_order = self._place_sell_order(opts['CE']['symbol'], ce_qty)
                    pe_order = self._place_sell_order(opts['PE']['symbol'], pe_qty)

                    # store state & Redis visibility
                    state = {'expiry': expiry.isoformat(), 'strike': atm_strike, 'ce': {'symbol': opts['CE']['symbol'], 'order_id': ce_order}, 'pe': {'symbol': opts['PE']['symbol'], 'order_id': pe_order}, 'placed_at': now.isoformat()}
                    self.redis.set(self.placed_today_key(today), json.dumps(state), ex=86400)
                    self.order_state = state
                    logger.info(f"STRADDLE ({self.account.user.username}): Straddle placed: {state}")
                    # small sleep to avoid double placing
                    time.sleep(1)
                    continue

                # Square off at EXIT_TIME (or first loop after it)
                if (not squared_flag) and current_time >= self.EXIT_TIME and placed_flag:
                    try:
                        placed_raw = self.redis.get(self.placed_today_key(today))
                        if placed_raw:
                            if isinstance(placed_raw, bytes):
                                placed_raw = placed_raw.decode('utf-8')
                            placed_state = json.loads(placed_raw)
                        else:
                            placed_state = self.order_state or {}
                    except Exception:
                        placed_state = self.order_state or {}

                    # attempt to exit the positions by placing opposite market orders
                    if placed_state:
                        ce_sym = placed_state.get('ce', {}).get('symbol')
                        pe_sym = placed_state.get('pe', {}).get('symbol')
                        # quantity retrieval (best-effort): use lot sizes again
                        lots = int(getattr(self.account, 'nifty_straddle_lots', getattr(settings, 'DEFAULT_STRADDLE_LOTS', 1)))
                        # compute quantity from instrument_map (lookup)
                        ce_qty = None
                        pe_qty = None
                        for token, data in self.instrument_map.items():
                            try:
                                if data.get('symbol') == ce_sym:
                                    ce_qty = int(data.get('lot_size', 1)) * lots
                                if data.get('symbol') == pe_sym:
                                    pe_qty = int(data.get('lot_size', 1)) * lots
                            except Exception:
                                pass
                        # If unknown, try a safe default of lots
                        ce_qty = ce_qty or lots
                        pe_qty = pe_qty or lots

                        logger.info(f"STRADDLE ({self.account.user.username}): Squaring straddle CE={ce_sym} qty={ce_qty}, PE={pe_sym} qty={pe_qty}")
                        # Opposite transaction type for exit: BUY both
                        try:
                            if ce_sym:
                                buy_ce_order = self.kite.place_order(
                                    variety=getattr(self.kite, 'VARIETY_REGULAR', 'regular'),
                                    exchange=getattr(self.kite, 'EXCHANGE_NFO', 'NFO'),
                                    tradingsymbol=ce_sym,
                                    transaction_type=getattr(self.kite, 'TRANSACTION_TYPE_BUY', 'BUY'),
                                    quantity=ce_qty,
                                    product=getattr(self.kite, 'PRODUCT_MIS', 'MIS'),
                                    order_type=getattr(self.kite, 'ORDER_TYPE_MARKET', 'MARKET'),
                                )
                                placed_state['ce']['square_order_id'] = buy_ce_order
                        except Exception as e:
                            logger.error(f"STRADDLE ({self.account.user.username}): Failed to square CE {ce_sym}: {e}", exc_info=True)

                        try:
                            if pe_sym:
                                buy_pe_order = self.kite.place_order(
                                    variety=getattr(self.kite, 'VARIETY_REGULAR', 'regular'),
                                    exchange=getattr(self.kite, 'EXCHANGE_NFO', 'NFO'),
                                    tradingsymbol=pe_sym,
                                    transaction_type=getattr(self.kite, 'TRANSACTION_TYPE_BUY', 'BUY'),
                                    quantity=pe_qty,
                                    product=getattr(self.kite, 'PRODUCT_MIS', 'MIS'),
                                    order_type=getattr(self.kite, 'ORDER_TYPE_MARKET', 'MARKET'),
                                )
                                placed_state['pe']['square_order_id'] = buy_pe_order
                        except Exception as e:
                            logger.error(f"STRADDLE ({self.account.user.username}): Failed to square PE {pe_sym}: {e}", exc_info=True)

                        # persist square state
                        self.redis.set(self.squared_today_key(today), json.dumps(placed_state), ex=86400)
                        logger.info(f"STRADDLE ({self.account.user.username}): Squared straddle for today: {placed_state}")
                    else:
                        logger.warning(f"STRADDLE ({self.account.user.username}): No placed state found at square off time.")
                    # mark as squared (even if partial) so we don't retry
                    self.redis.set(self.squared_today_key(today), '1', ex=86400)
                    # small sleep after square off
                    time.sleep(1)
                    continue

                # idle sleep (short)
                time.sleep(getattr(settings, 'STRADDLE_LOOP_INTERVAL', 0.5))

            except Exception as e:
                logger.error(f"STRADDLE ({self.account.user.username}): Error in run loop: {e}", exc_info=True)
                time.sleep(1)

        logger.info(f"STRADDLE ({self.account.user.username}): Client stopping.")
