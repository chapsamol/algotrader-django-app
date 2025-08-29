import logging
from django.core.management.base import BaseCommand
from trading.option_trading_engine import cache_nfo_instruments_for_day

# --- Logger Setup ---
logger = logging.getLogger(__name__)

class Command(BaseCommand):
    """
    A Django management command to run the daily NFO instrument caching process.
    This should be scheduled to run once every trading day before the market opens.
    
    Example usage in a scheduler (like Heroku Scheduler):
    `python manage.py cache_nfo_instruments`
    """
    help = 'Fetches and caches all NFO instruments from the broker API into Redis for the current trading day.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS('Starting the daily NFO instrument caching process...'))
        try:
            cache_nfo_instruments_for_day()
            self.stdout.write(self.style.SUCCESS('Successfully fetched and cached all NFO instruments to Redis.'))
        except Exception as e:
            # The caching function itself has detailed logging, but we'll log the failure here too.
            logger.error(f"Management command 'cache_nfo_instruments' failed: {e}", exc_info=True)
            self.stdout.write(self.style.ERROR('An error occurred during the NFO instrument caching process. Please check the logs for details.'))
