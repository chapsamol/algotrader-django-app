from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from django.contrib.auth.hashers import make_password, check_password
import uuid
from django.conf import settings
from django_cryptography.fields import encrypt

class Account(models.Model):
    SECRET_QUESTION_CHOICES = [
        ('pet', 'What was your first pet\'s name?'),
        ('city', 'In what city were you born?'),
        ('maiden_name', 'What is your mother\'s maiden name?'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    account_name = models.CharField(max_length=100)
    is_master = models.BooleanField(default=False)
    
    api_key = encrypt(models.CharField(max_length=255, blank=True, null=True))
    api_secret = encrypt(models.CharField(max_length=255, blank=True, null=True))
    access_token = encrypt(models.TextField(blank=True, null=True))

    # Security fields
    secret_question = models.CharField(max_length=20, choices=SECRET_QUESTION_CHOICES, default='pet')
    secret_answer_hash = models.CharField(max_length=128, null=True, blank=True)
    secret_phrase = encrypt(models.TextField(blank=True, null=True))
    is_2fa_enabled = models.BooleanField(default=False)

    # Subscription expiry fields
    dashboard_expiry = models.DateTimeField(null=True, blank=True)
    algotrading_expiry = models.DateTimeField(null=True, blank=True)
    chartink_algo_expiry = models.DateTimeField(null=True, blank=True)
    full_course_expiry = models.DateTimeField(null=True, blank=True)

    # Trading settings
    trade_capital = models.FloatField(default=5000)
    manual_option_lots = models.IntegerField(default=1)
    manual_option_strike_percentage = models.FloatField(default=0.3)
    telegram_bot_token = models.CharField(max_length=255, blank=True, null=True)
    telegram_chat_id = models.CharField(max_length=255, blank=True, null=True)
    cash_target_percentage = models.FloatField(default=1.0)
    cash_sl_percentage = models.FloatField(default=1.0)
    telegram_option_target_percentage = models.FloatField(default=20.0)
    telegram_option_sl_percentage = models.FloatField(default=20.0)

    # Algotrading settings
    is_algotrading_active = models.BooleanField(default=False)
    algotrading_capital = models.FloatField(default=5000)
    enforce_full_order = models.BooleanField(default=True)
    max_total_trades_per_day = models.IntegerField(default=10)
    max_buy_trades_per_day = models.IntegerField(default=5)
    max_sell_trades_per_day = models.IntegerField(default=5)
    top_n_candidates = models.IntegerField(default=5)
    gainer_change_threshold = models.FloatField(default=5.0)
    loser_change_threshold = models.FloatField(default=-5.0)
    use_sector_filter = models.BooleanField(default=False)
    top_n_sectors = models.IntegerField(default=3)
    trading_start_time = models.TimeField(default='09:30:00')
    trading_end_time = models.TimeField(default='15:00:00')
    long_entry_start_time = models.TimeField(default='09:30:00')
    short_entry_start_time = models.TimeField(default='09:30:00')
    use_index_exit = models.BooleanField(default=False)
    index_target_percentage = models.FloatField(default=1.0)
    index_stoploss_percentage = models.FloatField(default=1.0)
    index_trailing_stoploss_percentage = models.FloatField(default=0.5)
    algotrading_target_percentage = models.FloatField(default=1.0)
    algotrading_stoploss_percentage = models.FloatField(default=1.0)
    algotrading_trailing_stoploss_percentage = models.FloatField(default=0.5)
    pnl_exit_enabled = models.BooleanField(default=False)
    pnl_profit_target_percentage = models.FloatField(default=2.0)
    pnl_stoploss_percentage = models.FloatField(default=1.0)
    brokerage_points_per_trade = models.FloatField(default=0.01)

    # Options trading settings
    is_option_trading_active = models.BooleanField(default=False)
    option_wallet = models.FloatField(default=10000)
    option_lots = models.IntegerField(default=1)
    option_strike_percentage = models.FloatField(default=0.3)
    option_max_total_trades = models.IntegerField(default=10)
    option_max_call_trades = models.IntegerField(default=5)
    option_max_put_trades = models.IntegerField(default=5)
    option_target_percentage = models.FloatField(default=20.0)
    option_sl_percentage = models.FloatField(default=20.0)
    option_trailing_sl_percentage = models.FloatField(default=10.0)
    option_pnl_exit_enabled = models.BooleanField(default=False)
    option_pnl_profit_target = models.FloatField(default=2000)
    option_pnl_stop_loss = models.FloatField(default=1000)
    option_trading_start_time = models.TimeField(default='09:30:00')
    option_call_start_time = models.TimeField(default='09:30:00')
    option_put_start_time = models.TimeField(default='09:30:00')
    option_trading_end_time = models.TimeField(default='15:00:00')
    option_use_sector_filter = models.BooleanField(default=False)
    option_top_n_sectors = models.IntegerField(default=3)
    option_gainer_change_threshold = models.FloatField(default=1.0)
    option_loser_change_threshold = models.FloatField(default=-1.0)

    @property
    def is_subscription_active(self):
        return self.dashboard_expiry and self.dashboard_expiry > timezone.now()

    @property
    def days_until_expiry(self):
        if self.dashboard_expiry:
            delta = self.dashboard_expiry - timezone.now()
            return max(0, delta.days)
        return 0

    def set_secret_answer(self, raw_answer):
        self.secret_answer_hash = make_password(raw_answer.strip().lower())

    def check_secret_answer(self, raw_answer):
        return check_password(raw_answer.strip().lower(), self.secret_answer_hash)

    def set_secret_phrase(self, raw_phrase):
        self.secret_phrase = raw_phrase

    def check_secret_phrase(self, raw_phrase):
        return self.secret_phrase == raw_phrase

    def __str__(self):
        return self.account_name

class Trade(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    symbol = models.CharField(max_length=100)
    transaction_type = models.CharField(max_length=4)
    trade_type = models.CharField(max_length=10)
    quantity = models.IntegerField(default=0)
    status = models.CharField(max_length=20, default='PENDING_ENTRY', db_index=True)
    entry_order_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    exit_order_id = models.CharField(max_length=100, null=True, blank=True)
    entry_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    exit_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    trade_group_id = models.UUIDField(default=uuid.uuid4, editable=False)

    def __str__(self):
        return f"{self.transaction_type} {self.quantity} of {self.symbol} @ {self.entry_price}"

class SimulationTrade(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    symbol = models.CharField(max_length=100)
    option_type = models.CharField(max_length=2)
    entry_price = models.FloatField(default=0.0)
    exit_price = models.FloatField(null=True, blank=True)
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    quantity = models.IntegerField(default=0)
    pnl = models.FloatField(default=0.0)
    status = models.CharField(max_length=10, default='OPEN')
    target_price = models.FloatField(default=0.0)
    stop_loss_price = models.FloatField(default=0.0)
    exit_reason = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return f"Simulated {self.option_type} on {self.symbol}"

class LicenseKey(models.Model):
    PLAN_CHOICES = [
        ('basic', 'Basic Plan'),
        ('premium', 'Premium Plan'),
        ('one_to_one', 'One-to-One Mentorship'),
        ('individual', 'Individual Course'),
    ]
    key = models.CharField(max_length=100, unique=True, default=uuid.uuid4)
    plan_type = models.CharField(max_length=20, choices=PLAN_CHOICES, default='basic')
    dashboard_duration = models.IntegerField(default=0, help_text="Duration in days for dashboard access")
    algotrading_duration = models.IntegerField(default=0, help_text="Duration in days for algotrading access")
    chartink_algo_duration = models.IntegerField(default=0, help_text="Duration in days for Chartink algo access")
    is_used = models.BooleanField(default=False)
    used_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_plan_type_display()} - {self.key}"

class AlgoTrade(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE, null=True)
    symbol = models.CharField(max_length=100)
    transaction_type = models.CharField(max_length=4)
    entry_price = models.DecimalField(max_digits=10, decimal_places=2, default=0.0)
    exit_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    quantity = models.IntegerField(default=0)
    status = models.CharField(max_length=10, default='OPEN')
    pnl = models.DecimalField(max_digits=10, decimal_places=2, default=0.0)
    exit_reason = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return f"Algo {self.transaction_type} {self.symbol}"

class Course(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField()

    def __str__(self):
        return self.title

class ClassRecording(models.Model):
    course = models.ForeignKey(Course, related_name='recordings', on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    youtube_url = models.URLField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)

    def __str__(self):
        return f"{self.course.title} - {self.title}"

class CustomAlgoInquiry(models.Model):
    email = models.EmailField()
    strategy_requirements = models.TextField()
    submitted_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Inquiry from {self.email} on {self.submitted_at.strftime('%Y-%m-%d')}"

class ChartinkStrategy(models.Model):
    DIRECTION_CHOICES = [('BUY', 'Buy (Long)'), ('SELL', 'Sell (Short)')]
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    strategy_name = models.CharField(max_length=100, default='Unnamed Strategy')
    direction = models.CharField(max_length=4, choices=DIRECTION_CHOICES, default='BUY')
    start_time = models.TimeField(default='09:30:00')
    end_time = models.TimeField(default='15:00:00')
    alert_name = models.CharField(max_length=100, blank=True, null=True)
    gainer_loser_filter = models.BooleanField(default=False)
    selected_indices = models.JSONField(default=list, blank=True)
    trade_capital = models.FloatField(default=0.0)
    total_trades_per_day = models.IntegerField(default=0)
    target_percentage = models.FloatField(default=0.0)
    stoploss_percentage = models.FloatField(default=0.0)
    trailing_stoploss_percentage = models.FloatField(default=0.0)
    index_exit_enabled = models.BooleanField(default=False)
    time_based_exit_minutes = models.IntegerField(blank=True, null=True)
    chartink_conditions = models.TextField(default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} - {self.strategy_name}"
