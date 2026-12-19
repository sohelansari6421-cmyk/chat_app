from datetime import timedelta

from django.db import migrations
from django.db.models import Q
from django.utils import timezone


DEMO_MESSAGES = [
    ("general", "Maya Chen", "Good morning, team! Ready for a fresh week?", 120),
    ("general", "Jordan Lee", "Morning! Just shared the project notes. Take a look when you get a chance.", 105),
    ("general", "Sam Rivera", "This is looking great. The new direction feels much clearer.", 90),
    ("general", "Maya Chen", "Agreed! Let's keep the momentum going. What should we tackle first?", 80),
    ("design", "Sam Rivera", "Dropped a few fresh explorations in the design file. Would love your thoughts.", 35),
    ("random", "Jordan Lee", "Important question: is a hot dog a sandwich? Asking for a friend.", 240),
]


def add_demo_messages(apps, schema_editor):
    Message = apps.get_model("chat", "Message")
    database = schema_editor.connection.alias
    now = timezone.now()
    for channel, author, text, minutes_ago in DEMO_MESSAGES:
        message = Message.objects.using(database).create(
            channel=channel,
            author=author,
            text=text,
        )
        Message.objects.using(database).filter(pk=message.pk).update(
            created_at=now - timedelta(minutes=minutes_ago)
        )


def remove_demo_messages(apps, schema_editor):
    Message = apps.get_model("chat", "Message")
    database = schema_editor.connection.alias
    demo_messages = Q(pk__in=[])
    for channel, author, text, _ in DEMO_MESSAGES:
        demo_messages |= Q(channel=channel, author=author, text=text)
    Message.objects.using(database).filter(demo_messages).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(add_demo_messages, remove_demo_messages),
    ]
