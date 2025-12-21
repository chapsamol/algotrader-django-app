

# # import re

# # from django import forms
# # from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
# # from django.contrib.auth.password_validation import validate_password
# # from django_otp.plugins.otp_totp.models import TOTPDevice
# # from .models import Account, User, CustomAlgoInquiry, UserProfile, UserBatch, CashBreakoutTrade
# # import bleach
# # from django.conf import settings
# # from django.core.exceptions import ValidationError
# # from .models import ChartinkStrategy
# # PLACEHOLDER_SECRET = '••••••••••••••••••••SECRET••••••••••••••••••••'

# # class AccountForm(forms.ModelForm):
# #     api_secret = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)
    
# #     class Meta:
# #         model = Account
# #         fields = ['account_name', 'api_key', 'api_secret']
# #         widgets = {
# #             'api_key': forms.PasswordInput(render_value=True),
# #             'api_secret': forms.PasswordInput(render_value=True),
# #         }

# #     def __init__(self, *args, **kwargs):
# #         super().__init__(*args, **kwargs)
# #         if self.instance and self.instance.pk:
# #             if self.instance.api_key:
# #                 self.initial['api_key'] = PLACEHOLDER_SECRET
# #             if self.instance.api_secret:
# #                 self.initial['api_secret'] = PLACEHOLDER_SECRET

# #     def clean(self):
# #         cleaned_data = super().clean()
# #         sensitive_fields = ['api_key', 'api_secret']
# #         for field_name in sensitive_fields:
# #             if cleaned_data.get(field_name) == PLACEHOLDER_SECRET:
# #                 cleaned_data.pop(field_name, None)
# #         return cleaned_data

# # class TradingSettingsForm(forms.ModelForm):
# #     class Meta:
# #         model = Account
# #         fields = [
# #             'trade_capital', 'manual_option_lots', 'manual_option_strike_percentage',
# #             'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage',
# #             'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage'
# #         ]
# #         labels = {
# #             'trade_capital': 'Manual Cash Capital (₹)',
# #             'manual_option_lots': 'Manual Option Lots',
# #             'manual_option_strike_percentage': 'Manual Strike Distance (%)',
# #             'telegram_bot_token': 'Telegram Bot Token',
# #             'telegram_chat_id': 'Telegram Chat ID',
# #             'cash_target_percentage': 'Telegram Cash Target (%)',
# #             'cash_sl_percentage': 'Telegram Cash SL (%)',
# #             'telegram_option_target_percentage': 'Telegram Opt Target (%)',
# #             'telegram_option_sl_percentage': 'Telegram Opt SL (%)',
# #         }

# # class CustomSignupForm(UserCreationForm):
# #     phone_number = forms.CharField(
# #         max_length=15, 
# #         required=True,
# #         help_text="Enter a valid 10-digit phone number.",
# #         widget=forms.TextInput(attrs={'placeholder': 'e.g. 1234567890'})
# #     )
# #     secret_question = forms.ChoiceField(choices=Account.SECRET_QUESTION_CHOICES, required=True)
# #     secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Answer")

# #     class Meta(UserCreationForm.Meta):
# #         model = User
# #         fields = ("username", "phone_number")
# #         field_classes = {'username': forms.EmailField}

# #     def __init__(self, *args, **kwargs):
# #         super().__init__(*args, **kwargs)
# #         self.fields['username'].label = "Email Address"
# #         self.fields['username'].help_text = "This will be your username."
# #         self.fields_order = [
# #             'username', 'password', 'password2',
# #             'phone_number',
# #             'secret_question', 'secret_answer'
# #         ]
    
# #     def clean_phone_number(self):
# #         phone_number = self.cleaned_data.get('phone_number')
# #         if not re.match(r'^\d{10,15}$', phone_number):
# #             raise ValidationError("Please enter a valid phone number with 10 to 15 digits.")
# #         return phone_number

# #     def save(self, commit=True):
# #         user = super().save(commit=False)
# #         user.email = self.cleaned_data["username"]
# #         if commit:
# #             user.save()
# #         return user

# # class CustomAuthenticationForm(AuthenticationForm):
# #     def __init__(self, *args, **kwargs):
# #         super().__init__(*args, **kwargs)
# #         self.fields['username'].label = "Email Address"

# # class ForgotPasswordStep1Form(forms.Form):
# #     username = forms.CharField(max_length=150, label="Username (Your Email Address)")

# # class ForgotPasswordSecretAnswerForm(forms.Form):
# #     secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")

# #     def __init__(self, user, *args, **kwargs):
# #         super().__init__(*args, **kwargs)
# #         self.user = user
# #         self.account = Account.objects.filter(user=user).first()

# #     def clean_secret_answer(self):
# #         answer = self.cleaned_data.get('secret_answer')
# #         if not self.account or not self.account.check_secret_answer(answer):
# #             raise forms.ValidationError("Your secret answer is incorrect.", code='invalid_answer')
# #         return answer

# # class CustomSetPasswordForm(forms.Form):
# #     new_password1 = forms.CharField(
# #         label="New password",
# #         widget=forms.PasswordInput,
# #         strip=False,
# #     )
# #     new_password2 = forms.CharField(
# #         label="New password confirmation",
# #         strip=False,
# #         widget=forms.PasswordInput,
# #     )

# #     def __init__(self, user, *args, **kwargs):
# #         self.user = user
# #         super().__init__(*args, **kwargs)

# #     def clean_new_password2(self):
# #         password_1 = self.cleaned_data.get("new_password1")
# #         password_2 = self.cleaned_data.get("new_password2")
# #         if password_1 and password_2 and password_1 != password_2:
# #             raise forms.ValidationError("The two password fields didn't match.", code="password_mismatch")
# #         return password_2

# #     def clean_new_password1(self):
# #         password = self.cleaned_data.get("new_password1")
# #         validate_password(password, self.user)
# #         return password

# #     def save(self):
# #         password = self.cleaned_data["new_password1"]
# #         self.user.set_password(password)
# #         self.user.save()
# #         return self.user

# # class ForgotPasswordSetPasswordForm(CustomSetPasswordForm):
# #     otp_token = forms.CharField(required=True, label="6-Digit Authenticator Code")

# #     def clean_otp_token(self):
# #         token = self.cleaned_data.get('otp_token')
# #         device = TOTPDevice.objects.filter(user=self.user, confirmed=True).first()
# #         if not device or not device.verify_token(token):
# #             raise forms.ValidationError("The 6-digit code is invalid.", code='invalid_token')
# #         return token

# # class SecretPhraseForm(forms.Form):
# #     secret_phrase = forms.CharField(
# #         widget=forms.Textarea(attrs={'rows': 3, 'cols': 40, 'class': 'vLargeTextField'}),
# #         help_text="Enter your 15-word recovery phrase, separated by spaces. Store this phrase in a secure location.",
# #         label="Secret Recovery Phrase"
# #     )

# #     def clean_secret_phrase(self):
# #         phrase = self.cleaned_data.get('secret_phrase', '').strip()
# #         if len(phrase.split()) != 15:
# #             raise forms.ValidationError("The secret phrase must contain exactly 15 words.")
# #         return phrase

# # class LicenseKeyForm(forms.Form):
# #     license_key = forms.CharField(label="License Key", max_length=100)

# # class AlgoTradingSettingsForm(forms.ModelForm):
# #     # Overriding these boolean fields to ensure they render as checkboxes and are not required
# #     use_sector_filter = forms.BooleanField(required=False, label="Enable Sector Filter")
# #     use_index_exit = forms.BooleanField(required=False, label="Enable Index-based Exit")
# #     pnl_exit_enabled = forms.BooleanField(required=False, label="Enable P&L Based Exit")
# #     use_sharia_compliant_stocks = forms.BooleanField(required=False, label="Use Sharia-Compliant Stock Filter")
# #     # NEW: Intra-Sector and Tolerance Bands
# #     intra_sector_filter_enabled = forms.BooleanField(required=False, label="Enable Intra-Sector Stock Selection")
# #     pct_change_long_tolerance_band_enabled = forms.BooleanField(required=False, label="Enable Long Tolerance (Open/Low)")
# #     pct_change_short_tolerance_band_enabled = forms.BooleanField(required=False, label="Enable Short Tolerance (Open/High)")
# #     max_breakout_enabled = forms.BooleanField(required=False, label="Enable Max Breakout Filter")
# #     long_entry_requires_day_high_break = forms.BooleanField(required=False, label="Require Day-High Break for Long Entry")
# #     short_entry_requires_day_low_break = forms.BooleanField(required=False, label="Require Day-Low Break for Short Entry")
# #     open_high_difference_threshold_enabled = forms.BooleanField(required=False, label="Enable Open-High Difference Filter")
# #     open_low_difference_threshold_enabled = forms.BooleanField(required=False, label="Enable Open-Low Difference Filter")
# #     # NEW Entry Preference Flags (from models.py update)
# #     pdh_break_entry_enabled = forms.BooleanField(required=False, label="Enable PDH Break OR Logic (Long Entry)")
# #     pdl_break_entry_enabled = forms.BooleanField(required=False, label="Enable PDL Break OR Logic (Short Entry)")
# #     volume_price_accumulation_enabled = forms.BooleanField(required=False, label="Enable Dynamic Volume Accumulation Filter")
# #     # --- ADDED COST SL FIELDS ---
# #     cost_sl_enabled = forms.BooleanField(required=False, label="Enable Cost-based Stop Loss")
# #     class Meta:
# #         model = Account
# #         fields = [
# #             'is_algotrading_active', 
# #             'algotrading_capital',
# #             'volatility_threshold',
# #             'stock_price_start_range',  # NEW: Min Stock Price
# #             'stock_price_end_range',    # NEW: Max Stock Price
# #             'algotrading_volume', # NEW: Volume
# #             'enforce_full_order',
# #             'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
# #             'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
            
# #             # New Entry Filters
# #             'intra_sector_filter_enabled',
# #             'max_breakout_enabled', # ADDED MAX BREAKOUT FIELD

# #             'pct_change_long_tolerance_band_enabled', 
# #             'pct_change_short_tolerance_band_enabled',
# #              # NEW flags: open-high/low difference & day-high/low requirements
# #             'long_entry_requires_day_high_break',
# #             'short_entry_requires_day_low_break',
# #             'open_high_difference_threshold_enabled',
# #             'open_low_difference_threshold_enabled',
# #             'open_high_low_threshold_percentage',
# #             # --- ADDED COST SL FIELDS ---
# #             'cost_sl_enabled',
# #             'cost_sl_trigger_percentage',
# #            # Dynamic Volume Accumulation
# #             'volume_price_accumulation_enabled',
# #             'volume_price_accumulation_multiplier',
# #             # OR Logic Entry Preference (PDH/PDL)
# #             'pdh_break_entry_enabled',
# #             'pdl_break_entry_enabled',
# #             # --- ADDED MONEY POWER FIELDS ---
# #             'money_power_filter_enabled',
# #             'money_power_threshold',

# #             # Existing Filters
# #             'use_sharia_compliant_stocks',
# #             'use_sector_filter', 'top_n_sectors',
# #             'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time','trade_entry_end_time',
            
# #             # Exit Settings
# #             'algotrading_target_percentage',
# #             'algotrading_stoploss_percentage',
# #             'algotrading_trailing_stoploss_long_percentage',
# #             'algotrading_trailing_stoploss_short_percentage',
# #             'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 
# #             'index_trailing_stoploss_long_percentage',
# #             'index_trailing_stoploss_short_percentage',
# #             'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
# #         ]
# #         widgets = {
# #             'is_algotrading_active': forms.CheckboxInput(attrs={'class': 'engine-toggle'}), 
# #             'enforce_full_order': forms.CheckboxInput(attrs={'class': 'engine-toggle'}),
# #             'cost_sl_enabled': forms.CheckboxInput(attrs={'class': 'engine-toggle'}),
# #             'money_power_filter_enabled': forms.CheckboxInput(attrs={'class': 'engine-toggle'}),

# #             'trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'long_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'short_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'stock_price_start_range': forms.NumberInput(attrs={'min': '10', 'step': '1'}),
# #             'stock_price_end_range': forms.NumberInput(attrs={'min': '50', 'step': '1'}),
# #             'trade_entry_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'open_high_difference_threshold_enabled': forms.CheckboxInput(),
# #             'open_low_difference_threshold_enabled': forms.CheckboxInput(),
# #             'money_power_threshold': forms.NumberInput(attrs={'min': '100000', 'step': '100000'}),
# #             'volume_price_accumulation_multiplier': forms.NumberInput(attrs={'min': '1000000', 'step': '100000'}),

# #         }
# #         labels = {
# #             'algotrading_capital': 'Capital per Trade (₹)',
# #             'volatility_threshold': 'Volatility Threshold (%)',
# #             'algotrading_volume': 'Minimum Volume for Entry',
# #             'enforce_full_order': 'Enforce Full Order Execution',
# #             'top_n_candidates': 'Top N Stocks to Scan',
# #             'gainer_change_threshold': 'Gainer Max % Change',
# #             'loser_change_threshold': 'Loser Min % Change',
# #             'top_n_sectors': 'Top N Sectors to Scan',
# #             'index_target_percentage': 'Index Target (%)',
# #             'index_stoploss_percentage': 'Index Stop Loss (%)',
# #             'index_trailing_stoploss_long_percentage': 'Index Trailing SL Long (%)',
# #             'index_trailing_stoploss_short_percentage': 'Index Trailing SL Short (%)',
# #             'algotrading_target_percentage': 'Stock Target (%)',
# #             'algotrading_stoploss_percentage': 'Stock Stop Loss (%)',
# #             'algotrading_trailing_stoploss_long_percentage': 'Stock Trailing SL Long (%)',
# #             'algotrading_trailing_stoploss_short_percentage': 'Stock Trailing SL Short (%)',
# #             'pnl_profit_target_percentage': 'Daily Profit Target (%)',
# #             'pnl_stoploss_percentage': 'Daily Stop Loss (%)',
# #             'brokerage_points_per_trade': 'Brokerage per Trade (₹)',
# #             'money_power_threshold': 'Money Power Threshold (Volume * Price)',
# #             'cost_sl_trigger_percentage': 'Cost SL Trigger (%)',
# #             'volume_price_accumulation_multiplier': 'Money Power Multiplier (₹/min)',
# #             'volume_price_accumulation_enabled': 'Enable Dynamic Volume Accumulation Filter',
        
# #         }

# #     def clean(self):
# #         cleaned_data = super().clean()
# #         start_price = cleaned_data.get('stock_price_start_range')
# #         end_price = cleaned_data.get('stock_price_end_range')
        
# #         if start_price and end_price and start_price >= end_price:
# #             raise forms.ValidationError("Start price must be less than end price")
        
# #         return cleaned_data  

# # class OptionsTradingSettingsForm(forms.ModelForm):
# #     """A form for users to configure their live options trading settings."""
# #     class Meta:
# #         model = Account
# #         fields = [
# #             'is_option_trading_active',
# #             'option_wallet',
# #             'option_per_trade_capital', 
# #             'option_lots',
# #             'option_strike_percentage',
# #             'option_max_total_trades',
# #             'option_max_call_trades',
# #             'option_max_lot_size_limit',
# #             'option_max_put_trades',
# #             'option_target_percentage',
# #             'option_sl_percentage',
# #             'option_trailing_sl_percentage',
# #             'option_pnl_exit_enabled',
# #             'option_pnl_profit_target',
# #             'option_pnl_stop_loss',
# #             'option_trading_start_time',
# #             'option_call_start_time',
# #             'option_put_start_time',
# #             'option_trading_end_time',
# #             'option_use_sector_filter',
# #             'option_top_n_sectors',
# #             'option_gainer_change_threshold',
# #             'option_loser_change_threshold',
# #             'option_volatility_threshold'
# #         ]
# #         widgets = {
# #              'is_option_trading_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),

# #             'option_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'option_use_sector_filter': forms.CheckboxInput({'class': 'form-check-input'}),
# #             'option_trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'option_call_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'option_put_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'option_trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'option_per_trade_capital': forms.NumberInput(attrs={
# #                 'min': 0, 'step': 100, 'placeholder': 'e.g. 30000', 'class': 'form-control'
# #             }),
# #             'option_lots': forms.NumberInput(attrs={'min': 1, 'step': 1, 'class': 'form-control'}),
# #             'option_wallet': forms.NumberInput(attrs={'min': 0, 'step': 100, 'class': 'form-control'}),
# #             }

# #     def clean(self):
# #         cleaned = super().clean()

# #         per_trade = cleaned.get('option_per_trade_capital')
# #         lots = cleaned.get('option_lots')

# #         if per_trade is not None:
# #             try:
# #                 per_trade_val = int(per_trade)
# #             except Exception:
# #                 self.add_error('option_per_trade_capital', 'Enter a valid integer amount for Per-trade Capital.')
# #                 return cleaned
# #             if per_trade_val <= 0:
# #                 self.add_error('option_per_trade_capital', 'Per-trade capital must be a positive amount (or leave blank to use Lots).')

# #         if not per_trade:
# #             if not lots or int(lots) < 1:
# #                 self.add_error('option_lots', 'Enter Lots per trade (used when Per-trade Capital is not set).')

# #         return cleaned

# # class RetestBreakoutSettingsForm(forms.ModelForm):
# #     """A form to configure the retest breakout trading engine."""
# #     class Meta:
# #         model = Account
# #         fields = [
# #             'is_retest_active', 
# #             'retest_capital',
# #             'retest_max_total_trades', 'retest_max_buy_trades', 'retest_max_sell_trades',
# #             'retest_timeframe', 'retest_start_time', 'retest_end_time',
# #             'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
# #             'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
# #             'retest_use_sector_filter', 'retest_top_n_sectors',
# #             'retest_gainer_change_threshold', 'retest_loser_change_threshold',
# #             'retest_use_sharia_compliant_stocks',
# #             'retest_per_index_trades',
# #             'retest_min_volume'
# #         ]
# #         widgets = {
# #             'is_retest_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'retest_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'retest_use_sector_filter': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'retest_use_sharia_compliant_stocks': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'retest_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'retest_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'retest_timeframe': forms.NumberInput(attrs={'type': 'number', 'step': '1', 'min': '1'}),
# #             'retest_capital': forms.NumberInput(attrs={'min': '1000', 'step': '100'}),
# #             'retest_max_total_trades': forms.NumberInput(attrs={'min': '1', 'max': '20', 'step': '1'}),
# #             'retest_max_buy_trades': forms.NumberInput(attrs={'min': '1', 'max': '10', 'step': '1'}),
# #             'retest_max_sell_trades': forms.NumberInput(attrs={'min': '1', 'max': '10', 'step': '1'}),
# #             'retest_top_n_sectors': forms.NumberInput(attrs={'min': '1', 'max': '5', 'step': '1'}),
# #             'retest_per_index_trades': forms.NumberInput(attrs={'min': '1', 'max': '5', 'step': '1'}),
# #             'retest_min_volume': forms.NumberInput(attrs={'min': '100', 'step': '100'}),
# #         }
# #         labels = {
# #             'is_retest_active': 'Enable Retest Breakout Engine',
# #             'retest_capital': 'Capital per Trade (₹)',
# #             'retest_max_total_trades': 'Max Total Trades/Day',
# #             'retest_max_buy_trades': 'Max Long Trades/Day',
# #             'retest_max_sell_trades': 'Max Short Trades/Day',
# #             'retest_timeframe': 'Candle Timeframe (mins)',
# #             'retest_start_time': 'Trading Start Time',
# #             'retest_end_time': 'Trading End Time',
# #             'retest_target_percentage': 'Target (%)',
# #             'retest_sl_percentage': 'Stop Loss (%)',
# #             'retest_tsl_percentage': 'Trailing SL (%)',
# #             'retest_pnl_exit_enabled': 'Enable P&L Based Exit',
# #             'retest_pnl_profit_target': 'Daily Profit Target (%)',
# #             'retest_pnl_stop_loss': 'Daily Stop Loss (%)',
# #             'retest_use_sector_filter': 'Use Top Gainer/Loser Sector Filter',
# #             'retest_top_n_sectors': 'Top N Sectors to Scan',
# #             'retest_gainer_change_threshold': 'Gainer Change Threshold (%)',
# #             'retest_loser_change_threshold': 'Loser Change Threshold (%)',
# #             'retest_use_sharia_compliant_stocks': 'Use Sharia-Compliant Filter',
# #             'retest_per_index_trades': 'Max Trades per Index',
# #             'retest_min_volume': 'Minimum Volume for Entry',
# #         }

# #     def clean(self):
# #         cleaned_data = super().clean()
# #         max_total = cleaned_data.get('retest_max_total_trades')
# #         max_buy = cleaned_data.get('retest_max_buy_trades')
# #         max_sell = cleaned_data.get('retest_max_sell_trades')
# #         if max_buy and max_sell and max_total and (max_buy + max_sell > max_total):
# #             raise forms.ValidationError("Total trades must be at least the sum of long and short trades.")
# #         return cleaned_data

# # class BTSTSettingsForm(forms.ModelForm):
# #     """A form for users to configure their BTST trading settings on the dashboard."""
# #     class Meta:
# #         model = Account
# #         fields = [
# #             'is_btst_active', 'btst_capital',
# #             'btst_timeframe', 'btst_rsi_min', 'btst_rsi_max',
# #             'btst_bollinger_upper_cross', 'btst_bollinger_lower_cross',
# #             'btst_ltp_cross_resistance', 'btst_adx_min', 'btst_adx_max',
# #             'btst_consolidation_breakout'
# #         ]
# #         widgets = {
# #             'is_btst_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'btst_bollinger_upper_cross': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'btst_bollinger_lower_cross': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'btst_ltp_cross_resistance': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'btst_consolidation_breakout': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
# #             'btst_timeframe': forms.Select(attrs={'class': 'form-select'}),
# #         }
# #         labels = {
# #             'is_btst_active': 'Enable BTST Trading',
# #             'btst_capital': 'Capital per Trade (₹)',
# #             'btst_timeframe': 'Candle Timeframe',
# #             'btst_rsi_min': 'RSI Lower Limit (10-95)',
# #             'btst_rsi_max': 'RSI Upper Limit (10-95)',
# #             'btst_bollinger_upper_cross': 'Upper Bollinger Band Cross',
# #             'btst_bollinger_lower_cross': 'Lower Bollinger Band Cross',
# #             'btst_ltp_cross_resistance': 'LTP Crosses Old Resistance',
# #             'btst_adx_min': 'ADX Lower Limit (5-70)',
# #             'btst_adx_max': 'ADX Upper Limit (5-70)',
# #             'btst_consolidation_breakout': 'Consolidation Breakout',
# #         }

# # class CustomAlgoInquiryForm(forms.ModelForm):
# #     class Meta:
# #         model = CustomAlgoInquiry
# #         fields = ['email', 'strategy_requirements']
# #         widgets = {
# #             'strategy_requirements': forms.Textarea(attrs={
# #                 'rows': 8,
# #                 'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
# #                 'placeholder': "Describe your entry conditions, exit rules, stop loss, target, and any indicators you use..."
# #             }),
# #             'email': forms.EmailInput(attrs={
# #                 'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
# #                 'placeholder': 'you@example.com'
# #             })
# #         }
# #         labels = {
# #             'strategy_requirements': 'Your Strategy Requirements',
# #             'email': 'Your Email Address'
# #         }
# #     def clean_strategy_requirements(self):
# #         data = self.cleaned_data['strategy_requirements']
# #         return bleach.clean(data)

# # class ChartinkStrategyForm(forms.ModelForm):
# #     selected_indices = forms.MultipleChoiceField(
# #         choices=[(symbol, symbol) for symbol in settings.INDEX_SYMBOLS],
# #         widget=forms.CheckboxSelectMultiple,
# #         required=False,
# #         label="Select Sectors to Compare"
# #     )

# #     class Meta:
# #         model = ChartinkStrategy
# #         fields = [
# #             'strategy_name', 'direction', 'start_time', 'end_time', 
# #             'alert_name', 'gainer_loser_filter', 'selected_indices',
# #             'trade_capital', 'total_trades_per_day', 'target_percentage', 
# #             'stoploss_percentage', 'trailing_stoploss_percentage', 
# #             'index_exit_enabled', 'time_based_exit_minutes', 'chartink_conditions'
# #         ]
# #         widgets = {
# #             'start_time': forms.TimeInput(attrs={'type': 'time'}),
# #             'end_time': forms.TimeInput(attrs={'type': 'time'}),
# #             'chartink_conditions': forms.Textarea(attrs={
# #                 'placeholder': "e.g., [0] 15 minute close > [0] 15 minute sma(close, 20)",
# #                 'rows': 6
# #             }),
# #         }
# #         labels = {
# #             'strategy_name': "Strategy Name",
# #             'direction': "Direction of Entry",
# #             'start_time': "Strategy Start Time",
# #             'end_time': "Strategy End Time",
# #             'alert_name': "Chartink Alert Name (Optional)",
# #             'gainer_loser_filter': "Top Gainer/Loser Sector Filter",
# #             'selected_indices': "Select Sectors to Compare",
# #             'trade_capital': "Per Trade Capital",
# #             'total_trades_per_day': "Total Trades per Day",
# #             'target_percentage': "Target (%)",
# #             'stoploss_percentage': "Stop Loss (%)",
# #             'trailing_stoploss_percentage': "Trailing Stop Loss (%)",
# #             'index_exit_enabled': "Index-Based Exit",
# #             'time_based_exit_minutes': "Time-Based Exit (Minutes)",
# #             'chartink_conditions': "Strategy Conditions (Paste from Chartink)",
# #         }


# #     def clean_chartink_conditions(self):
# #         data = self.cleaned_data.get('chartink_conditions', '')
# #         return bleach.clean(data)

# # # -------------------------
# # # NEW: Cash Breakout Engine Forms
# # # -------------------------

# # class BreakoutCashSettingsForm(forms.ModelForm):
# #     # --- FIX: Explicitly define fields with required=False to prevent validation errors on empty submissions ---
# #     breakout_max_total_trades = forms.IntegerField(required=False, label="Max Total Trades/Day (Cash Breakout)")
# #     breakout_start_time = forms.TimeField(required=False, label="Trading Start Time")
# #     breakout_end_time = forms.TimeField(required=False, label="Trading End Time")
# #     breakout_entry_end_time = forms.TimeField(required=False, label="Entry End Time")
# #     breakout_per_trade_sl_amount = forms.IntegerField(required=False, label="Per Trade Max SL (₹)")
# #     breakout_volume_price_threshold = forms.FloatField(required=False, label="Min Volume x Price (₹)")
# #     breakout_top_n_sectors = forms.IntegerField(required=False, label="Top N Sectors to Scan for Breakout")
# #     breakout_use_sector_filter = forms.BooleanField(required=False, label="Use Top N Sector Filter")
# #     # NEW: P&L Exit Fields
# #     breakout_pnl_exit_enabled = forms.BooleanField(required=False, label="Enable Daily P&L Exit (₹)")
# #     breakout_pnl_profit_target_amount = forms.FloatField(required=False, label="Daily Profit Target (₹)")
# #     breakout_pnl_stop_loss_amount = forms.FloatField(required=False, label="Daily Stop Loss (₹)")

# #     class Meta:
# #         model = Account
# #         fields = [
# #             'is_breakout_cash_active',
# #             'breakout_per_trade_sl_amount',
# #             'breakout_volume_price_threshold',
# #             'breakout_max_total_trades',
# #             'breakout_top_n_sectors',
# #             'breakout_use_sector_filter',
# #             'breakout_start_time',
# #             'breakout_end_time',
# #             'breakout_entry_end_time',
# #              # P&L Exit Fields
# #             'breakout_pnl_exit_enabled',
# #             'breakout_pnl_profit_target_amount',
# #             'breakout_pnl_stop_loss_amount',
# #         ]
# #         widgets = {
# #             'is_breakout_cash_active': forms.CheckboxInput(attrs={'class': 'form-check-input engine-toggle'}),
# #             'breakout_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'breakout_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'breakout_entry_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
# #             'breakout_volume_price_threshold': forms.NumberInput(attrs={'min': '10000', 'step': '10000'}),
# #             'breakout_pnl_profit_target_amount': forms.NumberInput(attrs={'min': '0.01', 'step': '100'}),
# #             'breakout_pnl_stop_loss_amount': forms.NumberInput(attrs={'min': '0.01', 'step': '100'}),
# #         }
# #         labels = {
# #             'is_breakout_cash_active': 'Enable Breakout Cash Trading',
# #             'breakout_per_trade_sl_amount': 'Per Trade Max SL (₹)',
# #             'breakout_volume_price_threshold': 'Min Volume x Price (₹)',
# #             'breakout_max_total_trades': 'Max Total Trades/Day (Cash Breakout)',
# #             'breakout_top_n_sectors': 'Top N Sectors to Scan for Breakout',
# #             'breakout_use_sector_filter': 'Use Top N Sector Filter',
# #             'breakout_start_time': 'Trading Start Time',
# #             'breakout_end_time': 'Trading End Time',
# #             'breakout_entry_end_time': 'Entry End Time',
# #             'breakout_pnl_exit_enabled': 'Enable Daily P&L Exit (₹)',
# #             'breakout_pnl_profit_target_amount': 'Daily Profit Target (₹)',
# #             'breakout_pnl_stop_loss_amount': 'Daily Stop Loss (₹)',
# #         }

# # class CashBreakoutTradeCSLForm(forms.ModelForm):
# #     """
# #     Form used on the dashboard to update Cost SL settings for an individual CashBreakoutTrade.
# #     """
# #     class Meta:
# #         model = CashBreakoutTrade
# #         fields = ['is_cost_sl_enabled', 'cost_sl_setting']
# #         widgets = {
# #             'is_cost_sl_enabled': forms.CheckboxInput(attrs={'class': 'csl-toggle'}),
# #             'cost_sl_setting': forms.Select(attrs={'class': 'csl-setting-select'}),
# #         }
# #         labels = {
# #             'is_cost_sl_enabled': 'Enable Cost SL',
# #             'cost_sl_setting': 'CSL Target R:R',
# #         }

# import re

# from django import forms
# from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
# from django.contrib.auth.password_validation import validate_password
# from django_otp.plugins.otp_totp.models import TOTPDevice
# from .models import Account, User, CustomAlgoInquiry, UserProfile, UserBatch, CashBreakoutTrade, CashBreakdownTrade
# import bleach
# from django.conf import settings
# from django.core.exceptions import ValidationError
# from .models import ChartinkStrategy
# PLACEHOLDER_SECRET = '••••••••••••••••••••SECRET••••••••••••••••••••'

# class AccountForm(forms.ModelForm):
#     api_secret = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)
    
#     class Meta:
#         model = Account
#         fields = ['account_name', 'api_key', 'api_secret']
#         widgets = {
#             'api_key': forms.PasswordInput(render_value=True),
#             'api_secret': forms.PasswordInput(render_value=True),
#         }

#     def __init__(self, *args, **kwargs):
#         super().__init__(*args, **kwargs)
#         if self.instance and self.instance.pk:
#             if self.instance.api_key:
#                 self.initial['api_key'] = PLACEHOLDER_SECRET
#             if self.instance.api_secret:
#                 self.initial['api_secret'] = PLACEHOLDER_SECRET

#     def clean(self):
#         cleaned_data = super().clean()
#         sensitive_fields = ['api_key', 'api_secret']
#         for field_name in sensitive_fields:
#             if cleaned_data.get(field_name) == PLACEHOLDER_SECRET:
#                 cleaned_data.pop(field_name, None)
#         return cleaned_data

# class TradingSettingsForm(forms.ModelForm):
#     class Meta:
#         model = Account
#         fields = [
#             'trade_capital', 'manual_option_lots', 'manual_option_strike_percentage',
#             'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage',
#             'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage'
#         ]
#         labels = {
#             'trade_capital': 'Manual Cash Capital (₹)',
#             'manual_option_lots': 'Manual Option Lots',
#             'manual_option_strike_percentage': 'Manual Strike Distance (%)',
#             'telegram_bot_token': 'Telegram Bot Token',
#             'telegram_chat_id': 'Telegram Chat ID',
#             'cash_target_percentage': 'Telegram Cash Target (%)',
#             'cash_sl_percentage': 'Telegram Cash SL (%)',
#             'telegram_option_target_percentage': 'Telegram Opt Target (%)',
#             'telegram_option_sl_percentage': 'Telegram Opt SL (%)',
#         }

# class CustomSignupForm(UserCreationForm):
#     phone_number = forms.CharField(
#         max_length=15, 
#         required=True,
#         help_text="Enter a valid 10-digit phone number.",
#         widget=forms.TextInput(attrs={'placeholder': 'e.g. 1234567890'})
#     )
#     secret_question = forms.ChoiceField(choices=Account.SECRET_QUESTION_CHOICES, required=True)
#     secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Answer")

#     class Meta(UserCreationForm.Meta):
#         model = User
#         fields = ("username", "phone_number")
#         field_classes = {'username': forms.EmailField}

#     def __init__(self, *args, **kwargs):
#         super().__init__(*args, **kwargs)
#         self.fields['username'].label = "Email Address"
#         self.fields['username'].help_text = "This will be your username."
#         self.fields_order = [
#             'username', 'password', 'password2',
#             'phone_number',
#             'secret_question', 'secret_answer'
#         ]
    
#     def clean_phone_number(self):
#         phone_number = self.cleaned_data.get('phone_number')
#         if not re.match(r'^\d{10,15}$', phone_number):
#             raise ValidationError("Please enter a valid phone number with 10 to 15 digits.")
#         return phone_number

#     def save(self, commit=True):
#         user = super().save(commit=False)
#         user.email = self.cleaned_data["username"]
#         if commit:
#             user.save()
#         return user

# class CustomAuthenticationForm(AuthenticationForm):
#     def __init__(self, *args, **kwargs):
#         super().__init__(*args, **kwargs)
#         self.fields['username'].label = "Email Address"

# class ForgotPasswordStep1Form(forms.Form):
#     username = forms.CharField(max_length=150, label="Username (Your Email Address)")

# class ForgotPasswordSecretAnswerForm(forms.Form):
#     secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")

#     def __init__(self, user, *args, **kwargs):
#         super().__init__(*args, **kwargs)
#         self.user = user
#         self.account = Account.objects.filter(user=user).first()

#     def clean_secret_answer(self):
#         answer = self.cleaned_data.get('secret_answer')
#         if not self.account or not self.account.check_secret_answer(answer):
#             raise forms.ValidationError("Your secret answer is incorrect.", code='invalid_answer')
#         return answer

# class CustomSetPasswordForm(forms.Form):
#     new_password1 = forms.CharField(
#         label="New password",
#         widget=forms.PasswordInput,
#         strip=False,
#     )
#     new_password2 = forms.CharField(
#         label="New password confirmation",
#         strip=False,
#         widget=forms.PasswordInput,
#     )

#     def __init__(self, user, *args, **kwargs):
#         self.user = user
#         super().__init__(*args, **kwargs)

#     def clean_new_password2(self):
#         password_1 = self.cleaned_data.get("new_password1")
#         password_2 = self.cleaned_data.get("new_password2")
#         if password_1 and password_2 and password_1 != password_2:
#             raise forms.ValidationError("The two password fields didn't match.", code="password_mismatch")
#         return password_2

#     def clean_new_password1(self):
#         password = self.cleaned_data.get("new_password1")
#         validate_password(password, self.user)
#         return password

#     def save(self):
#         password = self.cleaned_data["new_password1"]
#         self.user.set_password(password)
#         self.user.save()
#         return self.user

# class ForgotPasswordSetPasswordForm(CustomSetPasswordForm):
#     otp_token = forms.CharField(required=True, label="6-Digit Authenticator Code")

#     def clean_otp_token(self):
#         token = self.cleaned_data.get('otp_token')
#         device = TOTPDevice.objects.filter(user=self.user, confirmed=True).first()
#         if not device or not device.verify_token(token):
#             raise forms.ValidationError("The 6-digit code is invalid.", code='invalid_token')
#         return token

# class SecretPhraseForm(forms.Form):
#     secret_phrase = forms.CharField(
#         widget=forms.Textarea(attrs={'rows': 3, 'cols': 40, 'class': 'vLargeTextField'}),
#         help_text="Enter your 15-word recovery phrase, separated by spaces. Store this phrase in a secure location.",
#         label="Secret Recovery Phrase"
#     )

#     def clean_secret_phrase(self):
#         phrase = self.cleaned_data.get('secret_phrase', '').strip()
#         if len(phrase.split()) != 15:
#             raise forms.ValidationError("The secret phrase must contain exactly 15 words.")
#         return phrase

# class LicenseKeyForm(forms.Form):
#     license_key = forms.CharField(label="License Key", max_length=100)

# class AlgoTradingSettingsForm(forms.ModelForm):
#     use_sector_filter = forms.BooleanField(required=False, label="Enable Sector Filter")
#     use_index_exit = forms.BooleanField(required=False, label="Enable Index-based Exit")
#     pnl_exit_enabled = forms.BooleanField(required=False, label="Enable P&L Based Exit")
#     use_sharia_compliant_stocks = forms.BooleanField(required=False, label="Use Sharia-Compliant Stock Filter")
#     intra_sector_filter_enabled = forms.BooleanField(required=False, label="Enable Intra-Sector Stock Selection")
#     pct_change_long_tolerance_band_enabled = forms.BooleanField(required=False, label="Enable Long Tolerance (Open/Low)")
#     pct_change_short_tolerance_band_enabled = forms.BooleanField(required=False, label="Enable Short Tolerance (Open/High)")
#     max_breakout_enabled = forms.BooleanField(required=False, label="Enable Max Breakout Filter")
#     long_entry_requires_day_high_break = forms.BooleanField(required=False, label="Require Day-High Break for Long Entry")
#     short_entry_requires_day_low_break = forms.BooleanField(required=False, label="Require Day-Low Break for Short Entry")
#     open_high_difference_threshold_enabled = forms.BooleanField(required=False, label="Enable Open-High Difference Filter")
#     open_low_difference_threshold_enabled = forms.BooleanField(required=False, label="Enable Open-Low Difference Filter")
#     pdh_break_entry_enabled = forms.BooleanField(required=False, label="Enable PDH Break OR Logic (Long Entry)")
#     pdl_break_entry_enabled = forms.BooleanField(required=False, label="Enable PDL Break OR Logic (Short Entry)")
#     volume_price_accumulation_enabled = forms.BooleanField(required=False, label="Enable Dynamic Volume Accumulation Filter")

#     class Meta:
#         model = Account
#         fields = [
#             'is_algotrading_active', 
#             'algotrading_capital',
#             'volatility_threshold',
#             'stock_price_start_range', 
#             'stock_price_end_range', 
#             'algotrading_volume',
#             'enforce_full_order',
#             'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
#             'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
            
#             # New Entry Filters
#             'intra_sector_filter_enabled',
#             'max_breakout_enabled', 

#             'pct_change_long_tolerance_band_enabled', 
#             'pct_change_short_tolerance_band_enabled',
#              # open-high/low difference & day-high/low requirements
#             'long_entry_requires_day_high_break',
#             'short_entry_requires_day_low_break',
#             'open_high_difference_threshold_enabled',
#             'open_low_difference_threshold_enabled',
#             'open_high_low_threshold_percentage',
#             # Removed Cost SL fields
#             # Dynamic Volume Accumulation
#             'volume_price_accumulation_enabled',
#             'volume_price_accumulation_multiplier',
#             # OR Logic Entry Preference (PDH/PDL)
#             'pdh_break_entry_enabled',
#             'pdl_break_entry_enabled',
#             # Money Power Filter
#             'money_power_filter_enabled',
#             'money_power_threshold',

#             # Existing Filters
#             'use_sharia_compliant_stocks',
#             'use_sector_filter', 'top_n_sectors',
#             'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time','trade_entry_end_time',
            
#             # Exit Settings
#             'algotrading_target_percentage',
#             'algotrading_stoploss_percentage',
#             'algotrading_trailing_stoploss_long_percentage',
#             'algotrading_trailing_stoploss_short_percentage',
#             'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 
#             'index_trailing_stoploss_long_percentage',
#             'index_trailing_stoploss_short_percentage',
#             'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
#         ]
#         widgets = {
#             'is_algotrading_active': forms.CheckboxInput(attrs={'class': 'engine-toggle'}), 
#             'enforce_full_order': forms.CheckboxInput(attrs={'class': 'engine-toggle'}),
#             'money_power_filter_enabled': forms.CheckboxInput(attrs={'class': 'engine-toggle'}),

#             'trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'long_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'short_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'stock_price_start_range': forms.NumberInput(attrs={'min': '10', 'step': '1'}),
#             'stock_price_end_range': forms.NumberInput(attrs={'min': '50', 'step': '1'}),
#             'trade_entry_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'open_high_difference_threshold_enabled': forms.CheckboxInput(),
#             'open_low_difference_threshold_enabled': forms.CheckboxInput(),
#             'money_power_threshold': forms.NumberInput(attrs={'min': '100000', 'step': '100000'}),
#             'volume_price_accumulation_multiplier': forms.NumberInput(attrs={'min': '1000000', 'step': '100000'}),

#         }
#         labels = {
#             'algotrading_capital': 'Capital per Trade (₹)',
#             'volatility_threshold': 'Volatility Threshold (%)',
#             'algotrading_volume': 'Minimum Volume for Entry',
#             'enforce_full_order': 'Enforce Full Order Execution',
#             'top_n_candidates': 'Top N Stocks to Scan',
#             'gainer_change_threshold': 'Gainer Max % Change',
#             'loser_change_threshold': 'Loser Min % Change',
#             'top_n_sectors': 'Top N Sectors to Scan',
#             'index_target_percentage': 'Index Target (%)',
#             'index_stoploss_percentage': 'Index Stop Loss (%)',
#             'index_trailing_stoploss_long_percentage': 'Index Trailing SL Long (%)',
#             'index_trailing_stoploss_short_percentage': 'Index Trailing SL Short (%)',
#             'algotrading_target_percentage': 'Stock Target (%)',
#             'algotrading_stoploss_percentage': 'Stock Stop Loss (%)',
#             'algotrading_trailing_stoploss_long_percentage': 'Stock Trailing SL Long (%)',
#             'algotrading_trailing_stoploss_short_percentage': 'Stock Trailing SL Short (%)',
#             'pnl_profit_target_percentage': 'Daily Profit Target (%)',
#             'pnl_stoploss_percentage': 'Daily Stop Loss (%)',
#             'brokerage_points_per_trade': 'Brokerage per Trade (₹)',
#             'money_power_threshold': 'Money Power Threshold (Volume * Price)',
#             'volume_price_accumulation_multiplier': 'Money Power Multiplier (₹/min)',
#             'volume_price_accumulation_enabled': 'Enable Dynamic Volume Accumulation Filter',
        
#         }

#     def clean(self):
#         cleaned_data = super().clean()
#         start_price = cleaned_data.get('stock_price_start_range')
#         end_price = cleaned_data.get('stock_price_end_range')
        
#         if start_price and end_price and start_price >= end_price:
#             raise forms.ValidationError("Start price must be less than end price")
        
#         return cleaned_data

# class OptionsTradingSettingsForm(forms.ModelForm):
#     """A form for users to configure their live options trading settings."""
#     class Meta:
#         model = Account
#         fields = [
#             'is_option_trading_active',
#             'option_wallet',
#             'option_per_trade_capital', 
#             'option_lots',
#             'option_strike_percentage',
#             'option_max_total_trades',
#             'option_max_call_trades',
#             'option_max_lot_size_limit',
#             'option_max_put_trades',
#             'option_target_percentage',
#             'option_sl_percentage',
#             'option_trailing_sl_percentage',
#             'option_pnl_exit_enabled',
#             'option_pnl_profit_target',
#             'option_pnl_stop_loss',
#             'option_trading_start_time',
#             'option_call_start_time',
#             'option_put_start_time',
#             'option_trading_end_time',
#             'option_use_sector_filter',
#             'option_top_n_sectors',
#             'option_gainer_change_threshold',
#             'option_loser_change_threshold',
#             'option_volatility_threshold'
#         ]
#         widgets = {
#              'is_option_trading_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),

#              'option_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#              'option_use_sector_filter': forms.CheckboxInput({'class': 'form-check-input'}),
#              'option_trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#              'option_call_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#              'option_put_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#              'option_trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#              'option_per_trade_capital': forms.NumberInput(attrs={
#                  'min': 0, 'step': 100, 'placeholder': 'e.g. 30000', 'class': 'form-control'
#              }),
#              'option_lots': forms.NumberInput(attrs={'min': 1, 'step': 1, 'class': 'form-control'}),
#              'option_wallet': forms.NumberInput(attrs={'min': 0, 'step': 100, 'class': 'form-control'}),
#              }

#     def clean(self):
#         cleaned = super().clean()

#         per_trade = cleaned.get('option_per_trade_capital')
#         lots = cleaned.get('option_lots')

#         if per_trade is not None:
#             try:
#                 per_trade_val = int(per_trade)
#             except Exception:
#                 self.add_error('option_per_trade_capital', 'Enter a valid integer amount for Per-trade Capital.')
#                 return cleaned
#             if per_trade_val <= 0:
#                 self.add_error('option_per_trade_capital', 'Per-trade capital must be a positive amount (or leave blank to use Lots).')

#         if not per_trade:
#             if not lots or int(lots) < 1:
#                 self.add_error('option_lots', 'Enter Lots per trade (used when Per-trade Capital is not set).')

#         return cleaned

# class RetestBreakoutSettingsForm(forms.ModelForm):
#     """A form to configure the retest breakout trading engine."""
#     class Meta:
#         model = Account
#         fields = [
#             'is_retest_active', 
#             'retest_capital',
#             'retest_max_total_trades', 'retest_max_buy_trades', 'retest_max_sell_trades',
#             'retest_timeframe', 'retest_start_time', 'retest_end_time',
#             'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
#             'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
#             'retest_use_sector_filter', 'retest_top_n_sectors',
#             'retest_gainer_change_threshold', 'retest_loser_change_threshold',
#             'retest_use_sharia_compliant_stocks',
#             'retest_per_index_trades',
#             'retest_min_volume'
#         ]
#         widgets = {
#             'is_retest_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'retest_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'retest_use_sector_filter': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'retest_use_sharia_compliant_stocks': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'retest_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'retest_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'retest_timeframe': forms.NumberInput(attrs={'type': 'number', 'step': '1', 'min': '1'}),
#             'retest_capital': forms.NumberInput(attrs={'min': '1000', 'step': '100'}),
#             'retest_max_total_trades': forms.NumberInput(attrs={'min': '1', 'max': '20', 'step': '1'}),
#             'retest_max_buy_trades': forms.NumberInput(attrs={'min': '1', 'max': '10', 'step': '1'}),
#             'retest_max_sell_trades': forms.NumberInput(attrs={'min': '1', 'max': '10', 'step': '1'}),
#             'retest_top_n_sectors': forms.NumberInput(attrs={'min': '1', 'max': '5', 'step': '1'}),
#             'retest_per_index_trades': forms.NumberInput(attrs={'min': '1', 'max': '5', 'step': '1'}),
#             'retest_min_volume': forms.NumberInput(attrs={'min': '100', 'step': '100'}),
#         }
#         labels = {
#             'is_retest_active': 'Enable Retest Breakout Engine',
#             'retest_capital': 'Capital per Trade (₹)',
#             'retest_max_total_trades': 'Max Total Trades/Day',
#             'retest_max_buy_trades': 'Max Long Trades/Day',
#             'retest_max_sell_trades': 'Max Short Trades/Day',
#             'retest_timeframe': 'Candle Timeframe (mins)',
#             'retest_start_time': 'Trading Start Time',
#             'retest_end_time': 'Trading End Time',
#             'retest_target_percentage': 'Target (%)',
#             'retest_sl_percentage': 'Stop Loss (%)',
#             'retest_tsl_percentage': 'Trailing SL (%)',
#             'retest_pnl_exit_enabled': 'Enable P&L Based Exit',
#             'retest_pnl_profit_target': 'Daily Profit Target (%)',
#             'retest_pnl_stop_loss': 'Daily Stop Loss (%)',
#             'retest_use_sector_filter': 'Use Top Gainer/Loser Sector Filter',
#             'retest_top_n_sectors': 'Top N Sectors to Scan',
#             'retest_gainer_change_threshold': 'Gainer Change Threshold (%)',
#             'retest_loser_change_threshold': 'Loser Change Threshold (%)',
#             'retest_use_sharia_compliant_stocks': 'Use Sharia-Compliant Filter',
#             'retest_per_index_trades': 'Max Trades per Index',
#             'retest_min_volume': 'Minimum Volume for Entry',
#         }

#     def clean(self):
#         cleaned_data = super().clean()
#         max_total = cleaned_data.get('retest_max_total_trades')
#         max_buy = cleaned_data.get('retest_max_buy_trades')
#         max_sell = cleaned_data.get('retest_max_sell_trades')
#         if max_buy and max_sell and max_total and (max_buy + max_sell > max_total):
#             raise forms.ValidationError("Total trades must be at least the sum of long and short trades.")
#         return cleaned_data

# class BTSTSettingsForm(forms.ModelForm):
#     """A form for users to configure their BTST trading settings on the dashboard."""
#     class Meta:
#         model = Account
#         fields = [
#             'is_btst_active', 'btst_capital',
#             'btst_timeframe', 'btst_rsi_min', 'btst_rsi_max',
#             'btst_bollinger_upper_cross', 'btst_bollinger_lower_cross',
#             'btst_ltp_cross_resistance', 'btst_adx_min', 'btst_adx_max',
#             'btst_consolidation_breakout'
#         ]
#         widgets = {
#             'is_btst_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'btst_bollinger_upper_cross': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'btst_bollinger_lower_cross': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'btst_ltp_cross_resistance': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'btst_consolidation_breakout': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
#             'btst_timeframe': forms.Select(attrs={'class': 'form-select'}),
#         }
#         labels = {
#             'is_btst_active': 'Enable BTST Trading',
#             'btst_capital': 'Capital per Trade (₹)',
#             'btst_timeframe': 'Candle Timeframe',
#             'btst_rsi_min': 'RSI Lower Limit (10-95)',
#             'btst_rsi_max': 'RSI Upper Limit (10-95)',
#             'btst_bollinger_upper_cross': 'Upper Bollinger Band Cross',
#             'btst_bollinger_lower_cross': 'Lower Bollinger Band Cross',
#             'btst_ltp_cross_resistance': 'LTP Crosses Old Resistance',
#             'btst_adx_min': 'ADX Lower Limit (5-70)',
#             'btst_adx_max': 'ADX Upper Limit (5-70)',
#             'btst_consolidation_breakout': 'Consolidation Breakout',
#         }

# class CustomAlgoInquiryForm(forms.ModelForm):
#     class Meta:
#         model = CustomAlgoInquiry
#         fields = ['email', 'strategy_requirements']
#         widgets = {
#             'strategy_requirements': forms.Textarea(attrs={
#                 'rows': 8,
#                 'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
#                 'placeholder': "Describe your entry conditions, exit rules, stop loss, target, and any indicators you use..."
#             }),
#             'email': forms.EmailInput(attrs={
#                 'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
#                 'placeholder': 'you@example.com'
#             })
#         }
#         labels = {
#             'strategy_requirements': 'Your Strategy Requirements',
#             'email': 'Your Email Address'
#         }
#     def clean_strategy_requirements(self):
#         data = self.cleaned_data['strategy_requirements']
#         return bleach.clean(data)

# class ChartinkStrategyForm(forms.ModelForm):
#     selected_indices = forms.MultipleChoiceField(
#         choices=[(symbol, symbol) for symbol in settings.INDEX_SYMBOLS],
#         widget=forms.CheckboxSelectMultiple,
#         required=False,
#         label="Select Sectors to Compare"
#     )

#     class Meta:
#         model = ChartinkStrategy
#         fields = [
#             'strategy_name', 'direction', 'start_time', 'end_time', 
#             'alert_name', 'gainer_loser_filter', 'selected_indices',
#             'trade_capital', 'total_trades_per_day', 'target_percentage', 
#             'stoploss_percentage', 'trailing_stoploss_percentage', 
#             'index_exit_enabled', 'time_based_exit_minutes', 'chartink_conditions'
#         ]
#         widgets = {
#             'start_time': forms.TimeInput(attrs={'type': 'time'}),
#             'end_time': forms.TimeInput(attrs={'type': 'time'}),
#             'chartink_conditions': forms.Textarea(attrs={
#                 'placeholder': "e.g., [0] 15 minute close > [0] 15 minute sma(close, 20)",
#                 'rows': 6
#             }),
#         }
#         labels = {
#             'strategy_name': "Strategy Name",
#             'direction': "Direction of Entry",
#             'start_time': "Strategy Start Time",
#             'end_time': "Strategy End Time",
#             'alert_name': "Chartink Alert Name (Optional)",
#             'gainer_loser_filter': "Top Gainer/Loser Sector Filter",
#             'selected_indices': "Select Sectors to Compare",
#             'trade_capital': "Per Trade Capital",
#             'total_trades_per_day': "Total Trades per Day",
#             'target_percentage': "Target (%)",
#             'stoploss_percentage': "Stop Loss (%)",
#             'trailing_stoploss_percentage': "Trailing Stop Loss (%)",
#             'index_exit_enabled': "Index-Based Exit",
#             'time_based_exit_minutes': "Time-Based Exit (Minutes)",
#             'chartink_conditions': "Strategy Conditions (Paste from Chartink)",
#         }


#     def clean_chartink_conditions(self):
#         data = self.cleaned_data.get('chartink_conditions', '')
#         return bleach.clean(data)

# # -------------------------
# # Cash Breakout Engine Forms
# # -------------------------

# class BreakoutCashSettingsForm(forms.ModelForm):
#     breakout_max_total_trades = forms.IntegerField(required=False, label="Max Total Trades/Day (Breakout)")
#     breakout_start_time = forms.TimeField(required=False, label="Trading Start Time")
#     breakout_end_time = forms.TimeField(required=False, label="Trading End Time")
#     breakout_entry_end_time = forms.TimeField(required=False, label="Entry End Time")
#     breakout_per_trade_sl_amount = forms.IntegerField(required=False, label="Per Trade Max SL (₹)")
#     breakout_volume_price_threshold = forms.FloatField(required=False, label="Min Volume x Price (₹)")
#     breakout_top_n_sectors = forms.IntegerField(required=False, label="Top N Sectors to Scan for Breakout")
#     breakout_use_sector_filter = forms.BooleanField(required=False, label="Use Top N Sector Filter")
#     breakout_pnl_exit_enabled = forms.BooleanField(required=False, label="Enable Daily P&L Exit (₹)")
#     breakout_pnl_profit_target_amount = forms.FloatField(required=False, label="Daily Profit Target (₹)")
#     breakout_pnl_stop_loss_amount = forms.FloatField(required=False, label="Daily Stop Loss (₹)")

#     class Meta:
#         model = Account
#         fields = [
#             'is_breakout_cash_active',
#             'breakout_per_trade_sl_amount',
#             'breakout_volume_price_threshold',
#             'breakout_max_total_trades',
#             'breakout_top_n_sectors',
#             'breakout_use_sector_filter',
#             'breakout_start_time',
#             'breakout_end_time',
#             'breakout_entry_end_time',
#              # P&L Exit Fields
#             'breakout_pnl_exit_enabled',
#             'breakout_pnl_profit_target_amount',
#             'breakout_pnl_stop_loss_amount',
#             # Removed Cost SL fields
#         ]
#         widgets = {
#             'is_breakout_cash_active': forms.CheckboxInput(attrs={'class': 'form-check-input engine-toggle'}),
#             'breakout_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'breakout_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'breakout_entry_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'breakout_volume_price_threshold': forms.NumberInput(attrs={'min': '10000', 'step': '10000'}),
#             'breakout_pnl_profit_target_amount': forms.NumberInput(attrs={'min': '0.01', 'step': '100'}),
#             'breakout_pnl_stop_loss_amount': forms.NumberInput(attrs={'min': '0.01', 'step': '100'}),
#         }
#         labels = {
#             'is_breakout_cash_active': 'Enable Breakout Cash Trading (Long)',
#             'breakout_per_trade_sl_amount': 'Per Trade Max SL (₹)',
#             'breakout_volume_price_threshold': 'Min Volume x Price (₹)',
#             'breakout_max_total_trades': 'Max Total Trades/Day (Breakout)',
#             'breakout_top_n_sectors': 'Top N Sectors to Scan for Breakout',
#             'breakout_use_sector_filter': 'Use Top N Sector Filter',
#             'breakout_start_time': 'Trading Start Time',
#             'breakout_end_time': 'Trading End Time',
#             'breakout_entry_end_time': 'Entry End Time',
#             'breakout_pnl_exit_enabled': 'Enable Daily P&L Exit (₹)',
#             'breakout_pnl_profit_target_amount': 'Daily Profit Target (₹)',
#             'breakout_pnl_stop_loss_amount': 'Daily Stop Loss (₹)',
#         }


# # --- NEW: Cash Breakdown Engine Forms ---
# class BreakdownCashSettingsForm(forms.ModelForm):
#     breakdown_max_total_trades = forms.IntegerField(required=False, label="Max Total Trades/Day (Breakdown)")
#     breakdown_start_time = forms.TimeField(required=False, label="Short Trading Start Time")
#     breakdown_end_time = forms.TimeField(required=False, label="Short Trading End Time")
#     breakdown_entry_end_time = forms.TimeField(required=False, label="Short Entry End Time")
#     breakdown_per_trade_sl_amount = forms.IntegerField(required=False, label="Short Per Trade Max SL (₹)")
#     breakdown_volume_price_threshold = forms.FloatField(required=False, label="Short Min Volume x Price (₹)")
#     breakdown_top_n_sectors = forms.IntegerField(required=False, label="Short Top N Sectors to Scan")
#     breakdown_use_sector_filter = forms.BooleanField(required=False, label="Short Use Top N Sector Filter")
#     breakdown_pnl_exit_enabled = forms.BooleanField(required=False, label="Short Enable Daily P&L Exit (₹)")
#     breakdown_pnl_profit_target_amount = forms.FloatField(required=False, label="Short Daily Profit Target (₹)")
#     breakdown_pnl_stop_loss_amount = forms.FloatField(required=False, label="Short Daily Stop Loss (₹)")

#     class Meta:
#         model = Account
#         fields = [
#             'is_breakdown_cash_active',
#             'breakdown_per_trade_sl_amount',
#             'breakdown_volume_price_threshold',
#             'breakdown_max_total_trades',
#             'breakdown_top_n_sectors',
#             'breakdown_use_sector_filter',
#             'breakdown_start_time',
#             'breakdown_end_time',
#             'breakdown_entry_end_time',
#              # P&L Exit Fields
#             'breakdown_pnl_exit_enabled',
#             'breakdown_pnl_profit_target_amount',
#             'breakdown_pnl_stop_loss_amount',
#         ]
#         widgets = {
#             'is_breakdown_cash_active': forms.CheckboxInput(attrs={'class': 'form-check-input engine-toggle'}),
#             'breakdown_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'breakdown_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'breakdown_entry_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'breakdown_volume_price_threshold': forms.NumberInput(attrs={'min': '10000', 'step': '10000'}),
#             'breakdown_pnl_profit_target_amount': forms.NumberInput(attrs={'min': '0.01', 'step': '100'}),
#             'breakdown_pnl_stop_loss_amount': forms.NumberInput(attrs={'min': '0.01', 'step': '100'}),
#         }
#         labels = {
#             'is_breakdown_cash_active': 'Enable Breakdown Cash Trading (Short)',
#             'breakdown_per_trade_sl_amount': 'Per Trade Max SL (₹)',
#             'breakdown_volume_price_threshold': 'Min Volume x Price (₹)',
#             'breakdown_max_total_trades': 'Max Total Trades/Day (Breakdown)',
#             'breakdown_top_n_sectors': 'Top N Sectors to Scan for Breakdown',
#             'breakdown_use_sector_filter': 'Use Top N Sector Filter',
#             'breakdown_start_time': 'Trading Start Time',
#             'breakdown_end_time': 'Trading End Time',
#             'breakdown_entry_end_time': 'Entry End Time',
#             'breakdown_pnl_exit_enabled': 'Enable Daily P&L Exit (₹)',
#             'breakdown_pnl_profit_target_amount': 'Daily Profit Target (₹)',
#             'breakdown_pnl_stop_loss_amount': 'Daily Stop Loss (₹)',
#         }
import re

from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password
from django_otp.plugins.otp_totp.models import TOTPDevice
from .models import Account, User, CustomAlgoInquiry, UserProfile, UserBatch
import bleach
from django.conf import settings
from django.core.exceptions import ValidationError
from .models import ChartinkStrategy
PLACEHOLDER_SECRET = '••••••••••••••••••••SECRET••••••••••••••••••••'

class AccountForm(forms.ModelForm):
    api_secret = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)
    
    class Meta:
        model = Account
        fields = ['account_name', 'api_key', 'api_secret']
        widgets = {
            'api_key': forms.PasswordInput(render_value=True),
            'api_secret': forms.PasswordInput(render_value=True),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            if self.instance.api_key:
                self.initial['api_key'] = PLACEHOLDER_SECRET
            if self.instance.api_secret:
                self.initial['api_secret'] = PLACEHOLDER_SECRET

    def clean(self):
        cleaned_data = super().clean()
        sensitive_fields = ['api_key', 'api_secret']
        for field_name in sensitive_fields:
            if cleaned_data.get(field_name) == PLACEHOLDER_SECRET:
                cleaned_data.pop(field_name, None)
        return cleaned_data

class TradingSettingsForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = [
            'trade_capital', 'manual_option_lots', 'manual_option_strike_percentage',
            'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage',
            'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage'
        ]
        labels = {
            'trade_capital': 'Manual Cash Capital (₹)',
            'manual_option_lots': 'Manual Option Lots',
            'manual_option_strike_percentage': 'Manual Strike Distance (%)',
            'telegram_bot_token': 'Telegram Bot Token',
            'telegram_chat_id': 'Telegram Chat ID',
            'cash_target_percentage': 'Telegram Cash Target (%)',
            'cash_sl_percentage': 'Telegram Cash SL (%)',
            'telegram_option_target_percentage': 'Telegram Opt Target (%)',
            'telegram_option_sl_percentage': 'Telegram Opt SL (%)',
        }

class CustomSignupForm(UserCreationForm):
    phone_number = forms.CharField(
        max_length=15, 
        required=True,
        help_text="Enter a valid 10-digit phone number.",
        widget=forms.TextInput(attrs={'placeholder': 'e.g. 1234567890'})
    )
    secret_question = forms.ChoiceField(choices=Account.SECRET_QUESTION_CHOICES, required=True)
    secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Answer")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "phone_number")
        field_classes = {'username': forms.EmailField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Email Address"
        self.fields['username'].help_text = "This will be your username."
        self.field_order = [
            'username', 'password', 'password2',
            'phone_number',
            'secret_question', 'secret_answer'
        ]
    
    def clean_phone_number(self):
        phone_number = self.cleaned_data.get('phone_number')
        if not re.match(r'^\d{10,15}$', phone_number):
            raise ValidationError("Please enter a valid phone number with 10 to 15 digits.")
        return phone_number

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["username"]
        if commit:
            user.save()
        return user

class CustomAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Email Address"

class ForgotPasswordStep1Form(forms.Form):
    username = forms.CharField(max_length=150, label="Username (Your Email Address)")

class ForgotPasswordSecretAnswerForm(forms.Form):
    secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.account = Account.objects.filter(user=user).first()

    def clean_secret_answer(self):
        answer = self.cleaned_data.get('secret_answer')
        if not self.account or not self.account.check_secret_answer(answer):
            raise forms.ValidationError("Your secret answer is incorrect.", code='invalid_answer')
        return answer

class CustomSetPasswordForm(forms.Form):
    new_password1 = forms.CharField(
        label="New password",
        widget=forms.PasswordInput,
        strip=False,
    )
    new_password2 = forms.CharField(
        label="New password confirmation",
        strip=False,
        widget=forms.PasswordInput,
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_new_password2(self):
        password_1 = self.cleaned_data.get("new_password1")
        password_2 = self.cleaned_data.get("new_password2")
        if password_1 and password_2 and password_1 != password_2:
            raise forms.ValidationError("The two password fields didn't match.", code="password_mismatch")
        return password_2

    def clean_new_password1(self):
        password = self.cleaned_data.get("new_password1")
        validate_password(password, self.user)
        return password

    def save(self):
        password = self.cleaned_data["new_password1"]
        self.user.set_password(password)
        self.user.save()
        return self.user

class ForgotPasswordSetPasswordForm(CustomSetPasswordForm):
    otp_token = forms.CharField(required=True, label="6-Digit Authenticator Code")

    def clean_otp_token(self):
        token = self.cleaned_data.get('otp_token')
        device = TOTPDevice.objects.filter(user=self.user, confirmed=True).first()
        if not device or not device.verify_token(token):
            raise forms.ValidationError("The 6-digit code is invalid.", code='invalid_token')
        return token

class SecretPhraseForm(forms.Form):
    secret_phrase = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3, 'cols': 40, 'class': 'vLargeTextField'}),
        help_text="Enter your 15-word recovery phrase, separated by spaces. Store this phrase in a secure location.",
        label="Secret Recovery Phrase"
    )

    def clean_secret_phrase(self):
        phrase = self.cleaned_data.get('secret_phrase', '').strip()
        if len(phrase.split()) != 15:
            raise forms.ValidationError("The secret phrase must contain exactly 15 words.")
        return phrase

class LicenseKeyForm(forms.Form):
    license_key = forms.CharField(label="License Key", max_length=100)

class AlgoTradingSettingsForm(forms.ModelForm):
    use_sector_filter = forms.BooleanField(required=False, label="Enable Sector Filter")
    use_index_exit = forms.BooleanField(required=False, label="Enable Index-based Exit")
    pnl_exit_enabled = forms.BooleanField(required=False, label="Enable P&L Based Exit")
    use_sharia_compliant_stocks = forms.BooleanField(required=False, label="Use Sharia-Compliant Stock Filter")
    class Meta:
        model = Account
        fields = [
            'is_algotrading_active', 
            'algotrading_capital',
            'enforce_full_order',
            'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
            'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
            'use_sharia_compliant_stocks',
            'use_sector_filter', 'top_n_sectors',
            'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
            
            # <-- ADD THESE three fields so they will render in the form/template
            'algotrading_target_percentage',
            'algotrading_stoploss_percentage',
            'algotrading_trailing_stoploss_percentage',
            'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
            'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
        ]
        widgets = {
            'is_algotrading_active': forms.CheckboxInput(attrs={'class': 'engine-toggle'}), 
            'enforce_full_order': forms.CheckboxInput(attrs={'class': 'engine-toggle'}),
            'trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'long_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'short_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
        }
        labels = {
            'algotrading_capital': 'Capital per Trade (₹)',
             'enforce_full_order': 'Enforce Full Order Execution',
            'top_n_candidates': 'Top N Stocks to Scan',
            'gainer_change_threshold': 'Gainer Max % Change',
            'loser_change_threshold': 'Loser Min % Change',
            'top_n_sectors': 'Top N Sectors to Scan',
            'index_target_percentage': 'Index Target (%)',
            'index_stoploss_percentage': 'Index Stop Loss (%)',
            'index_trailing_stoploss_percentage': 'Index Trailing SL (%)',
            'algotrading_target_percentage': 'Stock Target (%)',
            'algotrading_stoploss_percentage': 'Stock Stop Loss (%)',
            'algotrading_trailing_stoploss_percentage': 'Stock Trailing SL (%)',
            'pnl_profit_target_percentage': 'Daily Profit Target (%)',
            'pnl_stoploss_percentage': 'Daily Stop Loss (%)',
            'brokerage_points_per_trade': 'Brokerage per Trade (₹)',
        }
class OptionsTradingSettingsForm(forms.ModelForm):
    """
    A form for users to configure their live options trading settings.
    """
    class Meta:
        model = Account
        fields = [
            'is_option_trading_active',
            'option_wallet',
            'option_lots',
            'option_strike_percentage',
            'option_max_total_trades',
            'option_max_call_trades',
            'option_max_lot_size_limit',
            'option_max_put_trades',
            'option_target_percentage',
            'option_sl_percentage',
            'option_trailing_sl_percentage',
            'option_pnl_exit_enabled',
            'option_pnl_profit_target',
            'option_pnl_stop_loss',
            'option_trading_start_time',
            'option_call_start_time',
            'option_put_start_time',
            'option_trading_end_time',
            'option_use_sector_filter',
            'option_top_n_sectors',
            'option_gainer_change_threshold',
            'option_loser_change_threshold',
        ]
        widgets = {
            'is_option_trading_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'option_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'option_use_sector_filter': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'option_trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'option_call_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'option_put_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'option_trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
        }

class RetestBreakoutSettingsForm(forms.ModelForm):
    """A form to configure the retest breakout trading engine."""
    class Meta:
        model = Account
        fields = [
            'is_retest_active', 'retest_capital',
            'retest_max_total_trades', 'retest_max_buy_trades',
            'retest_timeframe', 'retest_start_time', 'retest_end_time',
            'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
            'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
            'retest_use_sector_filter', 'retest_top_n_sectors',
            'retest_gainer_change_threshold', 'retest_use_sharia_compliant_stocks',
        ]
        widgets = {
            'is_retest_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_use_sector_filter': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_use_sharia_compliant_stocks': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'retest_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'retest_timeframe': forms.NumberInput(attrs={'type': 'number', 'step': '1', 'min': '1'}),
        }
        labels = {
            'is_retest_active': 'Enable Retest Breakout Engine',
            'retest_capital': 'Capital per Trade (₹)',
            'retest_max_total_trades': 'Max Total Trades/Day',
            'retest_max_buy_trades': 'Max Buy Trades/Day',
            'retest_timeframe': 'Candle Timeframe (mins)',
            'retest_start_time': 'Trading Start Time',
            'retest_end_time': 'Trading End Time',
            'retest_target_percentage': 'Target (%)',
            'retest_sl_percentage': 'Stop Loss (%)',
            'retest_tsl_percentage': 'Trailing SL (%)',
            'retest_pnl_exit_enabled': 'Enable P&L Based Exit',
            'retest_pnl_profit_target': 'Daily Profit Target (%)',
            'retest_pnl_stop_loss': 'Daily Stop Loss (%)',
            'retest_use_sector_filter': 'Use Top Gainer Sector Filter',
            'retest_top_n_sectors': 'Top N Sectors to Scan',
            'retest_gainer_change_threshold': 'Max % Change for Entry',
            'retest_use_sharia_compliant_stocks': 'Use Sharia-Compliant Filter',
        }
class BTSTSettingsForm(forms.ModelForm):
    """
    A form for users to configure their BTST trading settings on the dashboard.
    All fields are for user reference, except 'btst_capital'.
    """
    class Meta:
        model = Account
        fields = [
            'is_btst_active', 'btst_capital',
            'btst_timeframe', 'btst_rsi_min', 'btst_rsi_max',
            'btst_bollinger_upper_cross', 'btst_bollinger_lower_cross',
            'btst_ltp_cross_resistance', 'btst_adx_min', 'btst_adx_max',
            'btst_consolidation_breakout'
        ]
        widgets = {
            'is_btst_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'btst_bollinger_upper_cross': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'btst_bollinger_lower_cross': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'btst_ltp_cross_resistance': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'btst_consolidation_breakout': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'btst_timeframe': forms.Select(attrs={'class': 'form-select'}),
        }
        labels = {
            'is_btst_active': 'Enable BTST Trading',
            'btst_capital': 'Capital per Trade (₹)',
            'btst_timeframe': 'Candle Timeframe',
            'btst_rsi_min': 'RSI Lower Limit (10-95)',
            'btst_rsi_max': 'RSI Upper Limit (10-95)',
            'btst_bollinger_upper_cross': 'Upper Bollinger Band Cross',
            'btst_bollinger_lower_cross': 'Lower Bollinger Band Cross',
            'btst_ltp_cross_resistance': 'LTP Crosses Old Resistance',
            'btst_adx_min': 'ADX Lower Limit (5-70)',
            'btst_adx_max': 'ADX Upper Limit (5-70)',
            'btst_consolidation_breakout': 'Consolidation Breakout',
        }
class CustomAlgoInquiryForm(forms.ModelForm):
    class Meta:
        model = CustomAlgoInquiry
        fields = ['email', 'strategy_requirements']
        widgets = {
            'strategy_requirements': forms.Textarea(attrs={
                'rows': 8,
                'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
                'placeholder': "Describe your entry conditions, exit rules, stop loss, target, and any indicators you use..."
            }),
            'email': forms.EmailInput(attrs={
                'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
                'placeholder': 'you@example.com'
            })
        }
        labels = {
            'strategy_requirements': 'Your Strategy Requirements',
            'email': 'Your Email Address'
        }
    def clean_strategy_requirements(self):
        data = self.cleaned_data['strategy_requirements']
        return bleach.clean(data)
class ChartinkStrategyForm(forms.ModelForm):
    selected_indices = forms.MultipleChoiceField(
        choices=[(symbol, symbol) for symbol in settings.INDEX_SYMBOLS],
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Select Sectors to Compare"
    )

    class Meta:
        model = ChartinkStrategy
        fields = [
            'strategy_name', 'direction', 'start_time', 'end_time', 
            'alert_name', 'gainer_loser_filter', 'selected_indices',
            'trade_capital', 'total_trades_per_day', 'target_percentage', 
            'stoploss_percentage', 'trailing_stoploss_percentage', 
            'index_exit_enabled', 'time_based_exit_minutes', 'chartink_conditions'
        ]
        widgets = {
            'start_time': forms.TimeInput(attrs={'type': 'time'}),
            'end_time': forms.TimeInput(attrs={'type': 'time'}),
            'chartink_conditions': forms.Textarea(attrs={
                'placeholder': "e.g., [0] 15 minute close > [0] 15 minute sma(close, 20)",
                'rows': 6
            }),
        }
        labels = {
            'strategy_name': "Strategy Name",
            'direction': "Direction of Entry",
            'start_time': "Strategy Start Time",
            'end_time': "Strategy End Time",
            'alert_name': "Chartink Alert Name (Optional)",
            'gainer_loser_filter': "Top Gainer/Loser Sector Filter",
            'selected_indices': "Select Sectors to Compare",
            'trade_capital': "Per Trade Capital",
            'total_trades_per_day': "Total Trades per Day",
            'target_percentage': "Target (%)",
            'stoploss_percentage': "Stop Loss (%)",
            'trailing_stoploss_percentage': "Trailing Stop Loss (%)",
            'index_exit_enabled': "Index-Based Exit",
            'time_based_exit_minutes': "Time-Based Exit (Minutes)",
            'chartink_conditions': "Strategy Conditions (Paste from Chartink)",
        }


    def clean_chartink_conditions(self):
        data = self.cleaned_data.get('chartink_conditions', '')
        return bleach.clean(data)