from django.core.management.base import BaseCommand

from chat.retention import cleanup_expired_chat_data


class Command(BaseCommand):
    help = "Delete expired private messages, inactive room chat, and old call signals."

    def handle(self, *args, **options):
        private_count, room_count, signal_count = cleanup_expired_chat_data()
        self.stdout.write(
            self.style.SUCCESS(
                "Removed "
                f"{private_count} expired private message(s), "
                f"{room_count} inactive room message(s), and "
                f"{signal_count} expired call signal(s)."
            )
        )
