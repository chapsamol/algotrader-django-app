from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class Account(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='accounts')
    account_name = models.CharField(max_length=100)
    api_key = models.CharField(max_length=100)
    api_secret = models.CharField(max_length=100)
    access_token = models.CharField(max_length=255, blank=True, null=True)
    is_master = models.BooleanField(default=False)
    trade_capital = models.PositiveIntegerField(default=10000)
    option_lots = models.PositiveIntegerField(default=1)
    option_strike_percentage = models.FloatField(default=4.0)
    subscription_expiry = models.DateTimeField(null=True, blank=True)
    # New fields for user-specific Telegram settings
    telegram_bot_token = models.CharField(max_length=100, blank=True, null=True)
    telegram_chat_id = models.CharField(max_length=100, blank=True, null=True)
    cash_target_percentage = models.FloatField(default=5.0)
    cash_sl_percentage = models.FloatField(default=2.0)
    option_target_percentage = models.FloatField(default=80.0)
    option_sl_percentage = models.FloatField(default=20.0)

    def __str__(self):
        return f"{self.user.username} - {self.account_name}"

    @property
    def is_subscription_active(self):
        if self.subscription_expiry:
            return timezone.now() < self.subscription_expiry
        return False


class LicenseKey(models.Model):
    key = models.CharField(max_length=100, unique=True)
    duration_days = models.PositiveIntegerField()
    is_used = models.BooleanField(default=False)
    used_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.key} ({self.duration_days} days) - Used: {self.is_used}"


class Trade(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    symbol = models.CharField(max_length=100)
    transaction_type = models.CharField(max_length=4)  # BUY/SELL
    trade_type = models.CharField(max_length=10)  # CASH/OPTION
    quantity = models.IntegerField()
    entry_price = models.FloatField(null=True, blank=True)
    entry_order_id = models.CharField(max_length=100)
    exit_price = models.FloatField(null=True, blank=True)
    exit_order_id = models.CharField(max_length=100, null=True, blank=True)
    status = models.CharField(max_length=20)  # PENDING_ENTRY/OPEN/PENDING_EXIT/CLOSED/FAILED
    timestamp = models.DateTimeField(auto_now_add=True)
    # To link copied trades together
    trade_group_id = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return f"{self.account.account_name} - {self.symbol} - {self.status}"


class SimulationTrade(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    symbol = models.CharField(max_length=100)
    option_type = models.CharField(max_length=2)  # CE/PE
    entry_price = models.FloatField()
    exit_price = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=20)  # OPEN/CLOSED
    pnl = models.FloatField(default=0)
    entry_time = models.DateTimeField(auto_now_add=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    exit_reason = models.CharField(max_length=50, null=True, blank=True)

    # Fields for TSL
    high_water_mark = models.FloatField(default=0)

    def __str__(self):
        return f"{self.user.username} - {self.symbol} - {self.status}"