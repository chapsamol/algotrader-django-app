# trading/apps.py

from django.apps import AppConfig

class TradingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'trading'

    def ready(self):
        # This line imports the signals so they are connected when the app is ready
        import trading.signals