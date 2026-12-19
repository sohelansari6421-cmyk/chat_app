from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.deconstruct import deconstructible


MAX_AVATAR_SIZE = 5 * 1024 * 1024
MAX_STORY_SIZE = 25 * 1024 * 1024
MAX_CHAT_ATTACHMENT_SIZE = 10 * 1024 * 1024


@deconstructible
class PrivateStoryStorage(FileSystemStorage):
    def __init__(self, location=None):
        super().__init__(location=location or settings.PRIVATE_STORY_ROOT)


@deconstructible
class PrivateChatStorage(FileSystemStorage):
    def __init__(self, location=None):
        super().__init__(location=location or settings.PRIVATE_CHAT_ROOT)


def _validate_upload(upload, *, allow_video, max_size):
    if upload.size > max_size:
        raise ValidationError("The uploaded file is too large.")

    extension = Path(upload.name).suffix.lower()
    header = upload.read(16)
    upload.seek(0)

    image_signatures = {
        ".jpg": header.startswith(b"\xff\xd8\xff"),
        ".jpeg": header.startswith(b"\xff\xd8\xff"),
        ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
        ".gif": header.startswith((b"GIF87a", b"GIF89a")),
        ".webp": header[:4] == b"RIFF" and header[8:12] == b"WEBP",
    }
    if image_signatures.get(extension, False):
        return

    video_signatures = {
        ".mp4": header[4:8] == b"ftyp",
        ".mov": header[4:8] == b"ftyp",
        ".webm": header.startswith(b"\x1aE\xdf\xa3"),
    }
    if allow_video and video_signatures.get(extension, False):
        return

    if allow_video:
        raise ValidationError("Upload a supported image or video file.")
    raise ValidationError("Upload a supported image file.")


def validate_avatar_file(upload):
    _validate_upload(upload, allow_video=False, max_size=MAX_AVATAR_SIZE)


def validate_story_file(upload):
    _validate_upload(upload, allow_video=True, max_size=MAX_STORY_SIZE)


def validate_chat_attachment(upload):
    if upload.size > MAX_CHAT_ATTACHMENT_SIZE:
        raise ValidationError("Attachments must be 10 MB or smaller.")

    extension = Path(upload.name).suffix.lower()
    header = upload.read(16)
    upload.seek(0)
    image_signatures = {
        ".jpg": header.startswith(b"\xff\xd8\xff"),
        ".jpeg": header.startswith(b"\xff\xd8\xff"),
        ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
        ".gif": header.startswith((b"GIF87a", b"GIF89a")),
        ".webp": header[:4] == b"RIFF" and header[8:12] == b"WEBP",
    }
    if image_signatures.get(extension, False):
        return
    if extension == ".pdf" and header.startswith(b"%PDF-"):
        return
    if extension in {".docx", ".xlsx", ".pptx"} and header.startswith(b"PK\x03\x04"):
        return
    if extension in {".txt", ".csv", ".md"}:
        try:
            upload.read().decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValidationError("Upload a supported image or document file.") from error
        finally:
            upload.seek(0)
        return
    raise ValidationError("Upload an image or a supported document file.")


def avatar_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return f"avatars/{instance.user_id}/{uuid4().hex}{extension}"


def story_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return f"stories/{instance.author_id}/{uuid4().hex}{extension}"


def chat_attachment_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return f"chat-attachments/{uuid4().hex}{extension}"


def story_expiration():
    return timezone.now() + timedelta(hours=24)


class Message(models.Model):
    CHANNEL_CHOICES = [
        ("general", "General"),
        ("design", "Design"),
        ("random", "Random"),
    ]

    channel = models.CharField(max_length=50, choices=CHANNEL_CHOICES, db_index=True)
    author = models.CharField(max_length=40)
    text = models.CharField(max_length=1000, blank=True)
    attachment = models.FileField(
        upload_to=chat_attachment_upload_path,
        storage=PrivateChatStorage(),
        validators=[validate_chat_attachment],
        blank=True,
    )
    attachment_name = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.author} in #{self.channel}"


class RoomChatPresence(models.Model):
    channel = models.CharField(max_length=50)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="room_chat_presences",
    )
    session_id = models.UUIDField()
    joined_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now, db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("channel", "session_id"),
                name="unique_room_chat_session",
            ),
        ]
        indexes = [
            models.Index(fields=("channel", "last_seen_at")),
        ]


class Room(models.Model):
    TYPE_CHAT = "chat"
    TYPE_VOICE = "voice"
    TYPE_VIDEO = "video"
    TYPE_CHOICES = [
        (TYPE_CHAT, "Chat"),
        (TYPE_VOICE, "Voice"),
        (TYPE_VIDEO, "Video"),
    ]

    name = models.CharField(max_length=50)
    slug = models.SlugField(max_length=50, unique=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="owned_rooms",
        null=True,
        blank=True,
    )
    room_type = models.CharField(
        max_length=8,
        choices=TYPE_CHOICES,
        default=TYPE_CHAT,
    )
    max_members = models.PositiveSmallIntegerField(null=True, blank=True)
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="RoomMembership",
        related_name="joined_rooms",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return self.name


class RoomMembership(models.Model):
    room = models.ForeignKey(
        Room,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="room_memberships",
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("room", "user"), name="unique_room_member"),
        ]


class DirectConversation(models.Model):
    participant_a = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="direct_conversations_as_a",
    )
    participant_b = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="direct_conversations_as_b",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("participant_a", "participant_b"),
                name="unique_direct_conversation",
            ),
            models.CheckConstraint(
                condition=~Q(participant_a=F("participant_b")),
                name="no_self_conversation",
            ),
        ]

    def __str__(self):
        return f"{self.participant_a} and {self.participant_b}"


class DirectMessage(models.Model):
    conversation = models.ForeignKey(
        DirectConversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="direct_messages",
    )
    text = models.CharField(max_length=1000, blank=True)
    attachment = models.FileField(
        upload_to=chat_attachment_upload_path,
        storage=PrivateChatStorage(),
        validators=[validate_chat_attachment],
        blank=True,
    )
    attachment_name = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at", "id"]


class CallSession(models.Model):
    MODE_VOICE = "voice"
    MODE_VIDEO = "video"
    MODE_CHOICES = [
        (MODE_VOICE, "Voice"),
        (MODE_VIDEO, "Video"),
    ]
    STATUS_RINGING = "ringing"
    STATUS_ACCEPTED = "accepted"
    STATUS_DECLINED = "declined"
    STATUS_ENDED = "ended"
    STATUS_CHOICES = [
        (STATUS_RINGING, "Ringing"),
        (STATUS_ACCEPTED, "Accepted"),
        (STATUS_DECLINED, "Declined"),
        (STATUS_ENDED, "Ended"),
    ]

    call_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    caller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="outgoing_calls",
    )
    callee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="incoming_calls",
    )
    mode = models.CharField(max_length=5, choices=MODE_CHOICES)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=STATUS_RINGING,
    )
    caller_ready = models.BooleanField(default=False)
    callee_ready = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.mode} call from {self.caller} to {self.callee}"


class CallSignal(models.Model):
    TYPE_OFFER = "offer"
    TYPE_ANSWER = "answer"
    TYPE_CANDIDATE = "candidate"
    TYPE_CHOICES = [
        (TYPE_OFFER, "Offer"),
        (TYPE_ANSWER, "Answer"),
        (TYPE_CANDIDATE, "Candidate"),
    ]

    call = models.ForeignKey(
        CallSession,
        on_delete=models.CASCADE,
        related_name="signals",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="call_signals",
    )
    signal_type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class RoomCallSession(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_ENDED = "ended"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_ENDED, "Ended"),
    ]

    room = models.ForeignKey(
        Room,
        on_delete=models.CASCADE,
        related_name="call_sessions",
    )
    status = models.CharField(
        max_length=8,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("room",),
                condition=Q(status="active"),
                name="unique_active_room_call",
            ),
        ]


class RoomCallParticipant(models.Model):
    call = models.ForeignKey(
        RoomCallSession,
        on_delete=models.CASCADE,
        related_name="participants",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="room_call_participations",
    )
    joined_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("call", "user"),
                name="unique_room_call_participant",
            ),
        ]


class RoomCallSignal(models.Model):
    TYPE_CHOICES = [
        ("offer", "Offer"),
        ("answer", "Answer"),
        ("candidate", "Candidate"),
    ]

    call = models.ForeignKey(
        RoomCallSession,
        on_delete=models.CASCADE,
        related_name="signals",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sent_room_call_signals",
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_room_call_signals",
    )
    signal_type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class Follow(models.Model):
    follower = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="outgoing_follows",
    )
    followed = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="incoming_follows",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("follower", "followed"),
                name="unique_user_follow",
            ),
            models.CheckConstraint(
                condition=~Q(follower=F("followed")),
                name="no_self_follow",
            ),
        ]

    def __str__(self):
        return f"{self.follower} follows {self.followed}"


class UserReport(models.Model):
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sent_user_reports",
    )
    reported = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_user_reports",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("reporter", "reported"),
                name="unique_user_report",
            ),
            models.CheckConstraint(
                condition=~Q(reporter=F("reported")),
                name="no_self_report",
            ),
        ]

    def __str__(self):
        return f"{self.reporter} reported {self.reported}"


class Profile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    avatar = models.FileField(
        upload_to=avatar_upload_path,
        blank=True,
        validators=[validate_avatar_file],
    )
    pending_email = models.EmailField(blank=True)
    pending_email_otp_hash = models.CharField(max_length=128, blank=True)
    pending_email_otp_expires_at = models.DateTimeField(null=True, blank=True)
    pending_email_verified_at = models.DateTimeField(null=True, blank=True)
    pending_email_activation_at = models.DateTimeField(null=True, blank=True)
    pending_email_attempts = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return f"Profile for {self.user}"


class Story(models.Model):
    AUDIENCE_FOLLOWERS = "followers"
    AUDIENCE_FRIENDS = "friends"
    AUDIENCE_EVERYONE = "everyone"
    AUDIENCE_CHOICES = [
        (AUDIENCE_FOLLOWERS, "Followers"),
        (AUDIENCE_FRIENDS, "Friends"),
        (AUDIENCE_EVERYONE, "Everyone"),
    ]

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="stories",
    )
    media = models.FileField(
        upload_to=story_upload_path,
        storage=PrivateStoryStorage(),
        validators=[validate_story_file],
    )
    audience = models.CharField(
        max_length=12,
        choices=AUDIENCE_CHOICES,
        default=AUDIENCE_FOLLOWERS,
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField(default=story_expiration, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"Story by {self.author}"

    @property
    def is_video(self):
        return Path(self.media.name).suffix.lower() in {".mp4", ".mov", ".webm"}
