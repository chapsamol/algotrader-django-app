from django.core.management.base import BaseCommand
from trading.websockets import compute_and_store_daily_volatilities  # Adjust import path if needed

class Command(BaseCommand):
    help = 'Compute and store daily volatilities for stocks in Redis'

    def handle(self, *args, **options):
        self.stdout.write('Starting volatility computation...')
        compute_and_store_daily_volatilities()
        self.stdout.write(self.style.SUCCESS('Volatility computation complete. Check Redis with HGETALL daily_volatilities'))