import json
import logging
import mimetypes
import secrets
import smtplib
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import login
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    EmailChangeRequestForm,
    EmailVerificationForm,
    ProfileUpdateForm,
    RegistrationForm,
    RoomForm,
    StoryForm,
)
from .retention import (
    DIRECT_MESSAGE_RETENTION,
    ROOM_CHAT_PRESENCE_TIMEOUT,
    purge_expired_direct_messages,
    prune_room_chat,
)
from .models import (
    CallSession,
    CallSignal,
    DirectConversation,
    DirectMessage,
    Follow,
    Message,
    Profile,
    Room,
    RoomChatPresence,
    RoomCallParticipant,
    RoomCallSession,
    RoomCallSignal,
    RoomMembership,
    Story,
    UserReport,
    validate_chat_attachment,
)

logger = logging.getLogger(__name__)
CHANNEL_DESCRIPTIONS = {
    "general": "Let's talk about anything",
    "design": "Technology and programming",
    "random": "Games and entertainment",
}
CHANNEL_NAMES = {"general": "General", "design": "Technology", "random": "Gaming"}
FRIENDS_TABS = {"following", "friends", "followers"}
EMAIL_OTP_LIFETIME = timedelta(minutes=10)
EMAIL_CHANGE_DELAY = timedelta(days=3)
MAX_EMAIL_OTP_ATTEMPTS = 5


def _touch_room_chat_presence(channel, user, session_id, now=None):
    now = now or timezone.now()
    RoomChatPresence.objects.filter(
        channel=channel,
        ended_at__isnull=True,
        last_seen_at__lt=now - ROOM_CHAT_PRESENCE_TIMEOUT,
    ).update(ended_at=now)
    presence, _ = RoomChatPresence.objects.get_or_create(
        channel=channel,
        session_id=session_id,
        defaults={"user": user, "last_seen_at": now},
    )
    if presence.user_id != user.pk:
        return None
    if presence.ended_at is not None:
        return presence
    if presence.last_seen_at != now:
        presence.last_seen_at = now
        presence.save(update_fields=["last_seen_at"])
    prune_room_chat(channel, now)
    return presence


def _activate_due_email_change(profile):
    if (
        not profile.pending_email
        or not profile.pending_email_verified_at
        or not profile.pending_email_activation_at
        or profile.pending_email_activation_at > timezone.now()
    ):
        return False

    profile.user.email = profile.pending_email
    profile.user.username = profile.pending_email
    profile.user.save(update_fields=["email", "username"])
    profile.pending_email = ""
    profile.pending_email_otp_hash = ""
    profile.pending_email_otp_expires_at = None
    profile.pending_email_verified_at = None
    profile.pending_email_activation_at = None
    profile.pending_email_attempts = 0
    profile.save(
        update_fields=[
            "pending_email",
            "pending_email_otp_hash",
            "pending_email_otp_expires_at",
            "pending_email_verified_at",
            "pending_email_activation_at",
            "pending_email_attempts",
        ]
    )
    return True


def _profile_counts(user):
    return {
        "friends_count": Follow.objects.filter(
            follower=user,
            followed__outgoing_follows__followed=user,
        ).count(),
        "following_count": Follow.objects.filter(follower=user).count(),
        "followers_count": Follow.objects.filter(followed=user).count(),
    }


def _profile_context(request, profile, profile_form=None):
    user = profile.user
    display_name = user.get_full_name().strip() or user.username
    return {
        **_profile_counts(user),
        "profile": profile,
        "display_name": display_name,
        "profile_form": profile_form
        or ProfileUpdateForm(initial={"display_name": display_name}),
        "email_form": EmailChangeRequestForm(user=user),
        "verification_form": EmailVerificationForm(),
        "profile_url": request.build_absolute_uri(
            reverse("chat:user_profile", args=[user.pk])
        ),
    }


def _visible_stories_for_user(user):
    return (
        Story.objects.filter(expires_at__gt=timezone.now(), author__is_active=True)
        .filter(
            Q(author=user)
            | Q(audience=Story.AUDIENCE_EVERYONE)
            | Q(
                audience=Story.AUDIENCE_FOLLOWERS,
                author__incoming_follows__follower=user,
            )
            | Q(
                audience=Story.AUDIENCE_FRIENDS,
                author__incoming_follows__follower=user,
                author__outgoing_follows__followed=user,
            )
        )
        .select_related("author")
        .distinct()
    )


def _serve_upload(upload):
    content_type = mimetypes.guess_type(upload.name)[0] or "application/octet-stream"
    response = FileResponse(upload.open("rb"), content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    return response


def chat_home(request):
    if not request.user.is_authenticated:
        return redirect("chat:register")

    room_query = request.GET.get("q", "").strip()

    public_rooms = Room.objects.select_related("owner").all().order_by("-id")

    selected_room = request.GET.get("room", "")
    current_room = None
    if selected_room and selected_room not in CHANNEL_DESCRIPTIONS:
        current_room = get_object_or_404(Room, slug=selected_room)
        if not RoomMembership.objects.filter(
            room=current_room,
            user=request.user,
        ).exists():
            current_room = None

    joined_channel = selected_room or "general"
    room_cards = [
        {
            "slug": channel,
            "name": CHANNEL_NAMES[channel],
            "description": description,
            "room_type": Room.TYPE_CHAT,
            "member_count": None,
            "max_members": None,
            "is_joined": True,
        }
        for channel, description in CHANNEL_DESCRIPTIONS.items()
    ]
    room_cards.extend(
        {
            "slug": room.slug,
            "name": room.name,
            "description": (
                f"Hosted by {room.owner.get_full_name() or room.owner.username}"
                if room.owner
                else f"Join the {room.name} room."
            ),
            "room_type": room.room_type,
            "member_count": room.memberships.count(),
            "max_members": room.max_members,
            "is_joined": RoomMembership.objects.filter(
                room=room,
                user=request.user,
            ).exists(),
        }
        for room in public_rooms
    )
    if room_query:
        normalized_query = room_query.casefold()
        room_cards = [
            room
            for room in room_cards
            if normalized_query in room["name"].casefold()
            or normalized_query in room["description"].casefold()
        ]

    return render(
        request,
        "chat/index.html",
        {
            "room_cards": room_cards,
            "room_form": RoomForm(),
            "room_query": room_query,
            "selected_channel": selected_room or "general",
            "current_room": current_room,
            "current_room_type": (
                current_room.room_type if current_room else Room.TYPE_CHAT
            ),
            "current_room_name": (
                current_room.name
                if current_room
                else CHANNEL_NAMES.get(selected_room, CHANNEL_NAMES["general"])
            ),
            "has_current_room": (
                not selected_room
                or selected_room in CHANNEL_DESCRIPTIONS
                or current_room is not None
            ),
        },
    )


@login_required
def room_chat(request, slug):
    if slug in CHANNEL_DESCRIPTIONS:
        room_name = CHANNEL_NAMES[slug]
        room_type = Room.TYPE_CHAT
        member_count = None
    else:
        room = get_object_or_404(Room, slug=slug)
        if not RoomMembership.objects.filter(room=room, user=request.user).exists():
            raise Http404
        room_name = room.name
        room_type = room.room_type
        member_count = room.memberships.count()

    return render(
        request,
        "chat/room_chat.html",
        {
            "room_name": room_name,
            "room_slug": slug,
            "room_type": room_type,
            "member_count": member_count,
            "user_id": request.user.pk,
            "ice_servers": settings.WEBRTC_ICE_SERVERS,
            "room_messages": [],
        },
    )


@login_required
def friends_page(request):
    User = get_user_model()
    tab = request.GET.get("tab", "friends")
    if tab not in FRIENDS_TABS:
        tab = "friends"

    users = (
        User.objects.filter(is_active=True)
        .exclude(pk=request.user.pk)
        .annotate(
            is_following=Exists(
                Follow.objects.filter(
                    follower=request.user,
                    followed=OuterRef("pk"),
                )
            ),
            follows_you=Exists(
                Follow.objects.filter(
                    follower=OuterRef("pk"),
                    followed=request.user,
                )
            ),
        )
        .order_by("first_name", "username")
    )
    following_count = Follow.objects.filter(follower=request.user).count()
    followers_count = Follow.objects.filter(followed=request.user).count()
    mutual_friends = users.filter(is_following=True, follows_you=True)
    if tab == "following":
        visible_users = users.filter(is_following=True)
    elif tab == "followers":
        visible_users = users.filter(follows_you=True)
    else:
        visible_users = mutual_friends

    people = []
    for person in visible_users:
        name = person.get_full_name().strip() or person.username
        initials = "".join(part[0] for part in name.split()[:2]).upper()
        if tab == "friends":
            subtitle = "You follow each other"
        elif person.is_following and person.follows_you:
            subtitle = "You follow each other"
        elif person.follows_you:
            subtitle = "Follows you"
        else:
            subtitle = "You follow this person"
        people.append(
            {
                "id": person.pk,
                "name": name,
                "initials": initials,
                "subtitle": subtitle,
                "is_following": person.is_following,
                "can_message": (
                    tab == "friends"
                    and person.is_following
                    and person.follows_you
                ),
            }
        )

    return render(
        request,
        "chat/friends.html",
        {
            "active_tab": tab,
            "following_count": following_count,
            "friends_count": mutual_friends.count(),
            "followers_count": followers_count,
            "people": people,
        },
    )


def _mutual_friends(user, other):
    return (
        user.pk != other.pk
        and Follow.objects.filter(follower=user, followed=other).exists()
        and Follow.objects.filter(follower=other, followed=user).exists()
    )


@login_required
def direct_message_page(request, user_id):
    purge_expired_direct_messages()
    User = get_user_model()
    person = get_object_or_404(User, pk=user_id, is_active=True)
    if not _mutual_friends(request.user, person):
        raise Http404

    participant_a, participant_b = sorted(
        (request.user, person),
        key=lambda participant: participant.pk,
    )
    conversation = DirectConversation.objects.filter(
        participant_a=participant_a,
        participant_b=participant_b,
    ).first()
    return render(
        request,
        "chat/direct_message.html",
        {
            "person": person,
            "direct_messages": (
                conversation.messages.filter(
                    created_at__gte=timezone.now() - DIRECT_MESSAGE_RETENTION
                ).select_related("sender")[:100]
                if conversation
                else []
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def direct_messages_api(request, user_id):
    purge_expired_direct_messages()
    User = get_user_model()
    person = get_object_or_404(User, pk=user_id, is_active=True)
    if not _mutual_friends(request.user, person):
        return JsonResponse({"error": "Messaging is available to mutual friends only."}, status=403)

    participant_a, participant_b = sorted(
        (request.user, person),
        key=lambda participant: participant.pk,
    )
    conversation = DirectConversation.objects.filter(
        participant_a=participant_a,
        participant_b=participant_b,
    ).first()

    if request.method == "GET":
        messages = (
            conversation.messages.select_related("sender")[:100]
            if conversation
            else []
        )
        return JsonResponse(
            [
                {
                    "id": message.pk,
                    "sender": message.sender.get_full_name() or message.sender.username,
                    "text": message.text,
                    "created_at": message.created_at.isoformat(),
                    "is_mine": message.sender_id == request.user.pk,
                    "attachment_url": (
                        reverse("chat:direct_message_attachment", args=[message.pk])
                        if message.attachment
                        else ""
                    ),
                    "attachment_name": message.attachment_name,
                }
                for message in messages
            ],
            safe=False,
        )

    if request.content_type.startswith("multipart/form-data"):
        text = request.POST.get("text", "")
        attachment = request.FILES.get("attachment")
    else:
        try:
            payload = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Request body must be valid JSON."}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({"error": "Request body must be a JSON object."}, status=400)
        text = payload.get("text", "")
        attachment = None

    if not isinstance(text, str) or len(text.strip()) > 1000:
        return JsonResponse(
            {"error": "Message text must be 1000 characters or fewer."},
            status=400,
        )
    text = text.strip()
    if attachment:
        try:
            validate_chat_attachment(attachment)
        except ValidationError as error:
            return JsonResponse({"error": error.messages[0]}, status=400)
    if not text and not attachment:
        return JsonResponse(
            {"error": "Add a message or attach a file."},
            status=400,
        )

    if conversation is None:
        conversation, _ = DirectConversation.objects.get_or_create(
            participant_a=participant_a,
            participant_b=participant_b,
        )
    message_data = {
        "conversation": conversation,
        "sender": request.user,
        "text": text,
    }
    if attachment:
        message_data["attachment"] = attachment
        message_data["attachment_name"] = (
            attachment.name.replace("\\", "/").rsplit("/", 1)[-1][:255]
        )
    message = DirectMessage.objects.create(**message_data)
    return JsonResponse(
        {
            "id": message.pk,
            "sender": request.user.get_full_name() or request.user.username,
            "text": message.text,
            "created_at": message.created_at.isoformat(),
            "is_mine": True,
            "attachment_url": (
                reverse("chat:direct_message_attachment", args=[message.pk])
                if message.attachment
                else ""
            ),
            "attachment_name": message.attachment_name,
        },
        status=201,
    )


@login_required
@require_http_methods(["GET"])
def direct_message_attachment(request, message_id):
    purge_expired_direct_messages()
    message = get_object_or_404(
        DirectMessage.objects.select_related(
            "conversation__participant_a",
            "conversation__participant_b",
        ),
        pk=message_id,
        created_at__gte=timezone.now() - DIRECT_MESSAGE_RETENTION,
    )
    conversation = message.conversation
    if request.user.pk not in {
        conversation.participant_a_id,
        conversation.participant_b_id,
    } or not _mutual_friends(conversation.participant_a, conversation.participant_b):
        raise Http404
    if not message.attachment:
        raise Http404
    return _serve_chat_attachment(message.attachment, message.attachment_name)


@login_required
@require_http_methods(["GET"])
def room_message_attachment(request, message_id):
    message = get_object_or_404(Message, pk=message_id)
    if not message.attachment:
        raise Http404
    active_presence = RoomChatPresence.objects.filter(
        channel=message.channel,
        user=request.user,
        ended_at__isnull=True,
        joined_at__lte=message.created_at,
        last_seen_at__gte=timezone.now() - ROOM_CHAT_PRESENCE_TIMEOUT,
    ).exists()
    if not active_presence:
        raise Http404
    room = Room.objects.filter(slug=message.channel).first()
    if room and not RoomMembership.objects.filter(room=room, user=request.user).exists():
        raise Http404
    return _serve_chat_attachment(message.attachment, message.attachment_name)


def _serve_chat_attachment(upload, filename):
    response = FileResponse(
        upload.open("rb"),
        as_attachment=True,
        filename=filename or "chat-attachment",
        content_type="application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def room_call_api(request, slug):
    room = get_object_or_404(Room, slug=slug)
    if not RoomMembership.objects.filter(room=room, user=request.user).exists():
        return JsonResponse({"error": "Join this room before joining its call."}, status=403)
    if room.room_type not in {Room.TYPE_VOICE, Room.TYPE_VIDEO}:
        return JsonResponse({"error": "This room does not support calls."}, status=400)

    now = timezone.now()
    stale_before = now - timedelta(seconds=20)
    active_call = RoomCallSession.objects.filter(
        room=room,
        status=RoomCallSession.STATUS_ACTIVE,
    ).first()

    if request.method == "GET":
        try:
            after_id = max(0, int(request.GET.get("after", "0")))
        except ValueError:
            return JsonResponse({"error": "Invalid signal cursor."}, status=400)
        if active_call:
            RoomCallParticipant.objects.filter(
                call=active_call,
                last_seen_at__lt=stale_before,
            ).delete()
            own_participation = RoomCallParticipant.objects.filter(
                call=active_call,
                user=request.user,
            ).first()
            if own_participation:
                own_participation.last_seen_at = now
                own_participation.save(update_fields=["last_seen_at"])
            participants = list(
                active_call.participants.select_related("user").order_by("user_id")
            )
            if not participants:
                active_call.status = RoomCallSession.STATUS_ENDED
                active_call.ended_at = now
                active_call.save(update_fields=["status", "ended_at"])
                active_call.signals.all().delete()
                active_call = None
        else:
            participants = []
        signals = (
            active_call.signals.filter(
                id__gt=after_id,
                recipient=request.user,
            ).select_related("sender")
            if active_call
            else []
        )
        return JsonResponse(
            {
                "call_id": active_call.pk if active_call else None,
                "mode": room.room_type,
                "participants": [
                    {
                        "id": participant.user_id,
                        "name": participant.user.get_full_name()
                        or participant.user.username,
                    }
                    for participant in participants
                ],
                "signals": [
                    {
                        "id": signal.pk,
                        "sender_id": signal.sender_id,
                        "type": signal.signal_type,
                        "payload": signal.payload,
                    }
                    for signal in signals
                ],
            }
        )

    if request.content_type != "application/json":
        return JsonResponse({"error": "Request body must be valid JSON."}, status=400)
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "Request body must be valid JSON."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "Request body must be a JSON object."}, status=400)

    action = payload.get("action")
    if action == "join":
        RoomCallParticipant.objects.filter(
            call__room=room,
            call__status=RoomCallSession.STATUS_ACTIVE,
            last_seen_at__lt=stale_before,
        ).delete()
        stale_call = RoomCallSession.objects.filter(
            room=room,
            status=RoomCallSession.STATUS_ACTIVE,
        ).first()
        if stale_call and not stale_call.participants.exists():
            stale_call.status = RoomCallSession.STATUS_ENDED
            stale_call.ended_at = now
            stale_call.save(update_fields=["status", "ended_at"])
            stale_call.signals.all().delete()
        active_call = RoomCallSession.objects.filter(
            room=room,
            status=RoomCallSession.STATUS_ACTIVE,
        ).first()
        if active_call is None:
            try:
                with transaction.atomic():
                    active_call = RoomCallSession.objects.create(room=room)
            except IntegrityError:
                active_call = RoomCallSession.objects.get(
                    room=room,
                    status=RoomCallSession.STATUS_ACTIVE,
                )
        RoomCallParticipant.objects.update_or_create(
            call=active_call,
            user=request.user,
            defaults={"last_seen_at": now},
        )
        return JsonResponse({"call_id": active_call.pk})

    if not active_call:
        return JsonResponse({"error": "There is no active call in this room."}, status=409)

    participation = RoomCallParticipant.objects.filter(
        call=active_call,
        user=request.user,
    ).first()
    if not participation:
        return JsonResponse({"error": "Join the room call first."}, status=403)
    participation.last_seen_at = now
    participation.save(update_fields=["last_seen_at"])

    if action == "leave":
        participation.delete()
        if not active_call.participants.exists():
            active_call.status = RoomCallSession.STATUS_ENDED
            active_call.ended_at = now
            active_call.save(update_fields=["status", "ended_at"])
            active_call.signals.all().delete()
        return JsonResponse({"left": True})

    if action != "signal":
        return JsonResponse({"error": "Unsupported room-call action."}, status=400)

    if payload.get("call_id") != active_call.pk:
        return JsonResponse({"error": "This signal belongs to a different room call."}, status=409)
    recipient_id = payload.get("recipient_id")
    signal_type = payload.get("type")
    signal_data = payload.get("payload")
    if type(recipient_id) is not int or recipient_id == request.user.pk:
        return JsonResponse({"error": "Choose another call participant."}, status=400)
    if signal_type not in {"offer", "answer", "candidate"} or not isinstance(
        signal_data, dict
    ):
        return JsonResponse({"error": "Invalid call signal."}, status=400)
    if len(json.dumps(signal_data)) > 65536:
        return JsonResponse({"error": "Call signal is too large."}, status=400)
    recipient_active = RoomCallParticipant.objects.filter(
        call=active_call,
        user_id=recipient_id,
    ).exists()
    if not recipient_active:
        return JsonResponse({"error": "That person is no longer in the call."}, status=409)
    RoomCallSignal.objects.create(
        call=active_call,
        sender=request.user,
        recipient_id=recipient_id,
        signal_type=signal_type,
        payload=signal_data,
    )
    return JsonResponse({"sent": True}, status=201)


@login_required
@require_POST
def start_friend_call(request, user_id, mode):
    User = get_user_model()
    person = get_object_or_404(User, pk=user_id, is_active=True)
    if not _mutual_friends(request.user, person):
        raise Http404
    if mode not in {CallSession.MODE_VOICE, CallSession.MODE_VIDEO}:
        raise Http404

    call = CallSession.objects.create(
        caller=request.user,
        callee=person,
        mode=mode,
    )
    return redirect("chat:call", call_id=call.call_id)


@login_required
def call_page(request, call_id):
    call = get_object_or_404(
        CallSession.objects.select_related("caller", "callee"),
        call_id=call_id,
    )
    if request.user.pk not in {call.caller_id, call.callee_id}:
        raise Http404
    if not _mutual_friends(call.caller, call.callee):
        raise Http404
    if (
        call.status == CallSession.STATUS_RINGING
        and call.created_at <= timezone.now() - timedelta(minutes=1)
    ):
        call.status = CallSession.STATUS_ENDED
        call.save(update_fields=["status", "updated_at"])
        call.signals.all().delete()
    elif call.status in {CallSession.STATUS_DECLINED, CallSession.STATUS_ENDED}:
        call.signals.all().delete()
    person = call.callee if request.user.pk == call.caller_id else call.caller
    return render(
        request,
        "chat/call.html",
        {
            "call": call,
            "person": person,
            "is_caller": request.user.pk == call.caller_id,
            "is_incoming": (
                request.user.pk == call.callee_id
                and call.status == CallSession.STATUS_RINGING
            ),
            "ice_servers": settings.WEBRTC_ICE_SERVERS,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def call_signal_api(request, call_id):
    call = get_object_or_404(
        CallSession.objects.select_related("caller", "callee"),
        call_id=call_id,
    )
    if request.user.pk not in {call.caller_id, call.callee_id}:
        raise Http404
    if not _mutual_friends(call.caller, call.callee):
        return JsonResponse({"error": "Calls require mutual friendship."}, status=403)

    if (
        call.status == CallSession.STATUS_RINGING
        and call.created_at <= timezone.now() - timedelta(minutes=1)
    ):
        call.status = CallSession.STATUS_ENDED
        call.save(update_fields=["status", "updated_at"])
        call.signals.all().delete()
    elif call.status in {CallSession.STATUS_DECLINED, CallSession.STATUS_ENDED}:
        call.signals.all().delete()

    if request.method == "GET":
        try:
            after_id = max(0, int(request.GET.get("after", "0")))
        except ValueError:
            return JsonResponse({"error": "Invalid signal cursor."}, status=400)
        signals = call.signals.filter(id__gt=after_id).exclude(sender=request.user)
        return JsonResponse(
            {
                "status": call.status,
                "caller_ready": call.caller_ready,
                "callee_ready": call.callee_ready,
                "signals": [
                    {
                        "id": signal.pk,
                        "type": signal.signal_type,
                        "payload": signal.payload,
                    }
                    for signal in signals
                ],
            }
        )

    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "Request body must be valid JSON."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "Request body must be a JSON object."}, status=400)

    action = payload.get("action")
    if action == "accept":
        if request.user.pk != call.callee_id or call.status != CallSession.STATUS_RINGING:
            return JsonResponse({"error": "This call cannot be accepted."}, status=409)
        call.status = CallSession.STATUS_ACCEPTED
        call.save(update_fields=["status", "updated_at"])
    elif action == "decline":
        if request.user.pk != call.callee_id or call.status != CallSession.STATUS_RINGING:
            return JsonResponse({"error": "This call cannot be declined."}, status=409)
        call.status = CallSession.STATUS_DECLINED
        call.save(update_fields=["status", "updated_at"])
    elif action == "end":
        if call.status in {CallSession.STATUS_DECLINED, CallSession.STATUS_ENDED}:
            return JsonResponse({"error": "This call has already ended."}, status=409)
        call.status = CallSession.STATUS_ENDED
        call.save(update_fields=["status", "updated_at"])
    elif action == "ready":
        if call.status != CallSession.STATUS_ACCEPTED:
            return JsonResponse({"error": "Accept the call before enabling devices."}, status=409)
        ready_field = "caller_ready" if request.user.pk == call.caller_id else "callee_ready"
        setattr(call, ready_field, True)
        call.save(update_fields=[ready_field, "updated_at"])
    elif action == "signal":
        if call.status != CallSession.STATUS_ACCEPTED or not (
            call.caller_ready and call.callee_ready
        ):
            return JsonResponse({"error": "Both people must accept and enable their devices first."}, status=409)
        signal_type = payload.get("type")
        signal_data = payload.get("payload")
        allowed_types = {
            CallSignal.TYPE_OFFER,
            CallSignal.TYPE_ANSWER,
            CallSignal.TYPE_CANDIDATE,
        }
        if (
            not isinstance(signal_type, str)
            or signal_type not in allowed_types
            or not isinstance(signal_data, dict)
            or len(json.dumps(signal_data)) > 50000
        ):
            return JsonResponse({"error": "Invalid call signal."}, status=400)
        if signal_type == CallSignal.TYPE_OFFER and request.user.pk != call.caller_id:
            return JsonResponse({"error": "Only the caller can send the offer."}, status=403)
        if signal_type == CallSignal.TYPE_ANSWER and request.user.pk != call.callee_id:
            return JsonResponse({"error": "Only the recipient can answer the offer."}, status=403)
        CallSignal.objects.create(
            call=call,
            sender=request.user,
            signal_type=signal_type,
            payload=signal_data,
        )
    else:
        return JsonResponse({"error": "Unknown call action."}, status=400)
    if action in {"decline", "end"}:
        call.signals.all().delete()
    return JsonResponse({"status": call.status})


@login_required
def incoming_calls_api(request):
    calls = CallSession.objects.filter(
        callee=request.user,
        status=CallSession.STATUS_RINGING,
        created_at__gt=timezone.now() - timedelta(minutes=1),
    ).select_related("caller")
    return JsonResponse(
        [
            {
                "call_id": str(call.call_id),
                "mode": call.mode,
                "caller": call.caller.get_full_name() or call.caller.username,
                "url": reverse("chat:call", args=[call.call_id]),
                "api_url": reverse("chat:call_signal", args=[call.call_id]),
            }
            for call in calls
            if _mutual_friends(call.caller, request.user)
        ],
        safe=False,
    )


@login_required
def status_page(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if request.method == "POST":
        form = StoryForm(request.POST, request.FILES)
        if form.is_valid():
            story = form.save(commit=False)
            story.author = request.user
            story.save()
            messages.success(request, "Your story has been shared.")
            return redirect("chat:status")
    else:
        form = StoryForm()

    stories = _visible_stories_for_user(request.user)
    return render(
        request,
        "chat/status.html",
        {
            "form": form,
            "stories": stories,
            "profile": profile,
        },
    )


@login_required
def profile_page(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    _activate_due_email_change(profile)
    return render(request, "chat/profile.html", _profile_context(request, profile))


def public_profile(request, user_id):
    User = get_user_model()
    user = get_object_or_404(User, pk=user_id, is_active=True)
    if user.pk == request.user.pk:
        return redirect("chat:profile")
    profile, _ = Profile.objects.get_or_create(user=user)
    context = {
        **_profile_counts(user),
        "profile": profile,
        "display_name": user.get_full_name().strip() or user.username,
    }
    return render(request, "chat/public_profile.html", context)


@require_http_methods(["GET"])
def avatar_media(request, user_id):
    profile = get_object_or_404(
        Profile.objects.select_related("user"),
        user_id=user_id,
        user__is_active=True,
    )
    if not profile.avatar:
        raise Http404
    return _serve_upload(profile.avatar)


@login_required
@require_http_methods(["GET"])
def story_media(request, story_id):
    story = get_object_or_404(_visible_stories_for_user(request.user), pk=story_id)
    return _serve_upload(story.media)


@login_required
@require_POST
def update_profile(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    _activate_due_email_change(profile)
    form = ProfileUpdateForm(
        request.POST,
        request.FILES,
        initial={"display_name": request.user.get_full_name().strip()},
    )
    if form.is_valid():
        form.save(request.user, profile)
        messages.success(request, "Your profile has been updated.")
        return redirect("chat:profile")
    return render(
        request,
        "chat/profile.html",
        _profile_context(request, profile, profile_form=form),
    )


@login_required
@require_POST
def request_email_change(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    _activate_due_email_change(profile)
    form = EmailChangeRequestForm(request.POST, user=request.user)
    if not form.is_valid():
        for error in form.errors.get("email", []):
            messages.error(request, error)
        return redirect("chat:profile")

    email = form.cleaned_data["email"]
    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        sent = send_mail(
            "Chat app email verification",
            f"Your email change verification code is {code}. It expires in 10 minutes.",
            settings.DEFAULT_FROM_EMAIL,
            [email],
            fail_silently=False,
        )
    except (OSError, smtplib.SMTPException):
        logger.exception("Could not send an email-change verification code.")
        messages.error(request, "We could not send the verification code. Please try again.")
        return redirect("chat:profile")

    if sent != 1:
        messages.error(request, "We could not send the verification code. Please try again.")
        return redirect("chat:profile")

    profile.pending_email = email
    profile.pending_email_otp_hash = make_password(code)
    profile.pending_email_otp_expires_at = timezone.now() + EMAIL_OTP_LIFETIME
    profile.pending_email_verified_at = None
    profile.pending_email_activation_at = None
    profile.pending_email_attempts = 0
    profile.save(
        update_fields=[
            "pending_email",
            "pending_email_otp_hash",
            "pending_email_otp_expires_at",
            "pending_email_verified_at",
            "pending_email_activation_at",
            "pending_email_attempts",
        ]
    )
    messages.success(request, f"We sent a verification code to {email}.")
    return redirect("chat:profile")


@login_required
@require_POST
def verify_email_change(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if not profile.pending_email or profile.pending_email_verified_at:
        messages.error(request, "There is no email change waiting for verification.")
        return redirect("chat:profile")

    if (
        not profile.pending_email_otp_expires_at
        or profile.pending_email_otp_expires_at <= timezone.now()
    ):
        profile.pending_email_otp_hash = ""
        profile.pending_email_otp_expires_at = None
        profile.save(
            update_fields=["pending_email_otp_hash", "pending_email_otp_expires_at"]
        )
        messages.error(request, "That code has expired. Request a new verification code.")
        return redirect("chat:profile")

    form = EmailVerificationForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter the 6-digit verification code.")
        return redirect("chat:profile")

    profile.pending_email_attempts += 1
    if check_password(form.cleaned_data["code"], profile.pending_email_otp_hash):
        verified_at = timezone.now()
        profile.pending_email_verified_at = verified_at
        profile.pending_email_activation_at = verified_at + EMAIL_CHANGE_DELAY
        profile.pending_email_otp_hash = ""
        profile.pending_email_otp_expires_at = None
        profile.pending_email_attempts = 0
        profile.save(
            update_fields=[
                "pending_email_verified_at",
                "pending_email_activation_at",
                "pending_email_otp_hash",
                "pending_email_otp_expires_at",
                "pending_email_attempts",
            ]
        )
        messages.success(
            request,
            "Email verified. Your current email stays active for login for 3 days.",
        )
    else:
        if profile.pending_email_attempts >= MAX_EMAIL_OTP_ATTEMPTS:
            profile.pending_email_otp_hash = ""
            profile.pending_email_otp_expires_at = None
            profile.save(
                update_fields=[
                    "pending_email_attempts",
                    "pending_email_otp_hash",
                    "pending_email_otp_expires_at",
                ]
            )
            messages.error(
                request,
                "Too many incorrect codes. Request a new verification code.",
            )
        else:
            profile.save(update_fields=["pending_email_attempts"])
            messages.error(request, "That verification code is incorrect.")
    return redirect("chat:profile")


@login_required
@require_POST
def toggle_follow(request, user_id):
    User = get_user_model()
    person = get_object_or_404(User, pk=user_id, is_active=True)
    if person.pk == request.user.pk:
        messages.error(request, "You cannot follow yourself.")
    elif request.POST.get("action", "follow") == "follow":
        _, created = Follow.objects.get_or_create(
            follower=request.user,
            followed=person,
        )
        if created:
            display_name = person.get_full_name() or person.username
            messages.success(request, f"You are now following {display_name}.")
        else:
            messages.info(request, "You are already following this user.")
    elif request.POST.get("action") == "unfollow":
        deleted, _ = Follow.objects.filter(
            follower=request.user,
            followed=person,
        ).delete()
        if deleted:
            display_name = person.get_full_name() or person.username
            messages.success(request, f"You unfollowed {display_name}.")
        else:
            messages.info(request, "You are not following this user.")
    else:
        messages.error(request, "Invalid follow action.")

    tab = request.POST.get("tab", "friends")
    if tab not in FRIENDS_TABS:
        tab = "friends"
    return redirect(f"{reverse('chat:friends')}?tab={tab}")


@login_required
@require_POST
def report_user(request, user_id):
    User = get_user_model()
    person = get_object_or_404(User, pk=user_id, is_active=True)
    if person.pk == request.user.pk:
        messages.error(request, "You cannot report your own account.")
    else:
        _, created = UserReport.objects.get_or_create(
            reporter=request.user,
            reported=person,
        )
        if created:
            messages.success(request, f"Report received for {person.get_full_name() or person.username}.")
        else:
            messages.info(request, "You have already reported this user.")
    tab = request.POST.get("tab", "friends")
    if tab not in FRIENDS_TABS:
        tab = "friends"
    return redirect(f"{reverse('chat:friends')}?tab={tab}")


@require_POST
def create_room(request):
    if not request.user.is_authenticated:
        return redirect("chat:login")

    form = RoomForm(request.POST)
    if not form.is_valid():
        for field_errors in form.errors.values():
            for error in field_errors:
                messages.error(request, error)
        return redirect("chat:home")

    with transaction.atomic():
        room = form.save(commit=False)
        room.owner = request.user
        room.save()
        RoomMembership.objects.create(room=room, user=request.user)
    messages.success(request, f'Room "{room.name}" is ready to use.')
    return redirect("chat:room_chat", slug=room.slug)


@login_required
@require_POST
def join_room(request, slug):
    with transaction.atomic():
        room = get_object_or_404(Room.objects.select_for_update(), slug=slug)
        already_joined = RoomMembership.objects.filter(
            room=room,
            user=request.user,
        ).exists()
        if not already_joined:
            member_count = room.memberships.count()
            if room.max_members is not None and member_count >= room.max_members:
                messages.error(request, "This room is full.")
                return redirect("chat:home")
            RoomMembership.objects.create(room=room, user=request.user)
    return redirect("chat:room_chat", slug=room.slug)


def about(request):
    return render(request, "chat/about.html")


def privacy_policy(request):
    return render(request, "chat/privacy.html")


def register(request):
    if request.user.is_authenticated:
        return redirect("chat:home")

    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, "Your account has been created.")
        return redirect("chat:home")

    return render(request, "chat/register.html", {"form": form})


def sign_in(request):
    if request.user.is_authenticated:
        return redirect("chat:home")

    if request.method == "POST":
        requested_email = request.POST.get("username", "").strip()
        profile = (
            Profile.objects.select_related("user")
            .filter(
                pending_email_verified_at__isnull=False,
                pending_email_activation_at__lte=timezone.now(),
            )
            .filter(
                Q(pending_email__iexact=requested_email)
                | Q(user__email__iexact=requested_email)
                | Q(user__username__iexact=requested_email)
            )
            .first()
        )
        if profile:
            _activate_due_email_change(profile)

    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        next_url = request.POST.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("chat:home")

    return render(
        request,
        "chat/login.html",
        {
            "form": form,
            "google_oauth_enabled": bool(
                settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET
            ),
            "next": request.GET.get("next", ""),
        },
    )


def sign_out(request):
    if request.method != "POST":
        return redirect("chat:home")
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect("chat:login")


@require_http_methods(["GET", "POST"])
def messages_api(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)

    if request.method == "GET":
        channel = request.GET.get("channel", "general")
        room = None
        if channel not in CHANNEL_DESCRIPTIONS:
            room = Room.objects.filter(slug=channel).first()
        if channel not in CHANNEL_DESCRIPTIONS and room is None:
            return JsonResponse({"error": "Unknown channel."}, status=400)
        if room and not RoomMembership.objects.filter(
            room=room,
            user=request.user,
        ).exists():
            return JsonResponse({"error": "Join this room before reading messages."}, status=403)

        try:
            session_id = UUID(request.GET.get("session_id", ""))
        except (ValueError, TypeError, AttributeError):
            return JsonResponse({"error": "A valid chat session is required."}, status=400)
        presence = _touch_room_chat_presence(channel, request.user, session_id)
        if presence is None:
            return JsonResponse({"error": "Invalid chat session."}, status=403)
        if presence.ended_at is not None:
            return JsonResponse({"error": "Chat session expired."}, status=409)
        messages = Message.objects.filter(
            channel=channel,
            created_at__gte=presence.joined_at,
        )
        return JsonResponse(
            [
                {
                    "id": message.id,
                    "channel": message.channel,
                    "author": message.author,
                    "text": message.text,
                    "created_at": message.created_at.isoformat(),
                    "attachment_url": (
                        reverse("chat:room_message_attachment", args=[message.pk])
                        if message.attachment
                        else ""
                    ),
                    "attachment_name": message.attachment_name,
                }
                for message in messages
            ],
            safe=False,
        )

    if request.content_type.startswith("multipart/form-data"):
        channel = request.POST.get("channel")
        text = request.POST.get("text", "")
        attachment = request.FILES.get("attachment")
        raw_session_id = request.POST.get("session_id", "")
    else:
        try:
            payload = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Request body must be valid JSON."}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse(
                {"error": "Request body must be a JSON object."}, status=400
            )
        channel = payload.get("channel")
        text = payload.get("text", "")
        attachment = None
        raw_session_id = payload.get("session_id", "")

    if not isinstance(channel, str):
        return JsonResponse({"error": "Unknown channel."}, status=400)
    room = None
    if channel not in CHANNEL_DESCRIPTIONS:
        room = Room.objects.filter(slug=channel).first()
    if channel not in CHANNEL_DESCRIPTIONS and room is None:
        return JsonResponse({"error": "Unknown channel."}, status=400)
    if room and not RoomMembership.objects.filter(
        room=room,
        user=request.user,
    ).exists():
        return JsonResponse({"error": "Join this room before sending messages."}, status=403)
    try:
        session_id = UUID(raw_session_id)
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({"error": "A valid chat session is required."}, status=400)
    presence = _touch_room_chat_presence(channel, request.user, session_id)
    if presence is None:
        return JsonResponse({"error": "Invalid chat session."}, status=403)
    if presence.ended_at is not None:
        return JsonResponse({"error": "Chat session expired."}, status=409)
    if request.content_type == "application/json" and payload.get("action") == "leave":
        presence.ended_at = timezone.now()
        presence.save(update_fields=["ended_at"])
        prune_room_chat(channel)
        return JsonResponse({"left": True})
    if not isinstance(text, str) or len(text.strip()) > 1000:
        return JsonResponse(
            {"error": "Message text must be 1000 characters or fewer."},
            status=400,
        )
    text = text.strip()
    if attachment:
        try:
            validate_chat_attachment(attachment)
        except ValidationError as error:
            return JsonResponse({"error": error.messages[0]}, status=400)
    if not text and not attachment:
        return JsonResponse(
            {"error": "Add a message or attach a file."},
            status=400,
        )

    message_data = {
        "channel": channel,
        "author": (request.user.get_full_name() or request.user.username)[:40],
        "text": text,
    }
    if attachment:
        message_data["attachment"] = attachment
        message_data["attachment_name"] = (
            attachment.name.replace("\\", "/").rsplit("/", 1)[-1][:255]
        )
    message = Message.objects.create(**message_data)
    return JsonResponse(
        {
            "id": message.id,
            "channel": message.channel,
            "author": message.author,
            "text": message.text,
            "created_at": message.created_at.isoformat(),
            "attachment_url": (
                reverse("chat:room_message_attachment", args=[message.pk])
                if message.attachment
                else ""
            ),
            "attachment_name": message.attachment_name,
        },
        status=201,
    )
