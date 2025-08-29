# trading/management/commands/check_db_connection.py
import os
from django.core.management.base import BaseCommand
from django.db import connection
from django.conf import settings # <-- FIX: Corrected import location for settings
from django.db.utils import OperationalError

class Command(BaseCommand):
    help = 'Checks the status of the database connection from the perspective of the current dyno.'

    def handle(self, *args, **options):
        # Get the current dyno name from Heroku's environment variables
        dyno_name = os.environ.get('DYNO', 'local')
        
        # Get database connection details for more informative logging
        db_settings = settings.DATABASES['default']
        db_host = db_settings.get('HOST', 'unknown_host')
        db_name = db_settings.get('NAME', 'unknown_db')
        db_user = db_settings.get('USER', 'unknown_user')

        self.stdout.write(f"--- Running DB Check from Dyno: {dyno_name} ---")
        self.stdout.write(f"Attempting to connect to database '{db_name}' on host '{db_host}' as user '{db_user}'...")
        
        try:
            # The simplest way to check a connection is to try to use it.
            # .cursor() will establish a connection if one doesn't exist.
            with connection.cursor() as cursor:
                # Run a simple, harmless query to be 100% sure the connection is live.
                cursor.execute("SELECT 1;")
                row = cursor.fetchone()
                if row and row[0] == 1:
                     self.stdout.write(self.style.SUCCESS(f"✅ Database connection successful from {dyno_name}!"))
                else:
                    self.stdout.write(self.style.ERROR(f"❌ Connection from {dyno_name} seems valid, but the test query failed."))

        except OperationalError as e:
            self.stdout.write(self.style.ERROR(f"❌ Database connection failed from {dyno_name}."))
            self.stderr.write(self.style.ERROR(f"Error details: {e}"))