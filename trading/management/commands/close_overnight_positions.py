# =============================================================================
# trading/management/commands/close_overnight_positions.py (New File)
# =============================================================================
import logging
from django.core.management.base import BaseCommand
from trading.models import Account, AlgoTrade
from trading.utils import get_kite
from django.utils import timezone

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Closes all open or pending exit intraday algo trades at the end of the day.'

    def handle(self, *args, **options):
        self.stdout.write("Starting End-of-Day position cleanup...")

        # Find all trades that are not yet in a final state (CLOSED or FAILED)
        trades_to_close = AlgoTrade.objects.filter(status__in=['OPEN', 'PENDING_EXIT'])

        if not trades_to_close.exists():
            self.stdout.write(self.style.SUCCESS("No open positions to close."))
            return

        # Group trades by account to use the correct API credentials
        accounts_with_open_trades = Account.objects.filter(algotrades__in=trades_to_close).distinct()

        for account in accounts_with_open_trades:
            self.stdout.write(f"Processing account: {account.user.username}")
            kite = get_kite(account)
            if not kite:
                self.stdout.write(self.style.WARNING(f"Could not get Kite connection for {account.user.username}, skipping."))
                continue

            account_trades = trades_to_close.filter(account=account)
            for trade in account_trades:
                try:
                    self.stdout.write(f"Attempting to close position for {trade.symbol}...")
                    
                    # Place a market order to exit the position
                    exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                    order_id = kite.place_order(
                        variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
                        tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                        quantity=trade.quantity, product=kite.PRODUCT_MIS,
                        order_type=kite.ORDER_TYPE_MARKET
                    )
                    
                    # Update the trade record in the database
                    trade.status = 'CLOSED_EOD' # A special status for EOD closures
                    trade.exit_order_id = order_id
                    trade.exit_time = timezone.now()
                    # We cannot calculate PNL accurately here, so we leave it as is
                    trade.save()
                    
                    self.stdout.write(self.style.SUCCESS(f"Successfully placed EOD exit order for {trade.symbol}."))
                except Exception as e:
                    self.stdout.write(self.style.ERROR(f"Failed to place EOD exit order for {trade.symbol}: {e}"))
                    # Even if the order fails, we mark it as abandoned to prevent issues tomorrow
                    trade.status = 'ABANDONED'
                    trade.save()

        self.stdout.write(self.style.SUCCESS("End-of-Day position cleanup complete."))
