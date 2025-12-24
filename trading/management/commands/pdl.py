# trading/management/commands/cache_instruments.py
from django.core.management.base import BaseCommand
from trading.websockets import cache_previous_day_hl
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Fetches and caches previous day high and low for all exchange instruments."

    def handle(self, *args, **options):
        self.stdout.write(
            self.style.SUCCESS("Starting the instrument caching process...")
        )

        try:
            cache_previous_day_hl()
            self.stdout.write(
                self.style.SUCCESS(
                    "Successfully cached previous day high and low of all instruments."
                )
            )
        except Exception as e:
            logger.error("Instrument caching failed: %s", e, exc_info=True)
            self.stdout.write(
                self.style.ERROR(
                    "An error occurred during instrument caching. Check logs for details."
                )
            )