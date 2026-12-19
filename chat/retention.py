from datetime import timedelta

from django.utils import timezone

from .models import (
    CallSignal,
    DirectConversation,
    DirectMessage,
    Message,
    RoomCallParticipant,
    RoomCallSignal,
    RoomCallSession,
    RoomChatPresence,
)

DIRECT_MESSAGE_RETENTION = timedelta(days=1)
ROOM_CHAT_PRESENCE_TIMEOUT = timedelta(seconds=30)
CALL_SIGNAL_RETENTION = timedelta(days=1)
ROOM_CHAT_TOMBSTONE_RETENTION = timedelta(days=1)


def _delete_message_rows(queryset):
    rows = list(queryset)
    for row in rows:
        if row.attachment:
            row.attachment.storage.delete(row.attachment.name)
    if rows:
        queryset.model.objects.filter(pk__in=[row.pk for row in rows]).delete()
    return len(rows)


def purge_expired_direct_messages(now=None):
    cutoff = (now or timezone.now()) - DIRECT_MESSAGE_RETENTION
    count = _delete_message_rows(DirectMessage.objects.filter(created_at__lt=cutoff))
    DirectConversation.objects.filter(messages__isnull=True).delete()
    return count


def prune_room_chat(channel, now=None):
    now = now or timezone.now()
    RoomChatPresence.objects.filter(
        channel=channel,
        ended_at__isnull=True,
        last_seen_at__lt=now - ROOM_CHAT_PRESENCE_TIMEOUT,
    ).update(ended_at=now)
    oldest_active_join = (
        RoomChatPresence.objects.filter(channel=channel, ended_at__isnull=True)
        .order_by("joined_at")
        .values_list("joined_at", flat=True)
        .first()
    )
    messages = Message.objects.filter(channel=channel)
    if oldest_active_join is None:
        return _delete_message_rows(messages)
    return _delete_message_rows(messages.filter(created_at__lt=oldest_active_join))


def purge_expired_call_signals(now=None):
    cutoff = (now or timezone.now()) - CALL_SIGNAL_RETENTION
    direct_count, _ = CallSignal.objects.filter(created_at__lt=cutoff).delete()
    room_count, _ = RoomCallSignal.objects.filter(created_at__lt=cutoff).delete()
    return direct_count + room_count


def finish_inactive_room_calls(now=None):
    now = now or timezone.now()
    RoomCallParticipant.objects.filter(
        call__status=RoomCallSession.STATUS_ACTIVE,
        last_seen_at__lt=now - timedelta(seconds=20),
    ).delete()
    ended_calls = 0
    active_calls = RoomCallSession.objects.filter(
        status=RoomCallSession.STATUS_ACTIVE,
        created_at__lt=now - timedelta(seconds=20),
    )
    for call in active_calls:
        if call.participants.exists():
            continue
        call.status = RoomCallSession.STATUS_ENDED
        call.ended_at = now
        call.save(update_fields=["status", "ended_at"])
        call.signals.all().delete()
        ended_calls += 1
    return ended_calls


def cleanup_expired_chat_data(now=None):
    now = now or timezone.now()
    expired_direct_messages = purge_expired_direct_messages(now)
    RoomChatPresence.objects.filter(
        ended_at__lt=now - ROOM_CHAT_TOMBSTONE_RETENTION
    ).delete()
    channels = set(Message.objects.values_list("channel", flat=True).distinct())
    channels.update(RoomChatPresence.objects.values_list("channel", flat=True).distinct())
    expired_room_messages = sum(prune_room_chat(channel, now) for channel in channels)
    finish_inactive_room_calls(now)
    expired_signals = purge_expired_call_signals(now)
    return expired_direct_messages, expired_room_messages, expired_signals
