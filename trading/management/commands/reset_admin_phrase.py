import getpass
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.models import User
from trading.models import Account

class Command(BaseCommand):
    help = 'Resets the 15-word secret phrase for a superuser account.'

    def handle(self, *args, **options):
        """
        Handles the command execution.
        """
        try:
            # 1. Prompt for the superuser's username
            username = input("Enter the username of the superuser whose phrase you want to reset: ")
            
            # 2. Find the user and verify they are a superuser
            try:
                user = User.objects.get(username=username, is_superuser=True)
            except User.DoesNotExist:
                raise CommandError(f'Error: Superuser with username "{username}" not found.')

            # 3. Find the associated master account
            try:
                account = Account.objects.get(user=user, is_master=True)
            except Account.DoesNotExist:
                raise CommandError(f'Error: No master account found for superuser "{username}".')

            self.stdout.write(self.style.WARNING("You are about to set a new 15-word secret phrase."))
            self.stdout.write("Please enter the new phrase one word at a time.")

            # 4. Securely get the new 15-word phrase from the user
            new_phrase_words = []
            for i in range(1, 16):
                while True:
                    word = getpass.getpass(f"Enter word #{i}: ")
                    if ' ' in word or not word:
                        self.stdout.write(self.style.ERROR("Error: A word cannot be empty or contain spaces. Please try again."))
                    else:
                        new_phrase_words.append(word)
                        break
            
            new_phrase = ' '.join(new_phrase_words)
            
            # 5. Get confirmation
            confirm_phrase = getpass.getpass("Confirm the entire 15-word phrase (separated by spaces): ")

            if new_phrase != confirm_phrase:
                raise CommandError("Error: The phrases do not match. Aborting.")

            # 6. Set and save the new, hashed phrase
            account.set_secret_phrase(new_phrase)
            account.save()

            self.stdout.write(self.style.SUCCESS(
                f"Successfully reset the secret phrase for superuser '{username}'. You can now log in with the new phrase."
            ))

        except KeyboardInterrupt:
            self.stderr.write('\nOperation cancelled by user.')
        except CommandError as e:
            self.stderr.write(str(e))