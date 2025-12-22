
# # from django.db import models
# # from django.contrib.auth.models import User
# # from django.utils import timezone
# # from datetime import date, time
# # from django_cryptography.fields import encrypt
# # from django.db.models import JSONField
# # from django.contrib.auth.hashers import make_password, check_password

# # class UserProfile(models.Model):
# #     user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
# #     phone_number = models.CharField(max_length=15, unique=True)
# #     def __str__(self):
# #         return self.user.username

# # class Course(models.Model):
# #     title = models.CharField(max_length=200, unique=True)
# #     description = models.TextField()
# #     price = models.PositiveIntegerField(default=1500)
# #     is_demo_course = models.BooleanField(default=False, help_text="New users get access to this course for free.")
# #     def __str__(self):
# #         return self.title

# # class ClassRecording(models.Model):
# #     course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='recordings')
# #     title = models.CharField(max_length=200)
# #     youtube_url = models.URLField()
# #     created_at = models.DateTimeField(auto_now_add=True)
# #     created_by = models.ForeignKey(User, on_delete=models.CASCADE)
# #     def __str__(self):
# #         return f"{self.course.title} - {self.title}"

# # class UserBatch(models.Model):
# #     name = models.CharField(max_length=100, unique=True, help_text="A unique name for the batch (e.g., 'Alpha Testers', 'Morning Trades').")
# #     members = models.ManyToManyField(User, related_name='btst_batches', blank=True, limit_choices_to={'is_superuser': False})
# #     created_at = models.DateTimeField(auto_now_add=True)
# #     def __str__(self):
# #         return f"Batch: {self.name}"

# # class BTSTTrade(models.Model):
# #     STATUS_CHOICES = [
# #         ('PENDING_ENTRY', 'Pending Entry'),('OPEN', 'Open Position'),('PENDING_EXIT', 'Pending Exit'),('CLOSED', 'Closed'),('REJECTED_ENTRY', 'Rejected Entry'),('REJECTED_EXIT', 'Rejected Exit')
# #     ]
# #     account = models.ForeignKey('Account', on_delete=models.CASCADE, related_name='btst_trades', null=True)
# #     symbol = models.CharField(max_length=50)
# #     transaction_type = models.CharField(max_length=4)
# #     quantity = models.PositiveIntegerField()
# #     filled_quantity = models.PositiveIntegerField(default=0)
# #     entry_price = models.FloatField(null=True, blank=True)
# #     exit_price = models.FloatField(null=True, blank=True)
# #     status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING_ENTRY', db_index=True)
# #     entry_order_id = models.CharField(max_length=50, db_index=True, null=True, blank=True)
# #     exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
# #     entry_time = models.DateTimeField(auto_now_add=True)
# #     exit_time = models.DateTimeField(null=True, blank=True)
# #     pnl = models.FloatField(default=0.0)
# #     batch = models.ForeignKey(UserBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name='trades')
# #     def __str__(self):
# #         return f"{self.transaction_type} {self.quantity} {self.symbol} for {self.account.user.username if self.account and self.account.user else 'Unknown'}"

# # class Account(models.Model):
# #     SECRET_QUESTION_CHOICES = [
# #         ('pet', 'What was the name of your first pet?'),('city', 'In what city were you born?'),('mother', "What is your mother's maiden name?"),
# #     ]
# #     user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='accounts')
# #     account_name = models.CharField(max_length=100, default='Unnamed Account')
# #     api_key = encrypt(models.TextField(blank=True, null=True))
# #     api_secret = encrypt(models.TextField(blank=True, null=True))
# #     access_token = encrypt(models.TextField(blank=True, null=True))
# #     is_master = models.BooleanField(default=False)
# #     last_trade_date = models.DateField(default=date.today)
# #     buy_trades_today = models.PositiveIntegerField(default=0)
# #     sell_trades_today = models.PositiveIntegerField(default=0)
# #     brokerage_points_per_trade = models.FloatField(default=40.0, verbose_name="Brokerage (Points)")
# #     is_2fa_enabled = models.BooleanField(default=False)
# #     trade_capital = models.PositiveIntegerField(default=10000, verbose_name="Manual Cash Capital")
# #     manual_option_lots = models.PositiveIntegerField(default=1, verbose_name="Manual Option Lots")
# #     manual_option_strike_percentage = models.FloatField(default=4.0, verbose_name="Manual Strike %")
# #     is_option_trading_active = models.BooleanField(default=False, verbose_name="Enable Options Trading Engine")
# #     option_wallet = models.PositiveIntegerField(default=150000, verbose_name="Options Wallet (₹)", help_text="Total capital limit for all option trades for the day.")
# #     option_lots = models.PositiveIntegerField(default=1, verbose_name="Lots per Trade")
# #     option_strike_percentage = models.FloatField(default=1.0, verbose_name="Strike Distance (%)", help_text="How far from the current price to select the strike.")
# #     option_max_total_trades = models.PositiveIntegerField(default=10, verbose_name="Max Total Option Trades/Day")
# #     option_max_call_trades = models.PositiveIntegerField(default=5, verbose_name="Max Call Trades/Day")
# #     option_max_lot_size_limit = models.PositiveIntegerField(default=5000, verbose_name="Max Lot Size Limit", help_text="Ignore trades if the option lot size is greater than this value.")
# #     option_max_put_trades = models.PositiveIntegerField(default=5, verbose_name="Max Put Trades/Day")
# #     option_target_percentage = models.FloatField(default=50.0, verbose_name="Target (%)", help_text="Target profit in percentage of the premium.")
# #     option_sl_percentage = models.FloatField(default=11.0, verbose_name="Stop Loss (%)", help_text="Stop loss in percentage of the premium.")
# #     option_trailing_sl_percentage = models.FloatField(default=5.0, verbose_name="Trailing SL (%)", help_text="Trailing stop loss in percentage from the high.")
# #     option_pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable P&L Based Exit")
# #     option_pnl_profit_target = models.FloatField(default=10.0, verbose_name="Daily Profit Target (%)", help_text="Percentage of Options Wallet.")
# #     option_pnl_stop_loss = models.FloatField(default=10.0, verbose_name="Daily Stop Loss (%)", help_text="Percentage of Options Wallet.")
# #     option_trading_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Trading Start Time")
# #     option_call_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Call Trades Start Time")
# #     option_put_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Put Trades Start Time")
# #     option_trading_end_time = models.TimeField(default=time(15, 0, 0), verbose_name="Trading End Time", help_text="No new trades will be placed after this time.")
# #     option_use_sector_filter = models.BooleanField(default=False, help_text="Only trade option stocks from top-moving sectors.")
# #     option_top_n_sectors = models.PositiveIntegerField(default=2, help_text="Number of top gaining/falling sectors to consider for options.")
# #     option_gainer_change_threshold = models.FloatField(default=5.0, help_text="Max % change for a stock to be considered a CALL option candidate.")
# #     option_loser_change_threshold = models.FloatField(default=-5.0, help_text="Min % change for a stock to be considered a PUT option candidate.")
# #     option_per_trade_capital = models.PositiveIntegerField(default=30000,verbose_name="Per-trade Capital (₹)",help_text="If set, this value (INR) will be used to compute number of lots per trade ")
# #     option_volatility_threshold = models.FloatField(default=0.0, verbose_name="Option Volatility Threshold (%)", help_text="Minimum stock volatility required for option entry (from stock_volatility_mapping).")
# #     option_last_trade_date = models.DateField(default=date.today)
# #     option_call_trades_today = models.PositiveIntegerField(default=0)
# #     option_put_trades_today = models.PositiveIntegerField(default=0)
# #     is_retest_active = models.BooleanField(default=False, verbose_name="Enable Retest Breakout Engine")
# #     retest_capital = models.PositiveIntegerField(default=40000, verbose_name="Capital per Trade (₹)", help_text="Fixed per-trade capital for retest trades.")
# #     retest_max_total_trades = models.PositiveIntegerField(default=12, verbose_name="Max Total Trades/Day", help_text="Total long + short trades (6 each).")
# #     retest_max_buy_trades = models.PositiveIntegerField(default=6, verbose_name="Max Long Trades/Day")
# #     retest_max_sell_trades = models.PositiveIntegerField(default=6, verbose_name="Max Short Trades/Day")
# #     retest_trades_today = models.PositiveIntegerField(default=0)
# #     retest_last_trade_date = models.DateField(default=date.today)
# #     retest_timeframe = models.PositiveIntegerField(default=5, verbose_name="Candle Timeframe (mins)")
# #     retest_start_time = models.TimeField(default=time(10, 30, 0), help_text="Trading starts at 10:30 AM IST.")
# #     retest_end_time = models.TimeField(default=time(15, 20, 0), help_text="Market close.")
# #     retest_target_percentage = models.FloatField(default=1.5, verbose_name="Target (%)")
# #     retest_sl_percentage = models.FloatField(default=1.5, verbose_name="Stop Loss (%)", help_text="Uses day low for long, day high for short.")
# #     retest_tsl_percentage = models.FloatField(default=1.5, verbose_name="Trailing SL (%)")
# #     retest_pnl_exit_enabled = models.BooleanField(default=True, verbose_name="Enable P&L Based Exit", help_text="Exit all if net P&L >= 4% of per-trade capital.")
# #     retest_pnl_profit_target = models.FloatField(default=4.0, verbose_name="Daily Profit Target (%)", help_text="Of per-trade capital.")
# #     retest_pnl_stop_loss = models.FloatField(default=4.0, verbose_name="Daily Stop Loss (%)", help_text="Of per-trade capital (profit-only in engine).")
# #     retest_use_sector_filter = models.BooleanField(default=True, verbose_name="Use Top Gainer Sector Filter", help_text="Scan top 3 gaining sectors for longs.")
# #     retest_top_n_sectors = models.PositiveIntegerField(default=3, verbose_name="Top N Sectors to Scan")
# #     retest_gainer_change_threshold = models.FloatField(default=0.0, verbose_name="Gainer Change Threshold (%)", help_text="No threshold in engine; kept for compatibility.")
# #     retest_loser_change_threshold = models.FloatField(default=0.0, verbose_name="Loser Change Threshold (%)", help_text="No threshold in engine; kept for compatibility.")
# #     retest_use_sharia_compliant_stocks = models.BooleanField(default=False, verbose_name="Use Sharia-Compliant Filter")
# #     retest_per_index_trades = models.PositiveIntegerField(default=2, verbose_name="Trades per Index", help_text="Max 2 trades per index (long + short).")
# #     retest_min_volume = models.PositiveIntegerField(default=2500, verbose_name="Minimum Volume for Entry")
# #     is_btst_active = models.BooleanField(default=False, verbose_name="Enable BTST Trading")
# #     btst_capital = models.PositiveIntegerField(default=15000, verbose_name="Capital per Trade (₹)")
# #     btst_timeframe = models.CharField(max_length=10, verbose_name="Candle Timeframe", choices=[('1hour', '1 Hour'), ('1day', '1 Day'), ('1week', '1 Week')], default='1day')
# #     btst_rsi_min = models.PositiveIntegerField(default=10, verbose_name="RSI Lower Limit (10-95)")
# #     btst_rsi_max = models.PositiveIntegerField(default=95, verbose_name="RSI Upper Limit (10-95)")
# #     btst_bollinger_upper_cross = models.BooleanField(default=False, verbose_name="Bollinger Band Upper Cross")
# #     btst_bollinger_lower_cross = models.BooleanField(default=False, verbose_name="Bollinger Band Lower Cross")
# #     btst_ltp_cross_resistance = models.BooleanField(default=False, verbose_name="LTP Crosses Old Resistance")
# #     btst_adx_min = models.PositiveIntegerField(default=5, verbose_name="ADX Lower Limit (5-70)")
# #     btst_adx_max = models.PositiveIntegerField(default=70, verbose_name="ADX Upper Limit (5-70)")
# #     btst_consolidation_breakout = models.BooleanField(default=False, verbose_name="Consolidation Breakout")
# #     # --- Cash Breakout Trading Engine Settings (from simulation_cash) ---

# #     is_breakout_cash_active = models.BooleanField(default=False, verbose_name="Enable Breakout Cash Trading")
# #     breakout_per_trade_sl_amount = models.PositiveIntegerField(default=1000, verbose_name="Per Trade Max SL (₹)", help_text="Used to calculate quantity based on risk/SL level.")
# #     breakout_volume_price_threshold = models.FloatField(default=10000000.0, verbose_name="Min Volume x Price (₹)", help_text="Minimum (Volume * Price) threshold for entry.")
# #     breakout_max_total_trades = models.PositiveIntegerField(default=4, verbose_name="Max Total Trades/Day (Cash Breakout)")
# #     breakout_top_n_sectors = models.PositiveIntegerField(default=2, verbose_name="Top N Sectors to Scan for Breakout")
# #     breakout_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Trading Start Time")
# #     breakout_end_time = models.TimeField(default=time(15, 0, 0), verbose_name="Trading End Time", help_text="No new entries will be placed after this time.")
# #     breakout_entry_end_time = models.TimeField(default=time(10, 30, 0), verbose_name="Entry End Time", help_text="New trade scanning stops after this time.")
# #     breakout_use_sector_filter = models.BooleanField(default=True, verbose_name="Use Top N Sector Filter")
# #       # NEW: P&L Based Exit Settings for Breakout Engine (in Rupees)
# #     breakout_pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable Daily P&L Exit (₹)")
# #     breakout_pnl_profit_target_amount = models.FloatField(default=5000.00, verbose_name="Daily Profit Target (₹)")
# #     breakout_pnl_stop_loss_amount = models.FloatField(default=5000.00, verbose_name="Daily Stop Loss (₹)")
    
# #     subscription_expiry = models.DateTimeField(null=True, blank=True)
# #     telegram_bot_token = models.CharField(max_length=100, blank=True, null=True)
# #     telegram_chat_id = models.CharField(max_length=100, blank=True, null=True)
# #     cash_target_percentage = models.FloatField(default=5.0)
# #     cash_sl_percentage = models.FloatField(default=2.0)
# #     telegram_option_target_percentage = models.FloatField(default=80.0, verbose_name="Telegram Option Target %")
# #     telegram_option_sl_percentage = models.FloatField(default=20.0, verbose_name="Telegram Option SL %")
# #     is_algotrading_active = models.BooleanField(default=False, help_text="Enable the automated trading bot for this account.")
# #     pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable P&L Based Exit")
# #     pnl_profit_target_percentage = models.FloatField(default=2.0, verbose_name="Profit Target (%)")
# #     pnl_stoploss_percentage = models.FloatField(default=1.5, verbose_name="Stop Loss (%)")
# #      # Algotrading Settings (now per-account)
# #     algotrading_capital = models.PositiveIntegerField(default=10000, help_text="Capital per trade for this account's bot.")
# #     algotrading_target_percentage = models.FloatField(default=2.0)
# #     algotrading_stoploss_percentage = models.FloatField(default=1.0)
# #     # algotrading_trailing_stoploss_percentage = models.FloatField(default=0.5)
# #     algotrading_trailing_stoploss_long_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Long (%)")
# #     algotrading_trailing_stoploss_short_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Short (%)")
# #     enforce_full_order = models.BooleanField(default=True, verbose_name="Enforce Full Order Execution", help_text="If enabled, partially filled orders will be squared off immediately.")
# #     # NEW: Minimum Volume (from previous step)
# #     algotrading_volume = models.PositiveIntegerField(
# #         default=2500, 
# #         verbose_name="Minimum Volume for Entry", 
# #         help_text="Minimum trade volume required for a stock to be considered for entry."
# #     )
# #     # NEW: Volatility Threshold
# #     volatility_threshold = models.FloatField(
# #         default=0.0, 
# #         verbose_name="Volatility Threshold (%)", 
# #         help_text="Minimum stock volatility required for entry (from stock_volatility_mapping)."
# #     )
# #     stock_price_start_range = models.DecimalField(
# #         max_digits=10, decimal_places=2, default=50.00, 
# #         verbose_name="Min Stock Price (₹)"
# #     )
# #     stock_price_end_range = models.DecimalField(
# #         max_digits=10, decimal_places=2, default=5000.00, 
# #         verbose_name="Max Stock Price (₹)"
# #     )
# #     # Trade Limits
# #     max_total_trades_per_day = models.PositiveIntegerField(default=4)
# #     max_buy_trades_per_day = models.PositiveIntegerField(default=2)
# #     max_sell_trades_per_day = models.PositiveIntegerField(default=2)

# #     # Entry Filters
# #     top_n_candidates = models.PositiveIntegerField(default=10, help_text="Number of top gainers/losers to consider.")
# #     gainer_change_threshold = models.FloatField(default=5.0, help_text="Max % change for a stock to be considered a buy candidate.")
# #     loser_change_threshold = models.FloatField(default=-5.0, help_text="Min % change for a stock to be considered a sell candidate.")

# #     # NEW: Max Breakout Feature Flag (User Request)
# #     max_breakout_enabled = models.BooleanField(
# #         default=False, 
# #         verbose_name="Enable Max Breakout/Fall Selection",
# #         help_text="If enabled with Intra-Sector Filter, only the single top gainer/loser from the selected sectors is traded, bypassing the Open=High/Low check if the change is below 4% (Long) or above -4% (Short)."
# #     )

# #     # NEW: Percentage Change Tolerance Band Settings (Your Request)
# #     pct_change_long_tolerance_band_enabled = models.BooleanField(
# #         default=False, 
# #         verbose_name="Enable Long Tolerance (Open/Low)",
# #         help_text="If enabled, bypass Open==Low and check if |Open - Low| <= 0.08% * Open for long trades."
# #     )
# #     pct_change_short_tolerance_band_enabled = models.BooleanField(
# #         default=False, 
# #         verbose_name="Enable Short Tolerance (Open/High)",
# #         help_text="If enabled, bypass Open==High and check if |Open - High| <= 0.08% * Open for short trades."
# #     )

# #     # NEW: Intra-Sector Filter (from previous step)
# #     intra_sector_filter_enabled = models.BooleanField(
# #         default=False, 
# #         verbose_name="Enable Intra-Sector Stock Selection",
# #         help_text="If enabled, scan all stocks in top N sectors instead of filtering overall movers."
# #     )
    
# #     # Existing Sharia Filter
# #     use_sharia_compliant_stocks = models.BooleanField(
# #         default=False,
# #         verbose_name="Use Sharia-Compliant Stock Filter",
# #         help_text="Only trade stocks from the pre-defined Sharia-compliant list."
# #     )
# #     # Sector Filters
# #     use_sector_filter = models.BooleanField(default=False, help_text="Only trade stocks from top-moving sectors.")
# #     top_n_sectors = models.PositiveIntegerField(default=2, help_text="Number of top gaining/falling sectors to consider.")
# #     # --- New flags/settings introduced for entry customization --- #
# #     # Require that long entries only trigger when LTP >= day_high
# #     long_entry_requires_day_high_break = models.BooleanField(
# #             default=True,
# #             verbose_name="Require day-high break for long entry",
# #             help_text="If enabled, long entries require LTP >= day high; otherwise skip day-high check."
# #         )

# #     # Require that short entries only trigger when LTP <= day_low
# #     short_entry_requires_day_low_break = models.BooleanField(
# #         default=True,
# #         verbose_name="Require day-low break for short entry",
# #         help_text="If enabled, short entries require LTP <= day low; otherwise skip day-low check."
# #     )
# #     pdh_break_entry_enabled = models.BooleanField(
# #         default=False,
# #         verbose_name="Enable PDH Break Entry OR Logic (Long)",
# #         help_text="If enabled, a long entry is triggered if LTP breaks Current Day High OR Previous Day High."
# #     )
# #     pdl_break_entry_enabled = models.BooleanField(
# #         default=False,
# #         verbose_name="Enable PDL Break Entry OR Logic (Short)",
# #         help_text="If enabled, a short entry is triggered if LTP breaks Current Day Low OR Previous Day Low."
# #     )
# #     volume_price_accumulation_enabled = models.BooleanField(
# #         default=False,
# #         verbose_name="Enable Dynamic Volume Accumulation Filter",
# #         help_text="If enabled, Money Power (Volume * LTP) must meet a time-scaled threshold."
# #         )
# #     volume_price_accumulation_multiplier = models.PositiveIntegerField(
# #         default=10000000,
# #         verbose_name="Money Power Multiplier (₹/min)",
# #         help_text="Base accumulation requirement per minute elapsed since 9:15 AM."
# #         )
# #     # Global end time for new trade entries (per-account). If not provided, engine falls back to trading_end_time.
# #     trade_entry_end_time = models.TimeField(
# #             null=True,
# #             blank=True,
# #             verbose_name="Trade Entry End Time",
# #             help_text="If set, no new entries (long/short) will be placed after this time. Falls back to trading_end_time when null."
# #         )

# #     # Open-high / open-low difference filters:
# #     # enable separate filters for long and short entries
# #     open_high_difference_threshold_enabled = models.BooleanField(
# #             default=False,
# #             verbose_name="Enable Open-High Difference Filter (Long)",
# #             help_text="If enabled: only consider long entries when (high - open)/open * 100 <= open_high_low_threshold_percentage."
# #         )

# #     open_low_difference_threshold_enabled = models.BooleanField(
# #             default=False,
# #             verbose_name="Enable Open-Low Difference Filter (Short)",
# #             help_text="If enabled: only consider short entries when (low - open)/open * 100 >= -open_high_low_threshold_percentage "
# #                     "(i.e. stock has NOT already fallen more than threshold below open)."
# #         )

# #     # shared threshold percentage (e.g., 1.5 means 1.5%)
# #     open_high_low_threshold_percentage = models.FloatField(
# #             default=1.0,
# #             verbose_name="Open–High/Low Threshold (%)",
# #             help_text="Used when open_high/low difference filters are enabled. Example: 1.0 for 1%."
# #         )
# #     # --- NEW FEATURE 1: COST SL SETTINGS ---
# #     cost_sl_enabled = models.BooleanField(
# #         default=False, 
# #         verbose_name="Enable Cost SL (Breakeven)",
# #         help_text="If enabled, SL moves to entry price once the stock moves in favor by X%."
# #     )
# #     cost_sl_trigger_percentage = models.FloatField(
# #         default=0.5, 
# #         verbose_name="Cost SL Trigger (%)",
# #         help_text="Percentage movement required to ARM the Cost SL."
# #     )

# #     # --- NEW FEATURE 2: MONEY POWER FILTER ---
# #     money_power_filter_enabled = models.BooleanField(
# #         default=False, 
# #         verbose_name="Enable Money Power Filter",
# #         help_text="If enabled, entry is only taken if (Volume * LTP) > Threshold."
# #     )
# #     money_power_threshold = models.PositiveBigIntegerField(
# #         default=10000000, 
# #         verbose_name="Money Power Threshold (₹)",
# #         help_text="Minimum value of (Volume * Price) required for entry."
# #     )

# #     # ------------------------------------------------------------------ #

# #     # Timing
# #     trading_start_time = models.TimeField(default=time(9, 15, 0))
# #     trading_end_time = models.TimeField(default=time(15, 15, 0))
# #     long_entry_start_time = models.TimeField(default=time(9, 15, 10))
# #     short_entry_start_time = models.TimeField(default=time(9, 15, 0))
    
# #     # Exit Strategy
# #     use_index_exit = models.BooleanField(default=False, help_text="Exit trades based on index performance instead of stock performance.")
# #     index_target_percentage = models.FloatField(default=1.0)
# #     index_stoploss_percentage = models.FloatField(default=0.5)
# #     # index_trailing_stoploss_percentage = models.FloatField(default=0.3)
# #     index_trailing_stoploss_long_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Long (%)")
# #     index_trailing_stoploss_short_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Long (%)")


# #     dashboard_expiry = models.DateTimeField(null=True, blank=True)
# #     algotrading_expiry = models.DateTimeField(null=True, blank=True)
# #     chartink_algo_expiry = models.DateTimeField(null=True, blank=True)
# #     full_course_expiry = models.DateTimeField(null=True, blank=True)
# #     purchased_courses = models.ManyToManyField(Course, blank=True)
# #     secret_question = models.CharField(max_length=255, choices=SECRET_QUESTION_CHOICES, blank=True, null=True)
# #     secret_answer_hash = models.CharField(max_length=128, null=True, blank=True)
# #     secret_phrase = encrypt(models.TextField(null=True, blank=True))
# #     def set_secret_phrase(self, raw_phrase):
# #         self.secret_phrase = make_password(raw_phrase)
# #     def check_secret_phrase(self, raw_phrase):
# #         return check_password(raw_phrase, self.secret_phrase)
# #     def set_secret_answer(self, raw_answer):
# #         self.secret_answer = make_password(raw_answer)
# #     def check_secret_answer(self, raw_answer):
# #         if not self.secret_answer:
# #             return False
# #         return check_password(raw_answer, self.secret_answer)
# #     def __str__(self):
# #         return f"{self.user.username} - {self.account_name}"
# #     @property
# #     def is_subscription_active(self):
# #         if self.user.is_superuser:
# #             return True
# #         if self.subscription_expiry:
# #             return timezone.now() < self.subscription_expiry
# #         return False
# #     @property
# #     def days_until_expiry(self):
# #         if self.subscription_expiry and self.is_subscription_active:
# #             return (self.subscription_expiry - timezone.now()).days
# #         return 0

# # class LicenseKey(models.Model):
# #     PLAN_CHOICES = [('individual', 'Individual Course'),('basic', 'Basic Full Course'),('premium', 'Premium Full Course'),('one_to_one', 'One-to-One Mentorship'),]
# #     key = models.CharField(max_length=100, unique=True)
# #     plan_type = models.CharField(max_length=20, choices=PLAN_CHOICES, default='individual')
# #     course = models.ForeignKey(Course, on_delete=models.SET_NULL, null=True, blank=True, help_text="Select if this is an individual course key.")
# #     dashboard_duration = models.PositiveIntegerField(default=30, help_text="Access to dashboard and all scanners.")
# #     algotrading_duration = models.PositiveIntegerField(default=7, help_text="Access to the main algotrading bot.")
# #     chartink_algo_duration = models.PositiveIntegerField(default=0, help_text="Access to the Chartink algo feature.")
# #     is_used = models.BooleanField(default=False)
# #     used_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
# #     created_at = models.DateTimeField(auto_now_add=True)
# #     def __str__(self):
# #         return f"{self.get_plan_type_display()} - {self.key}"

# # class Trade(models.Model):
# #     account = models.ForeignKey(Account, on_delete=models.CASCADE)
# #     symbol = models.CharField(max_length=100)
# #     transaction_type = models.CharField(max_length=4)
# #     trade_type = models.CharField(max_length=10)
# #     quantity = models.IntegerField()
# #     entry_price = models.FloatField(null=True, blank=True)
# #     entry_order_id = models.CharField(max_length=100, null=True, blank=True, db_index=True)
# #     exit_order_id = models.CharField(max_length=100, null=True, blank=True, db_index=True)
# #     exit_price = models.FloatField(null=True, blank=True)
# #     status = models.CharField(max_length=20)
# #     timestamp = models.DateTimeField(auto_now_add=True)
# #     trade_group_id = models.CharField(max_length=100, null=True, blank=True)
# #     def __str__(self):
# #         return f"{self.account.account_name} - {self.symbol} - {self.status}"

# # class SimulationTrade(models.Model):
# #     user = models.ForeignKey(User, on_delete=models.CASCADE)
# #     symbol = models.CharField(max_length=100)
# #     option_type = models.CharField(max_length=2)
# #     entry_price = models.FloatField()
# #     exit_price = models.FloatField(null=True, blank=True)
# #     status = models.CharField(max_length=20)
# #     pnl = models.FloatField(default=0)
# #     entry_time = models.DateTimeField(auto_now_add=True)
# #     exit_time = models.DateTimeField(null=True, blank=True)
# #     exit_reason = models.CharField(max_length=50, null=True, blank=True)
# #     high_water_mark = models.FloatField(default=0)
# #     lot_size = models.IntegerField(default=1)
# #     investment_amount = models.FloatField(default=0.0)
# #     target_price = models.FloatField(default=0.0)
# #     stop_loss_price = models.FloatField(default=0.0)
# #     trailing_stop_loss_price = models.FloatField(default=0.0)
# #     def __str__(self):
# #         return f"{self.user.username} - {self.symbol} - {self.status}"

# # class CashBreakoutTrade(models.Model):
# #     CSL_CHOICES = [('NONE', 'No Cost SL'),('COST', 'Exit at Entry Price (Cost)'),('1.25R', 'Exit at 1:1.25 R:R'),('1.50R', 'Exit at 1:1.50 R:R'),('1.75R', 'Exit at 1:1.75 R:R'),]
# #     STATUS_CHOICES = [('PENDING', 'Pending Trigger'),('PENDING_ENTRY', 'Pending Broker Entry'),('OPEN', 'Open Position'),('PENDING_EXIT', 'Pending Broker Exit'),('CLOSED', 'Closed'),('EXPIRED', 'Expired/Timeout'),('FAILED_ENTRY', 'Entry Failed'),('FAILED_EXIT', 'Exit Failed'),]
# #     exiting_trades_set = "cb_exiting_trades" # <-- ADD THIS STATIC CONSTANT
# #     user = models.ForeignKey(User, on_delete=models.CASCADE, db_index=True)
# #     account = models.ForeignKey('Account', on_delete=models.CASCADE, related_name='cash_breakout_trades',null=True)
# #     symbol = models.CharField(max_length=50, db_index=True)
# #     quantity = models.IntegerField(null=True, blank=True, default=0)
# #     entry_price = models.FloatField(null=True, blank=True)
# #     exit_price = models.FloatField(null=True, blank=True)
# #     entry_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
# #     exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
# #     pnl = models.FloatField(default=0.0)
# #     exit_reason = models.CharField(max_length=50, null=True, blank=True)
# #     is_cost_sl_enabled = models.BooleanField(default=False, verbose_name="Enable Cost SL")
# #     cost_sl_setting = models.CharField(max_length=10, choices=CSL_CHOICES, default='NONE', verbose_name="Cost SL Trigger")
# #     candle_ts = models.DateTimeField(null=True, blank=True, db_index=True)
# #     candle_open = models.FloatField(null=True, blank=True)
# #     candle_high = models.FloatField(null=True, blank=True)
# #     candle_low = models.FloatField(null=True, blank=True)
# #     candle_close = models.FloatField(null=True, blank=True)
# #     candle_volume = models.BigIntegerField(default=0)
# #     prev_day_high = models.FloatField(null=True, blank=True)
# #     volume_price = models.FloatField(null=True, blank=True)
# #     entry_level = models.FloatField(null=True, blank=True)
# #     stop_level = models.FloatField(null=True, blank=True)
# #     target_level = models.FloatField(default=0.0)
# #     status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='PENDING', db_index=True)
# #     created_at = models.DateTimeField(auto_now_add=True)
# #     updated_at = models.DateTimeField(auto_now=True)
# #     entry_time = models.DateTimeField(null=True, blank=True)
# #     exit_time = models.DateTimeField(null=True, blank=True)
# #     class Meta:
# #         ordering = ['-created_at']
# #         indexes = [models.Index(fields=['user', 'symbol', 'status']),]
# #     def __str__(self):
# #         return f"CB {self.symbol} {self.status} @ {self.entry_price or 'NA'}"

# # class LiveTrackedTrade(models.Model):
# #     user = models.ForeignKey(User, on_delete=models.CASCADE, limit_choices_to={'is_superuser': True})
# #     symbol = models.CharField(max_length=100)
# #     trade_type = models.CharField(max_length=10)
# #     option_type = models.CharField(max_length=2, blank=True, null=True)
# #     transaction_type = models.CharField(max_length=4, default='BUY')
# #     entry_price = models.FloatField()
# #     exit_price = models.FloatField(null=True, blank=True)
# #     status = models.CharField(max_length=20, default='LIVE_TRACKING')
# #     pnl = models.FloatField(default=0.0)
# #     entry_time = models.DateTimeField(auto_now_add=True)
# #     exit_time = models.DateTimeField(null=True, blank=True)
# #     exit_reason = models.CharField(max_length=50, blank=True, null=True)
# #     quantity = models.PositiveIntegerField(default=1)
# #     def __str__(self):
# #         return f"[Tracked] {self.user.username} - {self.symbol} - {self.status}"

# # class AlgoTrade(models.Model):
# #     account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='algotrades', null=True)
# #     symbol = models.CharField(max_length=50)
# #     transaction_type = models.CharField(max_length=4)
# #     quantity = models.PositiveIntegerField()
# #     filled_quantity = models.PositiveIntegerField(default=0)
# #     entry_price = models.FloatField()
# #     exit_price = models.FloatField(null=True, blank=True)
# #     status = models.CharField(max_length=20, default='PENDING_ENTRY', db_index=True)
# #     entry_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
# #     exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
# #     trade_type = models.CharField(max_length=10, default='CASH', db_index=True)
# #     strategy = models.CharField(max_length=50, default='', db_index=True, help_text="Trading strategy (e.g., 'RETEST_BREAKOUT')")
# #     entry_time = models.DateTimeField(auto_now_add=True)
# #     exit_time = models.DateTimeField(null=True, blank=True)
# #     pnl = models.FloatField(default=0.0)
# #     high_water_mark = models.FloatField(default=0.0)
# #     low_water_mark = models.FloatField(default=0.0)
# #     index_symbol = models.CharField(max_length=50, null=True, blank=True)
# #     index_at_entry = models.FloatField(null=True, blank=True)
# #     index_high_water_mark = models.FloatField(null=True, blank=True)
# #     index_low_water_mark = models.FloatField(null=True, blank=True)
# #     entry_chase_count = models.PositiveIntegerField(default=0)
# #     exit_chase_count = models.PositiveIntegerField(default=0)
# #     def __str__(self):
# #         return f"{self.transaction_type} {self.quantity} {self.symbol} @ {self.entry_price}"

# # class CustomAlgoInquiry(models.Model):
# #     email = models.EmailField()
# #     strategy_requirements = models.TextField()
# #     submitted_at = models.DateTimeField(auto_now_add=True)
# #     responded = models.BooleanField(default=False)
# #     def __str__(self):
# #         return f"Inquiry from {self.email} on {self.submitted_at.strftime('%Y-%m-%d')}"
# #     class Meta:
# #         verbose_name_plural = "Custom Algo Inquiries"

# # class IndexSymbol(models.Model):
# #     name = models.CharField(max_length=100, unique=True)
# #     def __str__(self):
# #         return self.name

# # class HistoricalData(models.Model):
# #     symbol = models.CharField(max_length=50, db_index=True)
# #     timestamp = models.DateTimeField(db_index=True)
# #     open = models.FloatField()
# #     high = models.FloatField()
# #     low = models.FloatField()
# #     close = models.FloatField()
# #     volume = models.PositiveIntegerField()
# #     class Meta:
# #         unique_together = ('symbol', 'timestamp')

# # class ChartinkStrategy(models.Model):
# #     DIRECTION_CHOICES = [('long', 'Long'),('short', 'Short'),]
# #     user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='chartink_strategies')
# #     strategy_name = models.CharField(max_length=100)
# #     direction = models.CharField(max_length=5, choices=DIRECTION_CHOICES, default='long')
# #     start_time = models.TimeField(default=time(9, 20))
# #     end_time = models.TimeField(default=time(15, 0))
# #     alert_name = models.CharField(max_length=100, blank=True, null=True, help_text="Optional: The exact name of the alert in Chartink.")
# #     gainer_loser_filter = models.BooleanField(default=True, verbose_name="Use Top Gainer/Loser Sector Filter")
# #     selected_indices = models.JSONField(default=list, blank=True)
# #     trade_capital = models.PositiveIntegerField(default=50000)
# #     total_trades_per_day = models.PositiveIntegerField(default=4)
# #     target_percentage = models.FloatField(default=2.0)
# #     stoploss_percentage = models.FloatField(default=1.0)
# #     trailing_stoploss_percentage = models.FloatField(default=0.5)
# #     index_exit_enabled = models.BooleanField(default=False, verbose_name="Enable Index-Based Exit")
# #     time_based_exit_minutes = models.PositiveIntegerField(blank=True, null=True, help_text="Optional: Exit trade automatically after this many minutes.")
# #     chartink_conditions = models.TextField(blank=True, null=True, help_text="The raw scanner conditions pasted from Chartink.")
# #     is_active = models.BooleanField(default=True, help_text="Denotes if the strategy is currently live and running.")
# #     created_at = models.DateTimeField(auto_now_add=True)
# #     def __str__(self):
# #         return f"{self.strategy_name} ({self.user.username})"
# #     class Meta:
# #         verbose_name = "Chartink Strategy"
# #         verbose_name_plural = "Chartink Strategies"

# # class CandleStick(models.Model):
# #     symbol = models.CharField(max_length=50, db_index=True)
# #     timeframe = models.PositiveIntegerField(db_index=True)
# #     timestamp = models.DateTimeField(db_index=True)
# #     open = models.FloatField()
# #     high = models.FloatField()
# #     low = models.FloatField()
# #     close = models.FloatField()
# #     class Meta:
# #         unique_together = ('symbol', 'timeframe', 'timestamp')

# # class UserSummary(User):
# #     class Meta:
# #         proxy = True
# #         verbose_name = 'User Trading Summary'
# #         verbose_name_plural = 'User Trading Summaries'

# # class BTSTWatchlist(models.Model):
# #     user = models.OneToOneField(User, on_delete=models.CASCADE, limit_choices_to={'is_superuser': True}, related_name='btst_watchlist')
# #     symbols = JSONField(default=list, help_text="A JSON list of stock symbols.")
# #     updated_at = models.DateTimeField(auto_now=True)
# #     def __str__(self):
# #         return f"{self.user.username}'s BTST Watchlist"

# # class BTSTLog(models.Model):
# #     LOG_STATUS_CHOICES = [('info', 'Info'),('success', 'Success'),('warning', 'Warning'),('error', 'Error'),]
# #     message = models.TextField()
# #     status = models.CharField(max_length=10, choices=LOG_STATUS_CHOICES, default='info')
# #     timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
# #     def __str__(self):
# #         return f"[{self.status.upper()}] {self.message}"
# #     class Meta:
# #         ordering = ['timestamp']

# from django.db import models
# from django.contrib.auth.models import User
# from django.utils import timezone
# from datetime import date, time
# from django_cryptography.fields import encrypt
# from django.db.models import JSONField
# from django.contrib.auth.hashers import make_password, check_password

# class UserProfile(models.Model):
#     user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
#     phone_number = models.CharField(max_length=15, unique=True)
#     def __str__(self):
#         return self.user.username

# class Course(models.Model):
#     title = models.CharField(max_length=200, unique=True)
#     description = models.TextField()
#     price = models.PositiveIntegerField(default=1500)
#     is_demo_course = models.BooleanField(default=False, help_text="New users get access to this course for free.")
#     def __str__(self):
#         return self.title

# class ClassRecording(models.Model):
#     course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='recordings')
#     title = models.CharField(max_length=200)
#     youtube_url = models.URLField()
#     created_at = models.DateTimeField(auto_now_add=True)
#     created_by = models.ForeignKey(User, on_delete=models.CASCADE)
#     def __str__(self):
#         return f"{self.course.title} - {self.title}"

# class UserBatch(models.Model):
#     name = models.CharField(max_length=100, unique=True, help_text="A unique name for the batch (e.g., 'Alpha Testers', 'Morning Trades').")
#     members = models.ManyToManyField(User, related_name='btst_batches', blank=True, limit_choices_to={'is_superuser': False})
#     created_at = models.DateTimeField(auto_now_add=True)
#     def __str__(self):
#         return f"Batch: {self.name}"

# class BTSTTrade(models.Model):
#     STATUS_CHOICES = [
#         ('PENDING_ENTRY', 'Pending Entry'),('OPEN', 'Open Position'),('PENDING_EXIT', 'Pending Exit'),('CLOSED', 'Closed'),('REJECTED_ENTRY', 'Rejected Entry'),('REJECTED_EXIT', 'Rejected Exit')
#     ]
#     account = models.ForeignKey('Account', on_delete=models.CASCADE, related_name='btst_trades', null=True)
#     symbol = models.CharField(max_length=50)
#     transaction_type = models.CharField(max_length=4)
#     quantity = models.PositiveIntegerField()
#     filled_quantity = models.PositiveIntegerField(default=0)
#     entry_price = models.FloatField(null=True, blank=True)
#     exit_price = models.FloatField(null=True, blank=True)
#     status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING_ENTRY', db_index=True)
#     entry_order_id = models.CharField(max_length=50, db_index=True, null=True, blank=True)
#     exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
#     entry_time = models.DateTimeField(auto_now_add=True)
#     exit_time = models.DateTimeField(null=True, blank=True)
#     pnl = models.FloatField(default=0.0)
#     batch = models.ForeignKey(UserBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name='trades')
#     def __str__(self):
#         return f"{self.transaction_type} {self.quantity} {self.symbol} for {self.account.user.username if self.account and self.account.user else 'Unknown'}"

# class Account(models.Model):
#     SECRET_QUESTION_CHOICES = [
#         ('pet', 'What was the name of your first pet?'),('city', 'In what city were you born?'),('mother', "What is your mother's maiden name?"),
#     ]
#     user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='accounts')
#     account_name = models.CharField(max_length=100, default='Unnamed Account')
#     api_key = encrypt(models.TextField(blank=True, null=True))
#     api_secret = encrypt(models.TextField(blank=True, null=True))
#     access_token = encrypt(models.TextField(blank=True, null=True))
#     is_master = models.BooleanField(default=False)
#     last_trade_date = models.DateField(default=date.today)
#     buy_trades_today = models.PositiveIntegerField(default=0)
#     sell_trades_today = models.PositiveIntegerField(default=0)
#     brokerage_points_per_trade = models.FloatField(default=40.0, verbose_name="Brokerage (Points)")
#     is_2fa_enabled = models.BooleanField(default=False)
#     trade_capital = models.PositiveIntegerField(default=10000, verbose_name="Manual Cash Capital")
#     manual_option_lots = models.PositiveIntegerField(default=1, verbose_name="Manual Option Lots")
#     manual_option_strike_percentage = models.FloatField(default=4.0, verbose_name="Manual Strike %")
#     is_option_trading_active = models.BooleanField(default=False, verbose_name="Enable Options Trading Engine")
#     option_wallet = models.PositiveIntegerField(default=150000, verbose_name="Options Wallet (₹)", help_text="Total capital limit for all option trades for the day.")
#     option_lots = models.PositiveIntegerField(default=1, verbose_name="Lots per Trade")
#     option_strike_percentage = models.FloatField(default=1.0, verbose_name="Strike Distance (%)", help_text="How far from the current price to select the strike.")
#     option_max_total_trades = models.PositiveIntegerField(default=10, verbose_name="Max Total Option Trades/Day")
#     option_max_call_trades = models.PositiveIntegerField(default=5, verbose_name="Max Call Trades/Day")
#     option_max_lot_size_limit = models.PositiveIntegerField(default=5000, verbose_name="Max Lot Size Limit", help_text="Ignore trades if the option lot size is greater than this value.")
#     option_max_put_trades = models.PositiveIntegerField(default=5, verbose_name="Max Put Trades/Day")
#     option_target_percentage = models.FloatField(default=50.0, verbose_name="Target (%)", help_text="Target profit in percentage of the premium.")
#     option_sl_percentage = models.FloatField(default=11.0, verbose_name="Stop Loss (%)", help_text="Stop loss in percentage of the premium.")
#     option_trailing_sl_percentage = models.FloatField(default=5.0, verbose_name="Trailing SL (%)", help_text="Trailing stop loss in percentage from the high.")
#     option_pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable P&L Based Exit")
#     option_pnl_profit_target = models.FloatField(default=10.0, verbose_name="Daily Profit Target (%)", help_text="Percentage of Options Wallet.")
#     option_pnl_stop_loss = models.FloatField(default=10.0, verbose_name="Daily Stop Loss (%)", help_text="Percentage of Options Wallet.")
#     option_trading_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Trading Start Time")
#     option_call_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Call Trades Start Time")
#     option_put_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Put Trades Start Time")
#     option_trading_end_time = models.TimeField(default=time(15, 0, 0), verbose_name="Trading End Time", help_text="No new trades will be placed after this time.")
#     option_use_sector_filter = models.BooleanField(default=False, help_text="Only trade option stocks from top-moving sectors.")
#     option_top_n_sectors = models.PositiveIntegerField(default=2, help_text="Number of top gaining/falling sectors to consider for options.")
#     option_gainer_change_threshold = models.FloatField(default=5.0, help_text="Max % change for a stock to be considered a CALL option candidate.")
#     option_loser_change_threshold = models.FloatField(default=-5.0, help_text="Min % change for a stock to be considered a PUT option candidate.")
#     option_per_trade_capital = models.PositiveIntegerField(default=30000,verbose_name="Per-trade Capital (₹)",help_text="If set, this value (INR) will be used to compute number of lots per trade ")
#     option_volatility_threshold = models.FloatField(default=0.0, verbose_name="Option Volatility Threshold (%)", help_text="Minimum stock volatility required for option entry (from stock_volatility_mapping).")
#     option_last_trade_date = models.DateField(default=date.today)
#     option_call_trades_today = models.PositiveIntegerField(default=0)
#     option_put_trades_today = models.PositiveIntegerField(default=0)
#     is_retest_active = models.BooleanField(default=False, verbose_name="Enable Retest Breakout Engine")
#     retest_capital = models.PositiveIntegerField(default=40000, verbose_name="Capital per Trade (₹)", help_text="Fixed per-trade capital for retest trades.")
#     retest_max_total_trades = models.PositiveIntegerField(default=12, verbose_name="Max Total Trades/Day", help_text="Total long + short trades (6 each).")
#     retest_max_buy_trades = models.PositiveIntegerField(default=6, verbose_name="Max Long Trades/Day")
#     retest_max_sell_trades = models.PositiveIntegerField(default=6, verbose_name="Max Short Trades/Day")
#     retest_trades_today = models.PositiveIntegerField(default=0)
#     retest_last_trade_date = models.DateField(default=date.today)
#     retest_timeframe = models.PositiveIntegerField(default=5, verbose_name="Candle Timeframe (mins)")
#     retest_start_time = models.TimeField(default=time(10, 30, 0), help_text="Trading starts at 10:30 AM IST.")
#     retest_end_time = models.TimeField(default=time(15, 20, 0), help_text="Market close.")
#     retest_target_percentage = models.FloatField(default=1.5, verbose_name="Target (%)")
#     retest_sl_percentage = models.FloatField(default=1.5, verbose_name="Stop Loss (%)", help_text="Uses day low for long, day high for short.")
#     retest_tsl_percentage = models.FloatField(default=1.5, verbose_name="Trailing SL (%)")
#     retest_pnl_exit_enabled = models.BooleanField(default=True, verbose_name="Enable P&L Based Exit", help_text="Exit all if net P&L >= 4% of per-trade capital.")
#     retest_pnl_profit_target = models.FloatField(default=4.0, verbose_name="Daily Profit Target (%)", help_text="Of per-trade capital.")
#     retest_pnl_stop_loss = models.FloatField(default=4.0, verbose_name="Daily Stop Loss (%)", help_text="Of per-trade capital (profit-only in engine).")
#     retest_use_sector_filter = models.BooleanField(default=True, verbose_name="Use Top Gainer Sector Filter", help_text="Scan top 3 gaining sectors for longs.")
#     retest_top_n_sectors = models.PositiveIntegerField(default=3, verbose_name="Top N Sectors to Scan")
#     retest_gainer_change_threshold = models.FloatField(default=0.0, verbose_name="Gainer Change Threshold (%)", help_text="No threshold in engine; kept for compatibility.")
#     retest_loser_change_threshold = models.FloatField(default=0.0, verbose_name="Loser Change Threshold (%)", help_text="No threshold in engine; kept for compatibility.")
#     retest_use_sharia_compliant_stocks = models.BooleanField(default=False, verbose_name="Use Sharia-Compliant Filter")
#     retest_per_index_trades = models.PositiveIntegerField(default=2, verbose_name="Trades per Index", help_text="Max 2 trades per index (long + short).")
#     retest_min_volume = models.PositiveIntegerField(default=2500, verbose_name="Minimum Volume for Entry")
#     is_btst_active = models.BooleanField(default=False, verbose_name="Enable BTST Trading")
#     btst_capital = models.PositiveIntegerField(default=15000, verbose_name="Capital per Trade (₹)")
#     btst_timeframe = models.CharField(max_length=10, verbose_name="Candle Timeframe", choices=[('1hour', '1 Hour'), ('1day', '1 Day'), ('1week', '1 Week')], default='1day')
#     btst_rsi_min = models.PositiveIntegerField(default=10, verbose_name="RSI Lower Limit (10-95)")
#     btst_rsi_max = models.PositiveIntegerField(default=95, verbose_name="RSI Upper Limit (10-95)")
#     btst_bollinger_upper_cross = models.BooleanField(default=False, verbose_name="Bollinger Band Upper Cross")
#     btst_bollinger_lower_cross = models.BooleanField(default=False, verbose_name="Bollinger Band Lower Cross")
#     btst_ltp_cross_resistance = models.BooleanField(default=False, verbose_name="LTP Crosses Old Resistance")
#     btst_adx_min = models.PositiveIntegerField(default=5, verbose_name="ADX Lower Limit (5-70)")
#     btst_adx_max = models.PositiveIntegerField(default=70, verbose_name="ADX Upper Limit (5-70)")
#     btst_consolidation_breakout = models.BooleanField(default=False, verbose_name="Consolidation Breakout")
    
#     # --- Cash Breakout Trading Engine Settings (Long) ---
#     is_breakout_cash_active = models.BooleanField(default=False, verbose_name="Enable Breakout Cash Trading (Long)")
#     breakout_per_trade_sl_amount = models.PositiveIntegerField(default=1000, verbose_name="Per Trade Max SL (₹)", help_text="Used to calculate quantity based on risk/SL level.")
#     breakout_volume_price_threshold = models.FloatField(default=10000000.0, verbose_name="Min Volume x Price (₹)", help_text="Minimum (Volume * Price) threshold for entry.")
#     breakout_max_total_trades = models.PositiveIntegerField(default=4, verbose_name="Max Total Trades/Day (Breakout)")
#     breakout_top_n_sectors = models.PositiveIntegerField(default=2, verbose_name="Top N Sectors to Scan for Breakout")
#     breakout_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Trading Start Time")
#     breakout_end_time = models.TimeField(default=time(15, 0, 0), verbose_name="Trading End Time", help_text="No new entries will be placed after this time.")
#     breakout_entry_end_time = models.TimeField(default=time(10, 30, 0), verbose_name="Entry End Time", help_text="New trade scanning stops after this time.")
#     breakout_use_sector_filter = models.BooleanField(default=True, verbose_name="Use Top N Sector Filter")
#     breakout_pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable Daily P&L Exit (₹)")
#     breakout_pnl_profit_target_amount = models.FloatField(default=5000.00, verbose_name="Daily Profit Target (₹)")
#     breakout_pnl_stop_loss_amount = models.FloatField(default=5000.00, verbose_name="Daily Stop Loss (₹)")
#     # cost_sl_enabled and cost_sl_trigger_percentage removed as per request.
    
#     # --- NEW: Cash Breakdown Trading Engine Settings (Short) ---
#     is_breakdown_cash_active = models.BooleanField(default=False, verbose_name="Enable Breakdown Cash Trading (Short)")
#     breakdown_per_trade_sl_amount = models.PositiveIntegerField(default=1000, verbose_name="Short Per Trade Max SL (₹)", help_text="Used to calculate quantity based on risk/SL level.")
#     breakdown_volume_price_threshold = models.FloatField(default=10000000.0, verbose_name="Short Min Volume x Price (₹)", help_text="Minimum (Volume * Price) threshold for entry.")
#     breakdown_max_total_trades = models.PositiveIntegerField(default=4, verbose_name="Max Total Trades/Day (Breakdown)")
#     breakdown_top_n_sectors = models.PositiveIntegerField(default=2, verbose_name="Short Top N Sectors to Scan")
#     breakdown_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Short Trading Start Time")
#     breakdown_end_time = models.TimeField(default=time(15, 0, 0), verbose_name="Short Trading End Time")
#     breakdown_entry_end_time = models.TimeField(default=time(10, 30, 0), verbose_name="Short Entry End Time")
#     breakdown_use_sector_filter = models.BooleanField(default=True, verbose_name="Short Use Top N Sector Filter")
#     breakdown_pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Short Enable Daily P&L Exit (₹)")
#     breakdown_pnl_profit_target_amount = models.FloatField(default=5000.00, verbose_name="Short Daily Profit Target (₹)")
#     breakdown_pnl_stop_loss_amount = models.FloatField(default=5000.00, verbose_name="Short Daily Stop Loss (₹)")
    
#     subscription_expiry = models.DateTimeField(null=True, blank=True)
#     telegram_bot_token = models.CharField(max_length=100, blank=True, null=True)
#     telegram_chat_id = models.CharField(max_length=100, blank=True, null=True)
#     cash_target_percentage = models.FloatField(default=5.0)
#     cash_sl_percentage = models.FloatField(default=2.0)
#     telegram_option_target_percentage = models.FloatField(default=80.0, verbose_name="Telegram Option Target %")
#     telegram_option_sl_percentage = models.FloatField(default=20.0, verbose_name="Telegram Option SL %")
#     is_algotrading_active = models.BooleanField(default=False, help_text="Enable the automated trading bot for this account.")
#     pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable P&L Based Exit")
#     pnl_profit_target_percentage = models.FloatField(default=2.0, verbose_name="Profit Target (%)")
#     pnl_stoploss_percentage = models.FloatField(default=1.5, verbose_name="Stop Loss (%)")
#     algotrading_capital = models.PositiveIntegerField(default=10000, help_text="Capital per trade for this account's bot.")
#     algotrading_target_percentage = models.FloatField(default=2.0)
#     algotrading_stoploss_percentage = models.FloatField(default=1.0)
#     algotrading_trailing_stoploss_long_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Long (%)")
#     algotrading_trailing_stoploss_short_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Short (%)")
#     enforce_full_order = models.BooleanField(default=True, verbose_name="Enforce Full Order Execution", help_text="If enabled, partially filled orders will be squared off immediately.")
#     algotrading_volume = models.PositiveIntegerField(
#         default=2500, 
#         verbose_name="Minimum Volume for Entry", 
#         help_text="Minimum trade volume required for a stock to be considered for entry."
#     )
#     volatility_threshold = models.FloatField(
#         default=0.0, 
#         verbose_name="Volatility Threshold (%)", 
#         help_text="Minimum stock volatility required for entry (from stock_volatility_mapping)."
#     )
#     stock_price_start_range = models.DecimalField(
#         max_digits=10, decimal_places=2, default=50.00, 
#         verbose_name="Min Stock Price (₹)"
#     )
#     stock_price_end_range = models.DecimalField(
#         max_digits=10, decimal_places=2, default=5000.00, 
#         verbose_name="Max Stock Price (₹)"
#     )
#     max_total_trades_per_day = models.PositiveIntegerField(default=4)
#     max_buy_trades_per_day = models.PositiveIntegerField(default=2)
#     max_sell_trades_per_day = models.PositiveIntegerField(default=2)
#     top_n_candidates = models.PositiveIntegerField(default=10, help_text="Number of top gainers/losers to consider.")
#     gainer_change_threshold = models.FloatField(default=5.0, help_text="Max % change for a stock to be considered a buy candidate.")
#     loser_change_threshold = models.FloatField(default=-5.0, help_text="Min % change for a stock to be considered a sell candidate.")
#     max_breakout_enabled = models.BooleanField(
#         default=False, 
#         verbose_name="Enable Max Breakout/Fall Selection",
#         help_text="If enabled with Intra-Sector Filter, only the single top gainer/loser from the selected sectors is traded, bypassing the Open=High/Low check if the change is below 4% (Long) or above -4% (Short)."
#     )
#     pct_change_long_tolerance_band_enabled = models.BooleanField(
#         default=False, 
#         verbose_name="Enable Long Tolerance (Open/Low)",
#         help_text="If enabled, bypass Open==Low and check if |Open - Low| <= 0.08% * Open for long trades."
#     )
#     pct_change_short_tolerance_band_enabled = models.BooleanField(
#         default=False, 
#         verbose_name="Enable Short Tolerance (Open/High)",
#         help_text="If enabled, bypass Open==High and check if |Open - High| <= 0.08% * Open for short trades."
#     )
#     intra_sector_filter_enabled = models.BooleanField(
#         default=False, 
#         verbose_name="Enable Intra-Sector Stock Selection",
#         help_text="If enabled, scan all stocks in top N sectors instead of filtering overall movers."
#     )
#     use_sharia_compliant_stocks = models.BooleanField(
#         default=False,
#         verbose_name="Use Sharia-Compliant Stock Filter",
#         help_text="Only trade stocks from the pre-defined Sharia-compliant list."
#     )
#     use_sector_filter = models.BooleanField(default=False, help_text="Only trade stocks from top-moving sectors.")
#     top_n_sectors = models.PositiveIntegerField(default=2, help_text="Number of top gaining/falling sectors to consider.")
#     long_entry_requires_day_high_break = models.BooleanField(
#             default=True,
#             verbose_name="Require day-high break for long entry",
#             help_text="If enabled, long entries require LTP >= day high; otherwise skip day-high check."
#         )
#     short_entry_requires_day_low_break = models.BooleanField(
#         default=True,
#         verbose_name="Require day-low break for short entry",
#         help_text="If enabled, short entries require LTP <= day low; otherwise skip day-low check."
#     )
#     pdh_break_entry_enabled = models.BooleanField(
#         default=False,
#         verbose_name="Enable PDH Break Entry OR Logic (Long)",
#         help_text="If enabled, a long entry is triggered if LTP breaks Current Day High OR Previous Day High."
#     )
#     pdl_break_entry_enabled = models.BooleanField(
#         default=False,
#         verbose_name="Enable PDL Break Entry OR Logic (Short)",
#         help_text="If enabled, a short entry is triggered if LTP breaks Current Day Low OR Previous Day Low."
#     )
#     volume_price_accumulation_enabled = models.BooleanField(
#         default=False,
#         verbose_name="Enable Dynamic Volume Accumulation Filter",
#         help_text="If enabled, Money Power (Volume * LTP) must meet a time-scaled threshold."
#         )
#     volume_price_accumulation_multiplier = models.PositiveIntegerField(
#         default=10000000,
#         verbose_name="Money Power Multiplier (₹/min)",
#         help_text="Base accumulation requirement per minute elapsed since 9:15 AM."
#         )
#     trade_entry_end_time = models.TimeField(
#             null=True,
#             blank=True,
#             verbose_name="Trade Entry End Time",
#             help_text="If set, no new entries (long/short) will be placed after this time. Falls back to trading_end_time when null."
#         )
#     open_high_difference_threshold_enabled = models.BooleanField(
#             default=False,
#             verbose_name="Enable Open-High Difference Filter (Long)",
#             help_text="If enabled: only consider long entries when (high - open)/open * 100 <= open_high_low_threshold_percentage."
#         )
#     open_low_difference_threshold_enabled = models.BooleanField(
#             default=False,
#             verbose_name="Enable Open-Low Difference Filter (Short)",
#             help_text="If enabled: only consider short entries when (low - open)/open * 100 >= -open_high_low_threshold_percentage "
#                     "(i.e. stock has NOT already fallen more than threshold below open)."
#         )
#     open_high_low_threshold_percentage = models.FloatField(
#             default=1.0,
#             verbose_name="Open–High/Low Threshold (%)",
#             help_text="Used when open_high/low difference filters are enabled. Example: 1.0 for 1%."
#         )
#     # cost_sl_enabled and cost_sl_trigger_percentage removed
#     money_power_filter_enabled = models.BooleanField(
#         default=False, 
#         verbose_name="Enable Money Power Filter",
#         help_text="If enabled, entry is only taken if (Volume * LTP) > Threshold."
#     )
#     money_power_threshold = models.PositiveBigIntegerField(
#         default=10000000, 
#         verbose_name="Money Power Threshold (₹)",
#         help_text="Minimum value of (Volume * Price) required for entry."
#     )
#     trading_start_time = models.TimeField(default=time(9, 15, 0))
#     trading_end_time = models.TimeField(default=time(15, 15, 0))
#     long_entry_start_time = models.TimeField(default=time(9, 15, 10))
#     short_entry_start_time = models.TimeField(default=time(9, 15, 0))
#     use_index_exit = models.BooleanField(default=False, help_text="Exit trades based on index performance instead of stock performance.")
#     index_target_percentage = models.FloatField(default=1.0)
#     index_stoploss_percentage = models.FloatField(default=0.5)
#     index_trailing_stoploss_long_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Long (%)")
#     index_trailing_stoploss_short_percentage = models.FloatField(default=0.5, verbose_name="Trailing SL Long (%)")
#     dashboard_expiry = models.DateTimeField(null=True, blank=True)
#     algotrading_expiry = models.DateTimeField(null=True, blank=True)
#     chartink_algo_expiry = models.DateTimeField(null=True, blank=True)
#     full_course_expiry = models.DateTimeField(null=True, blank=True)
#     purchased_courses = models.ManyToManyField(Course, blank=True)
#     secret_question = models.CharField(max_length=255, choices=SECRET_QUESTION_CHOICES, blank=True, null=True)
#     secret_answer_hash = models.CharField(max_length=128, null=True, blank=True)
#     secret_phrase = encrypt(models.TextField(null=True, blank=True))
#     def set_secret_phrase(self, raw_phrase):
#         self.secret_phrase = make_password(raw_phrase)
#     def check_secret_phrase(self, raw_phrase):
#         return check_password(raw_phrase, self.secret_phrase)
#     def set_secret_answer(self, raw_answer):
#         self.secret_answer = make_password(raw_answer)
#     def check_secret_answer(self, raw_answer):
#         if not self.secret_answer:
#             return False
#         return check_password(raw_answer, self.secret_answer)
#     def __str__(self):
#         return f"{self.user.username} - {self.account_name}"
#     @property
#     def is_subscription_active(self):
#         if self.user.is_superuser:
#             return True
#         if self.subscription_expiry:
#             return timezone.now() < self.subscription_expiry
#         return False
#     @property
#     def days_until_expiry(self):
#         if self.subscription_expiry and self.is_subscription_active:
#             return (self.subscription_expiry - timezone.now()).days
#         return 0

# class LicenseKey(models.Model):
#     PLAN_CHOICES = [('individual', 'Individual Course'),('basic', 'Basic Full Course'),('premium', 'Premium Full Course'),('one_to_one', 'One-to-One Mentorship'),]
#     key = models.CharField(max_length=100, unique=True)
#     plan_type = models.CharField(max_length=20, choices=PLAN_CHOICES, default='individual')
#     course = models.ForeignKey(Course, on_delete=models.SET_NULL, null=True, blank=True, help_text="Select if this is an individual course key.")
#     dashboard_duration = models.PositiveIntegerField(default=30, help_text="Access to dashboard and all scanners.")
#     algotrading_duration = models.PositiveIntegerField(default=7, help_text="Access to the main algotrading bot.")
#     chartink_algo_duration = models.PositiveIntegerField(default=0, help_text="Access to the Chartink algo feature.")
#     is_used = models.BooleanField(default=False)
#     used_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
#     created_at = models.DateTimeField(auto_now_add=True)
#     def __str__(self):
#         return f"{self.get_plan_type_display()} - {self.key}"

# class Trade(models.Model):
#     account = models.ForeignKey(Account, on_delete=models.CASCADE)
#     symbol = models.CharField(max_length=100)
#     transaction_type = models.CharField(max_length=4)
#     trade_type = models.CharField(max_length=10)
#     quantity = models.IntegerField()
#     entry_price = models.FloatField(null=True, blank=True)
#     entry_order_id = models.CharField(max_length=100, null=True, blank=True, db_index=True)
#     exit_order_id = models.CharField(max_length=100, null=True, blank=True, db_index=True)
#     exit_price = models.FloatField(null=True, blank=True)
#     status = models.CharField(max_length=20)
#     timestamp = models.DateTimeField(auto_now_add=True)
#     trade_group_id = models.CharField(max_length=100, null=True, blank=True)
#     def __str__(self):
#         return f"{self.account.account_name} - {self.symbol} - {self.status}"

# class SimulationTrade(models.Model):
#     user = models.ForeignKey(User, on_delete=models.CASCADE)
#     symbol = models.CharField(max_length=100)
#     option_type = models.CharField(max_length=2)
#     entry_price = models.FloatField()
#     exit_price = models.FloatField(null=True, blank=True)
#     status = models.CharField(max_length=20)
#     pnl = models.FloatField(default=0)
#     entry_time = models.DateTimeField(auto_now_add=True)
#     exit_time = models.DateTimeField(null=True, blank=True)
#     exit_reason = models.CharField(max_length=50, null=True, blank=True)
#     high_water_mark = models.FloatField(default=0)
#     lot_size = models.IntegerField(default=1)
#     investment_amount = models.FloatField(default=0.0)
#     target_price = models.FloatField(default=0.0)
#     stop_loss_price = models.FloatField(default=0.0)
#     trailing_stop_loss_price = models.FloatField(default=0.0)
#     def __str__(self):
#         return f"{self.user.username} - {self.symbol} - {self.status}"

# class CashBreakoutTrade(models.Model):
#     # CSL_CHOICES removed as Cost SL is removed
#     STATUS_CHOICES = [('PENDING', 'Pending Trigger'),('PENDING_ENTRY', 'Pending Broker Entry'),('OPEN', 'Open Position'),('PENDING_EXIT', 'Pending Broker Exit'),('CLOSED', 'Closed'),('EXPIRED', 'Expired/Timeout'),('FAILED_ENTRY', 'Entry Failed'),('FAILED_EXIT', 'Exit Failed'),]
#     exiting_trades_set = "cb_exiting_trades"
#     user = models.ForeignKey(User, on_delete=models.CASCADE, db_index=True)
#     account = models.ForeignKey('Account', on_delete=models.CASCADE, related_name='cash_breakout_trades',null=True)
#     symbol = models.CharField(max_length=50, db_index=True)
#     quantity = models.IntegerField(null=True, blank=True, default=0)
#     entry_price = models.FloatField(null=True, blank=True)
#     exit_price = models.FloatField(null=True, blank=True)
#     entry_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
#     exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
#     pnl = models.FloatField(default=0.0)
#     exit_reason = models.CharField(max_length=50, null=True, blank=True)
#     # is_cost_sl_enabled and cost_sl_setting removed as per request.
#     candle_ts = models.DateTimeField(null=True, blank=True, db_index=True)
#     candle_open = models.FloatField(null=True, blank=True)
#     candle_high = models.FloatField(null=True, blank=True)
#     candle_low = models.FloatField(null=True, blank=True)
#     candle_close = models.FloatField(null=True, blank=True)
#     candle_volume = models.BigIntegerField(default=0)
#     prev_day_high = models.FloatField(null=True, blank=True)
#     volume_price = models.FloatField(null=True, blank=True)
#     entry_level = models.FloatField(null=True, blank=True)
#     stop_level = models.FloatField(null=True, blank=True)
#     target_level = models.FloatField(default=0.0)
#     status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='PENDING', db_index=True)
#     created_at = models.DateTimeField(auto_now_add=True)
#     updated_at = models.DateTimeField(auto_now=True)
#     entry_time = models.DateTimeField(null=True, blank=True)
#     exit_time = models.DateTimeField(null=True, blank=True)
#     class Meta:
#         ordering = ['-created_at']
#         indexes = [models.Index(fields=['user', 'symbol', 'status']),]
#     def __str__(self):
#         return f"CB {self.symbol} {self.status} @ {self.entry_price or 'NA'}"

# # --- NEW: Cash Breakdown Trade (Short Sell Engine) ---
# class CashBreakdownTrade(models.Model):
#     STATUS_CHOICES = [('PENDING', 'Pending Trigger'),('PENDING_ENTRY', 'Pending Broker Entry'),('OPEN', 'Open Position'),('PENDING_EXIT', 'Pending Broker Exit'),('CLOSED', 'Closed'),('EXPIRED', 'Expired/Timeout'),('FAILED_ENTRY', 'Entry Failed'),('FAILED_EXIT', 'Exit Failed'),]
#     exiting_trades_set = "cbd_exiting_trades"
#     user = models.ForeignKey(User, on_delete=models.CASCADE, db_index=True)
#     account = models.ForeignKey('Account', on_delete=models.CASCADE, related_name='cash_breakdown_trades',null=True)
#     symbol = models.CharField(max_length=50, db_index=True)
#     quantity = models.IntegerField(null=True, blank=True, default=0)
#     entry_price = models.FloatField(null=True, blank=True)
#     exit_price = models.FloatField(null=True, blank=True)
#     entry_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
#     exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
#     pnl = models.FloatField(default=0.0)
#     exit_reason = models.CharField(max_length=50, null=True, blank=True)
#     candle_ts = models.DateTimeField(null=True, blank=True, db_index=True)
#     candle_open = models.FloatField(null=True, blank=True)
#     candle_high = models.FloatField(null=True, blank=True)
#     candle_low = models.FloatField(null=True, blank=True)
#     candle_close = models.FloatField(null=True, blank=True)
#     candle_volume = models.BigIntegerField(default=0)
#     prev_day_low = models.FloatField(null=True, blank=True) # Note: Used prev_day_low instead of high
#     volume_price = models.FloatField(null=True, blank=True)
#     entry_level = models.FloatField(null=True, blank=True)
#     stop_level = models.FloatField(null=True, blank=True)
#     target_level = models.FloatField(default=0.0)
#     status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='PENDING', db_index=True)
#     created_at = models.DateTimeField(auto_now_add=True)
#     updated_at = models.DateTimeField(auto_now=True)
#     entry_time = models.DateTimeField(null=True, blank=True)
#     exit_time = models.DateTimeField(null=True, blank=True)
#     class Meta:
#         ordering = ['-created_at']
#         indexes = [models.Index(fields=['user', 'symbol', 'status']),]
#     def __str__(self):
#         return f"CBD {self.symbol} {self.status} @ {self.entry_price or 'NA'}"
# # --- END NEW MODEL ---

# class LiveTrackedTrade(models.Model):
#     user = models.ForeignKey(User, on_delete=models.CASCADE, limit_choices_to={'is_superuser': True})
#     symbol = models.CharField(max_length=100)
#     trade_type = models.CharField(max_length=10)
#     option_type = models.CharField(max_length=2, blank=True, null=True)
#     transaction_type = models.CharField(max_length=4, default='BUY')
#     entry_price = models.FloatField()
#     exit_price = models.FloatField(null=True, blank=True)
#     status = models.CharField(max_length=20, default='LIVE_TRACKING')
#     pnl = models.FloatField(default=0.0)
#     entry_time = models.DateTimeField(auto_now_add=True)
#     exit_time = models.DateTimeField(null=True, blank=True)
#     exit_reason = models.CharField(max_length=50, blank=True, null=True)
#     quantity = models.PositiveIntegerField(default=1)
#     def __str__(self):
#         return f"[Tracked] {self.user.username} - {self.symbol} - {self.status}"

# class AlgoTrade(models.Model):
#     account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='algotrades', null=True)
#     symbol = models.CharField(max_length=50)
#     transaction_type = models.CharField(max_length=4)
#     quantity = models.PositiveIntegerField()
#     filled_quantity = models.PositiveIntegerField(default=0)
#     entry_price = models.FloatField()
#     exit_price = models.FloatField(null=True, blank=True)
#     status = models.CharField(max_length=20, default='PENDING_ENTRY', db_index=True)
#     entry_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
#     exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
#     trade_type = models.CharField(max_length=10, default='CASH', db_index=True)
#     strategy = models.CharField(max_length=50, default='', db_index=True, help_text="Trading strategy (e.g., 'RETEST_BREAKOUT')")
#     entry_time = models.DateTimeField(auto_now_add=True)
#     exit_time = models.DateTimeField(null=True, blank=True)
#     pnl = models.FloatField(default=0.0)
#     high_water_mark = models.FloatField(default=0.0)
#     low_water_mark = models.FloatField(default=0.0)
#     index_symbol = models.CharField(max_length=50, null=True, blank=True)
#     index_at_entry = models.FloatField(null=True, blank=True)
#     index_high_water_mark = models.FloatField(null=True, blank=True)
#     index_low_water_mark = models.FloatField(null=True, blank=True)
#     entry_chase_count = models.PositiveIntegerField(default=0)
#     exit_chase_count = models.PositiveIntegerField(default=0)
#     def __str__(self):
#         return f"{self.transaction_type} {self.quantity} {self.symbol} @ {self.entry_price}"

# class CustomAlgoInquiry(models.Model):
#     email = models.EmailField()
#     strategy_requirements = models.TextField()
#     submitted_at = models.DateTimeField(auto_now_add=True)
#     responded = models.BooleanField(default=False)
#     def __str__(self):
#         return f"Inquiry from {self.email} on {self.submitted_at.strftime('%Y-%m-%d')}"
#     class Meta:
#         verbose_name_plural = "Custom Algo Inquiries"

# class IndexSymbol(models.Model):
#     name = models.CharField(max_length=100, unique=True)
#     def __str__(self):
#         return self.name

# class HistoricalData(models.Model):
#     symbol = models.CharField(max_length=50, db_index=True)
#     timestamp = models.DateTimeField(db_index=True)
#     open = models.FloatField()
#     high = models.FloatField()
#     low = models.FloatField()
#     close = models.FloatField()
#     volume = models.PositiveIntegerField()
#     class Meta:
#         unique_together = ('symbol', 'timestamp')

# class ChartinkStrategy(models.Model):
#     DIRECTION_CHOICES = [('long', 'Long'),('short', 'Short'),]
#     user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='chartink_strategies')
#     strategy_name = models.CharField(max_length=100)
#     direction = models.CharField(max_length=5, choices=DIRECTION_CHOICES, default='long')
#     start_time = models.TimeField(default=time(9, 20))
#     end_time = models.TimeField(default=time(15, 0))
#     alert_name = models.CharField(max_length=100, blank=True, null=True, help_text="Optional: The exact name of the alert in Chartink.")
#     gainer_loser_filter = models.BooleanField(default=True, verbose_name="Use Top Gainer/Loser Sector Filter")
#     selected_indices = models.JSONField(default=list, blank=True)
#     trade_capital = models.PositiveIntegerField(default=50000)
#     total_trades_per_day = models.PositiveIntegerField(default=4)
#     target_percentage = models.FloatField(default=2.0)
#     stoploss_percentage = models.FloatField(default=1.0)
#     trailing_stoploss_percentage = models.FloatField(default=0.5)
#     index_exit_enabled = models.BooleanField(default=False, verbose_name="Enable Index-Based Exit")
#     time_based_exit_minutes = models.PositiveIntegerField(blank=True, null=True, help_text="Optional: Exit trade automatically after this many minutes.")
#     chartink_conditions = models.TextField(blank=True, null=True, help_text="The raw scanner conditions pasted from Chartink.")
#     is_active = models.BooleanField(default=True, help_text="Denotes if the strategy is currently live and running.")
#     created_at = models.DateTimeField(auto_now_add=True)
#     def __str__(self):
#         return f"{self.strategy_name} ({self.user.username})"
#     class Meta:
#         verbose_name = "Chartink Strategy"
#         verbose_name_plural = "Chartink Strategies"

# class CandleStick(models.Model):
#     symbol = models.CharField(max_length=50, db_index=True)
#     timeframe = models.PositiveIntegerField(db_index=True)
#     timestamp = models.DateTimeField(db_index=True)
#     open = models.FloatField()
#     high = models.FloatField()
#     low = models.FloatField()
#     close = models.FloatField()
#     class Meta:
#         unique_together = ('symbol', 'timeframe', 'timestamp')

# class UserSummary(User):
#     class Meta:
#         proxy = True
#         verbose_name = 'User Trading Summary'
#         verbose_name_plural = 'User Trading Summaries'

# class BTSTWatchlist(models.Model):
#     user = models.OneToOneField(User, on_delete=models.CASCADE, limit_choices_to={'is_superuser': True}, related_name='btst_watchlist')
#     symbols = JSONField(default=list, help_text="A JSON list of stock symbols.")
#     updated_at = models.DateTimeField(auto_now=True)
#     def __str__(self):
#         return f"{self.user.username}'s BTST Watchlist"

# class BTSTLog(models.Model):
#     LOG_STATUS_CHOICES = [('info', 'Info'),('success', 'Success'),('warning', 'Warning'),('error', 'Error'),]
#     message = models.TextField()
#     status = models.CharField(max_length=10, choices=LOG_STATUS_CHOICES, default='info')
#     timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
#     def __str__(self):
#         return f"[{self.status.upper()}] {self.message}"
#     class Meta:
#         ordering = ['timestamp']

from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta
from django.contrib.auth.hashers import make_password, check_password
from datetime import date, timedelta, time
from django_cryptography.fields import encrypt
from django.db.models import JSONField

class UserProfile(models.Model):
    """
    Extends the default User model to store additional information, such as the phone number.
    This uses a OneToOneField to ensure each User has exactly one UserProfile.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    phone_number = models.CharField(max_length=15, unique=True)

    def __str__(self):
        return self.user.username

class Course(models.Model):
    """Represents a single course in the academy."""
    title = models.CharField(max_length=200, unique=True)
    description = models.TextField()
    price = models.PositiveIntegerField(default=1500)
    is_demo_course = models.BooleanField(default=False, help_text="New users get access to this course for free.")

    def __str__(self):
        return self.title

class ClassRecording(models.Model):
    """A video recording that belongs to a specific course."""
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='recordings')
    title = models.CharField(max_length=200)
    youtube_url = models.URLField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.CASCADE)

    def __str__(self):
        return f"{self.course.title} - {self.title}"

# --- NEW: Model for BTST User Batches ---
class UserBatch(models.Model):
    """
    A batch is a group of regular users who will receive the same BTST trades.
    This model allows the superuser to manage user groups for trade execution.
    """
    name = models.CharField(max_length=100, unique=True, help_text="A unique name for the batch (e.g., 'Alpha Testers', 'Morning Trades').")
    members = models.ManyToManyField(User, related_name='btst_batches', blank=True, limit_choices_to={'is_superuser': False})
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"Batch: {self.name}"

# --- UPDATED: Model for BTST Trades with Reconciliation Statuses ---
class BTSTTrade(models.Model):
    """
    Represents a single BTST trade executed by the engine.
    The status field is crucial for the reconciliation process.
    """
    STATUS_CHOICES = [
        ('PENDING_ENTRY', 'Pending Entry'),
        ('OPEN', 'Open Position'),
        ('PENDING_EXIT', 'Pending Exit'),
        ('CLOSED', 'Closed'),
        ('REJECTED_ENTRY', 'Rejected Entry'),
        ('REJECTED_EXIT', 'Rejected Exit')
    ]

    account = models.ForeignKey('Account', on_delete=models.CASCADE, related_name='btst_trades', null=True)
    symbol = models.CharField(max_length=50)
    transaction_type = models.CharField(max_length=4) # 'BUY' or 'SELL'
    quantity = models.PositiveIntegerField()
    filled_quantity = models.PositiveIntegerField(default=0) # New field to handle partial fills
    entry_price = models.FloatField(null=True, blank=True)
    exit_price = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING_ENTRY', db_index=True)
    entry_order_id = models.CharField(max_length=50, db_index=True, null=True, blank=True)
    exit_order_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    pnl = models.FloatField(default=0.0)
    
    # Store the ID of the batch that initiated this trade
    batch = models.ForeignKey(UserBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name='trades')
    
    def __str__(self):
        return f"{self.transaction_type} {self.quantity} {self.symbol} for {self.account.user.username}"

class Account(models.Model):
    SECRET_QUESTION_CHOICES = [
        ('pet', 'What was the name of your first pet?'),
        ('city', 'In what city were you born?'),
        ('mother', "What is your mother's maiden name?"),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='accounts')
    account_name = models.CharField(max_length=100, default='Unnamed Account')
    # Correctly use encrypt() with TextField for unlimited length and allow nulls
    api_key = encrypt(models.TextField(blank=True, null=True))
    api_secret = encrypt(models.TextField(blank=True, null=True))
    access_token = encrypt(models.TextField(blank=True, null=True))
    is_master = models.BooleanField(default=False)
    is_algotrading_active = models.BooleanField(default=False, help_text="Enable the automated trading bot for this account.")
    last_trade_date = models.DateField(default=date.today)
    buy_trades_today = models.PositiveIntegerField(default=0)
    sell_trades_today = models.PositiveIntegerField(default=0)
    pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable P&L Based Exit")
    pnl_profit_target_percentage = models.FloatField(default=2.0, verbose_name="Profit Target (%)")
    pnl_stoploss_percentage = models.FloatField(default=1.5, verbose_name="Stop Loss (%)")
    brokerage_points_per_trade = models.FloatField(default=40.0, verbose_name="Brokerage (Points)")
    is_2fa_enabled = models.BooleanField(default=False)

    # Manual Dashboard Trading Settings
    trade_capital = models.PositiveIntegerField(default=10000, verbose_name="Manual Cash Capital")
    manual_option_lots = models.PositiveIntegerField(default=1, verbose_name="Manual Option Lots")
    manual_option_strike_percentage = models.FloatField(default=4.0, verbose_name="Manual Strike %")
    
    # Options Trading Engine Settings
    is_option_trading_active = models.BooleanField(default=False, verbose_name="Enable Options Trading Engine")
    option_wallet = models.PositiveIntegerField(default=150000, verbose_name="Options Wallet (₹)", help_text="Total capital limit for all option trades for the day.")
    option_lots = models.PositiveIntegerField(default=1, verbose_name="Lots per Trade")
    option_strike_percentage = models.FloatField(default=1.0, verbose_name="Strike Distance (%)", help_text="How far from the current price to select the strike.")
    option_max_total_trades = models.PositiveIntegerField(default=10, verbose_name="Max Total Option Trades/Day")
    option_max_call_trades = models.PositiveIntegerField(default=5, verbose_name="Max Call Trades/Day")
    option_max_lot_size_limit = models.PositiveIntegerField(default=5000, verbose_name="Max Lot Size Limit", help_text="Ignore trades if the option lot size is greater than this value.")
    option_max_put_trades = models.PositiveIntegerField(default=5, verbose_name="Max Put Trades/Day")
    option_target_percentage = models.FloatField(default=50.0, verbose_name="Target (%)", help_text="Target profit in percentage of the premium.")
    option_sl_percentage = models.FloatField(default=11.0, verbose_name="Stop Loss (%)", help_text="Stop loss in percentage of the premium.")
    option_trailing_sl_percentage = models.FloatField(default=5.0, verbose_name="Trailing SL (%)", help_text="Trailing stop loss in percentage from the high.")
    option_pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable P&L Based Exit")
    option_pnl_profit_target = models.FloatField(default=10.0, verbose_name="Daily Profit Target (%)", help_text="Percentage of Options Wallet.")
    option_pnl_stop_loss = models.FloatField(default=10.0, verbose_name="Daily Stop Loss (%)", help_text="Percentage of Options Wallet.")
    option_trading_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Trading Start Time")
    option_call_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Call Trades Start Time")
    option_put_start_time = models.TimeField(default=time(9, 20, 0), verbose_name="Put Trades Start Time")
    option_trading_end_time = models.TimeField(default=time(15, 0, 0), verbose_name="Trading End Time", help_text="No new trades will be placed after this time.")
    option_use_sector_filter = models.BooleanField(default=False, help_text="Only trade option stocks from top-moving sectors.")
    option_top_n_sectors = models.PositiveIntegerField(default=2, help_text="Number of top gaining/falling sectors to consider for options.")
    option_gainer_change_threshold = models.FloatField(default=5.0, help_text="Max % change for a stock to be considered a CALL option candidate.")
    option_loser_change_threshold = models.FloatField(default=-5.0, help_text="Min % change for a stock to be considered a PUT option candidate.")

    # Persistent Option Trade Counts
    option_last_trade_date = models.DateField(default=date.today)
    option_call_trades_today = models.PositiveIntegerField(default=0)
    option_put_trades_today = models.PositiveIntegerField(default=0)
    # --- NEW: Retest Breakout Engine Settings ---
    is_retest_active = models.BooleanField(default=False, verbose_name="Enable Retest Breakout Engine")
    retest_capital = models.PositiveIntegerField(default=25000, verbose_name="Capital per Trade (₹)")
    retest_max_total_trades = models.PositiveIntegerField(default=3, verbose_name="Max Total Trades/Day")
    retest_max_buy_trades = models.PositiveIntegerField(default=3, verbose_name="Max Buy Trades/Day") # Retest engine is only for long trades
    retest_trades_today = models.PositiveIntegerField(default=0)
    retest_last_trade_date = models.DateField(default=date.today)
    retest_timeframe = models.PositiveIntegerField(default=5, verbose_name="Candle Timeframe (mins)")
    retest_start_time = models.TimeField(default=time(9, 30, 0))
    retest_end_time = models.TimeField(default=time(14, 0, 0))
    retest_target_percentage = models.FloatField(default=3.0, verbose_name="Target (%)")
    retest_sl_percentage = models.FloatField(default=1.5, verbose_name="Stop Loss (%)")
    retest_tsl_percentage = models.FloatField(default=1.0, verbose_name="Trailing SL (%)")
    retest_pnl_exit_enabled = models.BooleanField(default=False, verbose_name="Enable P&L Based Exit")
    retest_pnl_profit_target = models.FloatField(default=1.0, verbose_name="Daily Profit Target (%)")
    retest_pnl_stop_loss = models.FloatField(default=1.0, verbose_name="Daily Stop Loss (%)")
    retest_use_sector_filter = models.BooleanField(default=True, verbose_name="Use Top Gainer Sector Filter")
    retest_top_n_sectors = models.PositiveIntegerField(default=2, verbose_name="Top N Sectors to Scan")
    retest_gainer_change_threshold = models.FloatField(default=5.0, verbose_name="Max % Change for Entry")
    retest_loser_change_threshold = models.FloatField(default=-5.0, verbose_name="Min % Change for Entry")
    retest_use_sharia_compliant_stocks = models.BooleanField(default=False, verbose_name="Use Sharia-Compliant Filter")
    
    # --- NEW: BTST Trading Engine Settings ---
    is_btst_active = models.BooleanField(default=False, verbose_name="Enable BTST Trading")
    btst_capital = models.PositiveIntegerField(default=15000, verbose_name="Capital per Trade (₹)")
    btst_timeframe = models.CharField(max_length=10, verbose_name="Candle Timeframe", choices=[('1hour', '1 Hour'), ('1day', '1 Day'), ('1week', '1 Week')], default='1day')
    btst_rsi_min = models.PositiveIntegerField(default=10, verbose_name="RSI Lower Limit (10-95)")
    btst_rsi_max = models.PositiveIntegerField(default=95, verbose_name="RSI Upper Limit (10-95)")
    btst_bollinger_upper_cross = models.BooleanField(default=False, verbose_name="Bollinger Band Upper Cross")
    btst_bollinger_lower_cross = models.BooleanField(default=False, verbose_name="Bollinger Band Lower Cross")
    btst_ltp_cross_resistance = models.BooleanField(default=False, verbose_name="LTP Crosses Old Resistance")
    btst_adx_min = models.PositiveIntegerField(default=5, verbose_name="ADX Lower Limit (5-70)")
    btst_adx_max = models.PositiveIntegerField(default=70, verbose_name="ADX Upper Limit (5-70)")
    btst_consolidation_breakout = models.BooleanField(default=False, verbose_name="Consolidation Breakout")
    
    # Subscription
    subscription_expiry = models.DateTimeField(null=True, blank=True)

    # User-specific Telegram Settings
    telegram_bot_token = models.CharField(max_length=100, blank=True, null=True)
    telegram_chat_id = models.CharField(max_length=100, blank=True, null=True)
    cash_target_percentage = models.FloatField(default=5.0)
    cash_sl_percentage = models.FloatField(default=2.0)
    telegram_option_target_percentage = models.FloatField(default=80.0, verbose_name="Telegram Option Target %")
    telegram_option_sl_percentage = models.FloatField(default=20.0, verbose_name="Telegram Option SL %")


    # Algotrading Settings (now per-account)
    algotrading_capital = models.PositiveIntegerField(default=10000, help_text="Capital per trade for this account's bot.")
    algotrading_target_percentage = models.FloatField(default=2.0)
    algotrading_stoploss_percentage = models.FloatField(default=1.0)
    algotrading_trailing_stoploss_percentage = models.FloatField(default=0.5)
    enforce_full_order = models.BooleanField(default=True, verbose_name="Enforce Full Order Execution", help_text="If enabled, partially filled orders will be squared off immediately.")

    # Trade Limits
    max_total_trades_per_day = models.PositiveIntegerField(default=4)
    max_buy_trades_per_day = models.PositiveIntegerField(default=2)
    max_sell_trades_per_day = models.PositiveIntegerField(default=2)

    # Entry Filters
    top_n_candidates = models.PositiveIntegerField(default=10, help_text="Number of top gainers/losers to consider.")
    gainer_change_threshold = models.FloatField(default=5.0, help_text="Max % change for a stock to be considered a buy candidate.")
    loser_change_threshold = models.FloatField(default=-5.0, help_text="Min % change for a stock to be considered a sell candidate.")
    # --- NEW FIELD FOR SHARIA FILTER ---
    use_sharia_compliant_stocks = models.BooleanField(
        default=False,
        verbose_name="Use Sharia-Compliant Stock Filter",
        help_text="Only trade stocks from the pre-defined Sharia-compliant list."
    )
    # Sector Filters
    use_sector_filter = models.BooleanField(default=False, help_text="Only trade stocks from top-moving sectors.")
    top_n_sectors = models.PositiveIntegerField(default=2, help_text="Number of top gaining/falling sectors to consider.")

    # Timing
    trading_start_time = models.TimeField(default=time(9, 15, 0))
    trading_end_time = models.TimeField(default=time(15, 15, 0))
    long_entry_start_time = models.TimeField(default=time(9, 15, 10))
    short_entry_start_time = models.TimeField(default=time(9, 15, 0))
    
    # Exit Strategy
    use_index_exit = models.BooleanField(default=False, help_text="Exit trades based on index performance instead of stock performance.")
    index_target_percentage = models.FloatField(default=1.0)
    index_stoploss_percentage = models.FloatField(default=0.5)
    index_trailing_stoploss_percentage = models.FloatField(default=0.3)

    # Granular Expiry Dates for Features
    dashboard_expiry = models.DateTimeField(null=True, blank=True)
    algotrading_expiry = models.DateTimeField(null=True, blank=True)
    chartink_algo_expiry = models.DateTimeField(null=True, blank=True)
    full_course_expiry = models.DateTimeField(null=True, blank=True)

    purchased_courses = models.ManyToManyField(Course, blank=True)

    # New fields for Secret Question password reset
    secret_question = models.CharField(max_length=255, choices=SECRET_QUESTION_CHOICES, blank=True, null=True)
    # secret_answer = models.CharField(max_length=128, blank=True, null=True)   # Will store a hash
    
    # # New field for the superuser's secret recovery phrase
    # secret_phrase = models.CharField(max_length=255, null=True, blank=True, help_text="A securely hashed version of the superuser's 15-word recovery phrase.")
    # --- THE FIX: Use the correct field name and allow it to be null ---
    secret_answer_hash = models.CharField(max_length=128, null=True, blank=True)
    secret_phrase = encrypt(models.TextField(null=True, blank=True))
    def set_secret_phrase(self, raw_phrase):
        self.secret_phrase = make_password(raw_phrase)

    def check_secret_phrase(self, raw_phrase):
        return check_password(raw_phrase, self.secret_phrase)

    def set_secret_answer(self, raw_answer):
        """Hashes the raw secret answer before saving."""
        self.secret_answer = make_password(raw_answer)

    def check_secret_answer(self, raw_answer):
        """Checks the raw answer against the stored hash."""
        if not self.secret_answer:
            return False
        return check_password(raw_answer, self.secret_answer)

    def __str__(self):
        return f"{self.user.username} - {self.account_name}"

    @property
    def is_subscription_active(self):
        if self.user.is_superuser:
            return True
        if self.subscription_expiry:
            return timezone.now() < self.subscription_expiry
        return False

    @property
    def days_until_expiry(self):
        if self.subscription_expiry and self.is_subscription_active:
            return (self.subscription_expiry - timezone.now()).days
        return 0


class LicenseKey(models.Model):
    PLAN_CHOICES = [
        ('individual', 'Individual Course'),
        ('basic', 'Basic Full Course'),
        ('premium', 'Premium Full Course'),
        ('one_to_one', 'One-to-One Mentorship'),
    ]
    key = models.CharField(max_length=100, unique=True)
    plan_type = models.CharField(max_length=20, choices=PLAN_CHOICES, default='individual')
    course = models.ForeignKey(Course, on_delete=models.SET_NULL, null=True, blank=True, help_text="Select if this is an individual course key.")
    
    dashboard_duration = models.PositiveIntegerField(default=30, help_text="Access to dashboard and all scanners.")
    algotrading_duration = models.PositiveIntegerField(default=7, help_text="Access to the main algotrading bot.")
    chartink_algo_duration = models.PositiveIntegerField(default=0, help_text="Access to the Chartink algo feature.")
    
    is_used = models.BooleanField(default=False)
    used_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_plan_type_display()} - {self.key}"

class Trade(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    symbol = models.CharField(max_length=100)
    transaction_type = models.CharField(max_length=4)
    trade_type = models.CharField(max_length=10)
    quantity = models.IntegerField()
    entry_price = models.FloatField(null=True, blank=True)
    entry_order_id = models.CharField(max_length=100)
    exit_price = models.FloatField(null=True, blank=True)
    exit_order_id = models.CharField(max_length=100, null=True, blank=True)
    status = models.CharField(max_length=20)
    timestamp = models.DateTimeField(auto_now_add=True)
    trade_group_id = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return f"{self.account.account_name} - {self.symbol} - {self.status}"

class SimulationTrade(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    symbol = models.CharField(max_length=100)
    option_type = models.CharField(max_length=2)
    entry_price = models.FloatField()
    exit_price = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=20)
    pnl = models.FloatField(default=0)
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    exit_reason = models.CharField(max_length=50, null=True, blank=True)
    high_water_mark = models.FloatField(default=0)
    lot_size = models.IntegerField(default=1)

    investment_amount = models.FloatField(default=0.0)
    target_price = models.FloatField(default=0.0)
    stop_loss_price = models.FloatField(default=0.0)
    trailing_stop_loss_price = models.FloatField(default=0.0)

    def __str__(self):
        return f"{self.user.username} - {self.symbol} - {self.status}"

# --- NEW: Dedicated model for the Live Trade Tracker ---
class LiveTrackedTrade(models.Model):
    """Represents a single simulated trade for the superuser's live tracker."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, limit_choices_to={'is_superuser': True})
    symbol = models.CharField(max_length=100)
    trade_type = models.CharField(max_length=10) # 'CASH' or 'OPTION'
    option_type = models.CharField(max_length=2, blank=True, null=True) # 'CE' or 'PE'
    transaction_type = models.CharField(max_length=4, default='BUY') # 'BUY' or 'SELL'
    entry_price = models.FloatField()
    exit_price = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=20, default='LIVE_TRACKING') # LIVE_TRACKING, CLOSED
    pnl = models.FloatField(default=0.0)
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    exit_reason = models.CharField(max_length=50, blank=True, null=True)
    quantity = models.PositiveIntegerField(default=1) # The quantity of the trade, in units.


    def __str__(self):
        return f"[Tracked] {self.user.username} - {self.symbol} - {self.status}"

class AlgoTrade(models.Model):
    """Represents a single trade executed by the algotrading engine."""
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='algotrades', null=True)
    symbol = models.CharField(max_length=50)
    transaction_type = models.CharField(max_length=4)
    quantity = models.PositiveIntegerField()
    filled_quantity = models.PositiveIntegerField(default=0)
    entry_price = models.FloatField()
    exit_price = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=20, default='PENDING_ENTRY',db_index=True)
    entry_order_id = models.CharField(max_length=50,db_index=True)
    exit_order_id = models.CharField(max_length=50, null=True, blank=True,db_index=True)
    trade_type = models.CharField(max_length=10, default='CASH',db_index=True) 
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    pnl = models.FloatField(default=0.0)
    high_water_mark = models.FloatField(default=0.0)
    low_water_mark = models.FloatField(default=0.0)
    index_symbol = models.CharField(max_length=50, null=True, blank=True)
    index_at_entry = models.FloatField(null=True, blank=True)
    index_high_water_mark = models.FloatField(null=True, blank=True)
    index_low_water_mark = models.FloatField(null=True, blank=True)
    stop_loss = models.FloatField(null=True, blank=True) # Required for Risk Logic
    target = models.FloatField(null=True, blank=True)    # Required for Risk Logic
    strategy = models.CharField(max_length=50, default='PRECISION_BREAKOUT', db_index=True)
    def __str__(self):
        return f"{self.transaction_type} {self.quantity} {self.symbol} @ {self.entry_price}"

class CustomAlgoInquiry(models.Model):
    """Represents an inquiry submitted through the custom algo solutions page."""
    email = models.EmailField()
    strategy_requirements = models.TextField()
    submitted_at = models.DateTimeField(auto_now_add=True)
    responded = models.BooleanField(default=False)

    def __str__(self):
        return f"Inquiry from {self.email} on {self.submitted_at.strftime('%Y-%m-%d')}"

    class Meta:
        verbose_name_plural = "Custom Algo Inquiries"

class IndexSymbol(models.Model):
    """A simple model to store the names of tradable index symbols."""
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name

class HistoricalData(models.Model):
    symbol = models.CharField(max_length=50, db_index=True)
    timestamp = models.DateTimeField(db_index=True)
    open = models.FloatField()
    high = models.FloatField()
    low = models.FloatField()
    close = models.FloatField()
    volume = models.PositiveIntegerField()

    class Meta:
        unique_together = ('symbol', 'timestamp')

class ChartinkStrategy(models.Model):
    DIRECTION_CHOICES = [
        ('long', 'Long'),
        ('short', 'Short'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='chartink_strategies')
    strategy_name = models.CharField(max_length=100)
    direction = models.CharField(max_length=5, choices=DIRECTION_CHOICES, default='long')
    
    start_time = models.TimeField(default=time(9, 20))
    end_time = models.TimeField(default=time(15, 0))
    
    alert_name = models.CharField(max_length=100, blank=True, null=True, help_text="Optional: The exact name of the alert in Chartink.")
    
    gainer_loser_filter = models.BooleanField(default=True, verbose_name="Use Top Gainer/Loser Sector Filter")
    
    selected_indices = models.JSONField(default=list, blank=True)
    
    trade_capital = models.PositiveIntegerField(default=50000)
    total_trades_per_day = models.PositiveIntegerField(default=4)
    
    target_percentage = models.FloatField(default=2.0)
    stoploss_percentage = models.FloatField(default=1.0)
    trailing_stoploss_percentage = models.FloatField(default=0.5)
    
    index_exit_enabled = models.BooleanField(default=False, verbose_name="Enable Index-Based Exit")
    
    time_based_exit_minutes = models.PositiveIntegerField(blank=True, null=True, help_text="Optional: Exit trade automatically after this many minutes.")
    
    chartink_conditions = models.TextField(blank=True, null=True, help_text="The raw scanner conditions pasted from Chartink.")
    
    is_active = models.BooleanField(default=True, help_text="Denotes if the strategy is currently live and running.")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.strategy_name} ({self.user.username})"

    class Meta:
        verbose_name = "Chartink Strategy"
        verbose_name_plural = "Chartink Strategies"

# FIX: Add a new model for CandleStick data, which the data preparation engine expects.
# It is unique on symbol, timeframe, and timestamp.
class CandleStick(models.Model):
    symbol = models.CharField(max_length=50, db_index=True)
    timeframe = models.PositiveIntegerField(db_index=True)
    timestamp = models.DateTimeField(db_index=True)
    open = models.FloatField()
    high = models.FloatField()
    low = models.FloatField()
    close = models.FloatField()
    
    class Meta:
        unique_together = ('symbol', 'timeframe', 'timestamp')

class UserSummary(User):
    """A proxy model to create a custom admin view for user summaries."""
    class Meta:
        proxy = True
        verbose_name = 'User Trading Summary'
        verbose_name_plural = 'User Trading Summaries'

# --- NEW: Model for BTST Watchlist ---
class BTSTWatchlist(models.Model):
    """
    A watchlist for BTST symbols, managed by the superuser.
    Symbols are stored as a JSON list.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, limit_choices_to={'is_superuser': True}, related_name='btst_watchlist')
    symbols = JSONField(default=list, help_text="A JSON list of stock symbols.")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username}'s BTST Watchlist"

# --- NEW: Model for BTST Dashboard Logs ---
class BTSTLog(models.Model):
    """
    A persistent log for BTST dashboard actions.
    """
    LOG_STATUS_CHOICES = [
        ('info', 'Info'),
        ('success', 'Success'),
        ('warning', 'Warning'),
        ('error', 'Error'),
    ]
    message = models.TextField()
    status = models.CharField(max_length=10, choices=LOG_STATUS_CHOICES, default='info')
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    
    def __str__(self):
        return f"[{self.status.upper()}] {self.message}"
        
    class Meta:
        ordering = ['timestamp']