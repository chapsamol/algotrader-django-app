# =============================================================================
# trading/management/commands/clear_daily_algotrades.py (New File)
# =============================================================================
import logging
from datetime import date, timedelta
from django.core.management.base import BaseCommand
from trading.models import AlgoTrade

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Deletes all AlgoTrade records from the database except for the current day.'

    def handle(self, *args, **options):
        self.stdout.write("Starting daily cleanup of old AlgoTrade records...")
        
        try:
            # We want to delete all trades that are NOT from today.
            today = date.today()
            trades_to_delete = AlgoTrade.objects.filter(entry_time__date__lt=today)
            
            count, _ = trades_to_delete.delete()
            
            if count > 0:
                self.stdout.write(self.style.SUCCESS(f"Successfully deleted {count} old AlgoTrade records."))
            else:
                self.stdout.write(self.style.SUCCESS("No old AlgoTrade records found to delete."))

        except Exception as e:
            self.stdout.write(self.style.ERROR(f"An error occurred during the cleanup: {e}"))
