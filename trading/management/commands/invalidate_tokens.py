import logging
import pytz
from datetime import datetime, time as dt_time
from django.core.management.base import BaseCommand
from trading.models import Account

# --- Logger Setup ---
logger = logging.getLogger(__name__)
# --- Timezone for all market-related operations ---
IST = pytz.timezone('Asia/Kolkata')

class Command(BaseCommand):
    help = 'Invalidates all Zerodha access tokens in the database to force re-authentication for the new trading day.'

    def handle(self, *args, **options):
        """
        This command is designed to be run by a scheduler every morning (e.g., 8:00 AM IST).
        It safely invalidates tokens only within a specific time window.
        """
        now_ist = datetime.now(IST)
        
        # Define a safe window to run this task (e.g., between 8:00 AM and 9:00 AM IST)
        # This prevents accidental runs outside of the intended pre-market hours.
        invalidation_start_time = dt_time(6, 30)
        invalidation_end_time = dt_time(7, 30)

        # Check if today is a weekday and if we are within the allowed time window
        if now_ist.weekday() < 5 and invalidation_start_time <= now_ist.time() <= invalidation_end_time:
            self.stdout.write(self.style.NOTICE(f"Running token invalidation at {now_ist.strftime('%Y-%m-%d %H:%M:%S %Z')}..."))

            # --- FIX: Removed the unsupported .exclude(access_token='') ---
            # The django-cryptography library does not support lookups on empty strings for EncryptedTextFields.
            # This query correctly finds all accounts where the token is not NULL, which is sufficient.
            accounts_to_invalidate = Account.objects.exclude(access_token__isnull=True)

            if accounts_to_invalidate.exists():
                count = accounts_to_invalidate.count()
                
                # Use .update() for a single, efficient database query
                accounts_to_invalidate.update(access_token=None)
                
                log_message = f"Successfully invalidated (set to NULL) access tokens for {count} account(s)."
                logger.info(log_message)
                self.stdout.write(self.style.SUCCESS(log_message))
            else:
                log_message = "No active access tokens found to invalidate."
                logger.info(log_message)
                self.stdout.write(self.style.WARNING(log_message))
        else:
            log_message = f"Token invalidation skipped. Current IST ({now_ist.strftime('%H:%M:%S')}) is outside the allowed window or it is a weekend."
            logger.info(log_message)
            self.stdout.write(self.style.WARNING(log_message))