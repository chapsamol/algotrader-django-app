import logging
import csv
import requests
import os
from django.core.management.base import BaseCommand
from django.conf import settings

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Fetches the Dhan instrument list and saves it to a CSV file.'

    def handle(self, *args, **options):
        self.stdout.write("Fetching Dhan instrument list...")
        try:
            # This URL provides the full list of all securities from Dhan
            url = "https://images.dhan.co/api-data/api-scrip-master.csv"
            response = requests.get(url)
            response.raise_for_status()
            
            file_path = os.path.join(settings.BASE_DIR, 'dhan_instruments.csv')
            with open(file_path, 'w', newline='') as f:
                f.write(response.text)

            self.stdout.write(self.style.SUCCESS(f"Successfully fetched and saved instruments to {file_path}"))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to fetch Dhan instruments: {e}"))
