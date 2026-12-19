import json
import re
import tempfile
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (
    CallSession,
    CallSignal,
    DirectConversation,
    DirectMessage,
    Follow,
    Message,
    Profile,
    Room,
    RoomMembership,
    Story,
    UserReport,
)

User = get_user_model()


def image_upload(name="story.png"):
    return SimpleUploadedFile(
        name,
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        content_type="image/png",
    )


class ChatViewsTests(TestCase):
    def test_home_redirects_to_registration(self):
        response = self.client.get(reverse("chat:home"))

        self.assertRedirects(response, reverse("chat:register"))

    def test_home_has_room_search_and_create_controls(self):
        user = User.objects.create_user(
            username="alex@example.com",
            email="alex@example.com",
            password="safe-test-password-2026",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("chat:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="q"')
        self.assertContains(response, "chat/css/app.css?v=7")
        self.assertContains(response, "chat/css/components/bottom-navigation.css?v=4")
        self.assertContains(response, "chat app")
        self.assertContains(response, 'class="create-room-button"')
        self.assertContains(response, "Create room")
        self.assertContains(response, 'name="room_type"')
        self.assertContains(response, 'name="max_members"')
        self.assertContains(response, "Room names can be reused.")
        self.assertContains(response, "ROOMS")
        self.assertContains(response, "General")
        self.assertContains(response, "Technology")
        self.assertContains(response, "Gaming")
        self.assertContains(response, 'class="bottom-navigation"')
        self.assertNotContains(response, "CHAT PREVIEW")

    def test_create_room_and_find_it_by_search(self):
        user = User.objects.create_user(
            username="alex@example.com",
            email="alex@example.com",
            password="safe-test-password-2026",
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse("chat:create_room"),
            {
                "name": "Book Club",
                "room_type": Room.TYPE_VIDEO,
                "max_members": "3",
            },
        )

        room = Room.objects.get(name="Book Club")
        self.assertRedirects(response, reverse("chat:room_chat", args=[room.slug]))
        self.assertEqual(room.room_type, Room.TYPE_VIDEO)
        self.assertEqual(room.max_members, 3)
        self.assertTrue(RoomMembership.objects.filter(room=room, user=user).exists())
        selected_room = self.client.get(reverse("chat:home"), {"room": room.slug})
        self.assertEqual(selected_room.context["selected_channel"], room.slug)
        self.assertEqual(selected_room.context["current_room_type"], Room.TYPE_VIDEO)
        room_page = self.client.get(reverse("chat:room_chat", args=[room.slug]))
        self.assertContains(room_page, "VIDEO MODE")
        self.assertContains(room_page, "Video, voice, and text are available")
        self.assertContains(
            room_page,
            "The room owner cannot turn them on for someone else.",
        )
        search_results = self.client.get(reverse("chat:home"), {"q": "book"})
        self.assertContains(search_results, room.slug)
        self.assertContains(search_results, "Book Club")
        self.assertEqual(
            self.client.get(
                reverse("chat:messages"),
                {"channel": room.slug, "session_id": str(uuid4())},
            ).status_code,
            200,
        )

    def test_create_room_allows_reused_names_with_distinct_slugs(self):
        Room.objects.create(name="Book Club", slug="book-club")
        user = User.objects.create_user(
            username="alex@example.com",
            email="alex@example.com",
            password="safe-test-password-2026",
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse("chat:create_room"),
            {
                "name": "Book Club",
                "room_type": Room.TYPE_CHAT,
                "max_members": "1",
            },
        )

        new_room = Room.objects.exclude(slug="book-club").get(name="Book Club")
        self.assertRedirects(
            response,
            reverse("chat:room_chat", args=[new_room.slug]),
        )
        self.assertEqual(Room.objects.filter(name="Book Club").count(), 2)
        self.assertEqual(new_room.max_members, 1)

    def test_room_join_enforces_capacity_including_owner(self):
        owner = User.objects.create_user(username="owner@example.com")
        other_user = User.objects.create_user(username="other@example.com")
        room = Room.objects.create(
            name="Solo room",
            slug="solo-room",
            owner=owner,
            max_members=1,
        )
        RoomMembership.objects.create(room=room, user=owner)
        self.client.force_login(other_user)

        response = self.client.post(reverse("chat:join_room", args=[room.slug]))

        self.assertRedirects(response, reverse("chat:home"))
        self.assertFalse(
            RoomMembership.objects.filter(room=room, user=other_user).exists()
        )

    def test_room_join_adds_membership(self):
        owner = User.objects.create_user(username="owner@example.com")
        other_user = User.objects.create_user(username="other@example.com")
        room = Room.objects.create(
            name="Open room",
            slug="open-room",
            owner=owner,
            max_members=2,
        )
        RoomMembership.objects.create(room=room, user=owner)
        self.client.force_login(other_user)

        response = self.client.post(reverse("chat:join_room", args=[room.slug]))

        self.assertRedirects(response, reverse("chat:room_chat", args=[room.slug]))
        self.assertTrue(
            RoomMembership.objects.filter(room=room, user=other_user).exists()
        )
        self.assertEqual(
            self.client.get(reverse("chat:room_chat", args=[room.slug])).status_code,
            200,
        )

    def test_room_chat_respects_membership_and_text_mode_has_no_call_features(self):
        owner = User.objects.create_user(username="owner@example.com")
        visitor = User.objects.create_user(username="visitor@example.com")
        room = Room.objects.create(
            name="Text room",
            slug="text-room",
            owner=owner,
            room_type=Room.TYPE_CHAT,
        )
        RoomMembership.objects.create(room=room, user=owner)
        room_url = reverse("chat:room_chat", args=[room.slug])

        self.client.force_login(visitor)
        self.assertEqual(self.client.get(room_url).status_code, 404)
        denied_messages = self.client.get(
            reverse("chat:messages"),
            {"channel": room.slug},
        )
        self.assertEqual(denied_messages.status_code, 403)

        self.client.force_login(owner)
        room_page = self.client.get(room_url)
        self.assertContains(room_page, "TEXT MODE")
        self.assertContains(room_page, "Text chat · calls are not available")
        self.assertContains(room_page, "Exit chat")
        for tool in (
            "Chrome",
            "YouTube",
            "Spotify",
            "Emoji",
            "Share location",
            "Attach file",
        ):
            self.assertContains(room_page, tool)
        self.assertContains(room_page, 'data-tool="web"')
        self.assertContains(room_page, 'data-tool="youtube"')
        self.assertContains(room_page, 'data-tool="games"')
        self.assertContains(room_page, "Chess")
        self.assertContains(room_page, "UNO")
        self.assertContains(room_page, "Ludo")
        self.assertContains(room_page, "Tic-Tac-Toe")
        self.assertNotContains(room_page, "Voice call")
        self.assertNotContains(room_page, "Video call")

    def test_voice_and_video_room_pages_include_private_device_controls(self):
        user = User.objects.create_user(username="room-caller@example.com")
        self.client.force_login(user)
        for room_type in (Room.TYPE_VOICE, Room.TYPE_VIDEO):
            room = Room.objects.create(
                name=f"{room_type.title()} call",
                slug=f"{room_type}-call-room",
                owner=user,
                room_type=room_type,
                max_members=3,
            )
            RoomMembership.objects.create(room=room, user=user)
            page = self.client.get(reverse("chat:room_chat", args=[room.slug]))
            self.assertContains(page, "Join call")
            self.assertContains(page, "Enable my microphone")
            self.assertContains(page, "Mute my microphone")
            if room_type == Room.TYPE_VIDEO:
                self.assertContains(page, "Enable my camera")
                self.assertContains(page, "Turn my camera off")
            else:
                self.assertNotContains(page, "Enable my camera")

    def test_room_voice_call_requires_membership_and_relays_signals_only_to_target(self):
        caller = User.objects.create_user(username="room-caller@example.com")
        participant = User.objects.create_user(username="room-participant@example.com")
        outsider = User.objects.create_user(username="room-outsider@example.com")
        room = Room.objects.create(
            name="Voice room",
            slug="voice-room-call",
            owner=caller,
            room_type=Room.TYPE_VOICE,
            max_members=2,
        )
        RoomMembership.objects.create(room=room, user=caller)
        RoomMembership.objects.create(room=room, user=participant)
        api_url = reverse("chat:room_call", args=[room.slug])

        self.client.force_login(outsider)
        self.assertEqual(self.client.get(api_url).status_code, 403)
        self.assertEqual(
            self.client.post(
                api_url,
                data=json.dumps({"action": "join"}),
                content_type="application/json",
            ).status_code,
            403,
        )

        self.client.force_login(caller)
        joined = self.client.post(
            api_url,
            data=json.dumps({"action": "join"}),
            content_type="application/json",
        )
        self.assertEqual(joined.status_code, 200)
        call_id = joined.json()["call_id"]

        participant_client = self.client_class()
        participant_client.force_login(participant)
        participant_joined = participant_client.post(
            api_url,
            data=json.dumps({"action": "join"}),
            content_type="application/json",
        )
        self.assertEqual(participant_joined.json()["call_id"], call_id)
        self.assertEqual(len(self.client.get(api_url).json()["participants"]), 2)

        offer = {"type": "offer", "sdp": "test-offer"}
        sent = self.client.post(
            api_url,
            data=json.dumps(
                {
                    "action": "signal",
                    "call_id": call_id,
                    "recipient_id": participant.pk,
                    "type": "offer",
                    "payload": offer,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(sent.status_code, 201)
        self.assertEqual(
            participant_client.get(api_url).json()["signals"][0]["payload"],
            offer,
        )
        participant_client.post(
            api_url,
            data=json.dumps({"action": "leave"}),
            content_type="application/json",
        )
        self.assertEqual(len(self.client.get(api_url).json()["participants"]), 1)

    def test_friends_tabs_show_mutual_follows_and_correct_counts(self):
        current_user = User.objects.create_user(
            username="current@example.com",
            email="current@example.com",
            password="safe-test-password-2026",
            first_name="Current User",
        )
        mutual_friend = User.objects.create_user(
            username="mutual@example.com",
            email="mutual@example.com",
            password="safe-test-password-2026",
            first_name="Mutual Friend",
        )
        following_only = User.objects.create_user(
            username="following@example.com",
            email="following@example.com",
            password="safe-test-password-2026",
            first_name="Following Only",
        )
        follower_only = User.objects.create_user(
            username="follower@example.com",
            email="follower@example.com",
            password="safe-test-password-2026",
            first_name="Follower Only",
        )
        Follow.objects.create(follower=current_user, followed=mutual_friend)
        Follow.objects.create(follower=mutual_friend, followed=current_user)
        Follow.objects.create(follower=current_user, followed=following_only)
        Follow.objects.create(follower=follower_only, followed=current_user)
        self.client.force_login(current_user)

        friends_response = self.client.get(reverse("chat:friends"), {"tab": "friends"})
        self.assertContains(friends_response, "Mutual Friend")
        self.assertNotContains(friends_response, "Following Only")
        self.assertNotContains(friends_response, "Follower Only")
        self.assertContains(friends_response, "Message")
        self.assertContains(friends_response, "Voice</button>")
        self.assertContains(friends_response, "Video</button>")
        self.assertEqual(friends_response.context["friends_count"], 1)
        self.assertEqual(friends_response.context["following_count"], 2)
        self.assertEqual(friends_response.context["followers_count"], 2)

        following_response = self.client.get(
            reverse("chat:friends"), {"tab": "following"}
        )
        self.assertContains(following_response, "Following Only")
        self.assertNotContains(following_response, "Follower Only")

        followers_response = self.client.get(
            reverse("chat:friends"), {"tab": "followers"}
        )
        self.assertContains(followers_response, "Follower Only")
        self.assertNotContains(followers_response, "Following Only")

    def test_only_mutual_friends_can_open_and_send_direct_messages(self):
        sender = User.objects.create_user(
            username="sender@example.com",
            first_name="Sender",
        )
        recipient = User.objects.create_user(
            username="recipient@example.com",
            first_name="Recipient",
        )
        self.client.force_login(sender)
        page_url = reverse("chat:direct_message", args=[recipient.pk])
        api_url = reverse("chat:direct_messages", args=[recipient.pk])

        self.assertEqual(self.client.get(page_url).status_code, 404)
        denied = self.client.post(
            api_url,
            data=json.dumps({"text": "Private message"}),
            content_type="application/json",
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(DirectMessage.objects.count(), 0)

        Follow.objects.create(follower=sender, followed=recipient)
        Follow.objects.create(follower=recipient, followed=sender)
        page = self.client.get(page_url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Private chat")
        self.assertContains(page, "Exit chat")
        for tool in (
            "Chrome",
            "YouTube",
            "Spotify",
            "Emoji",
            "Share location",
            "Attach file",
        ):
            self.assertContains(page, tool)
        self.assertEqual(DirectConversation.objects.count(), 0)

        empty_send = self.client.post(
            api_url,
            data=json.dumps({"text": "  "}),
            content_type="application/json",
        )
        self.assertEqual(empty_send.status_code, 400)
        self.assertEqual(DirectConversation.objects.count(), 0)

        sent = self.client.post(
            api_url,
            data=json.dumps({"text": "Hello privately"}),
            content_type="application/json",
        )
        self.assertEqual(sent.status_code, 201)
        self.assertEqual(sent.json()["text"], "Hello privately")
        self.assertEqual(DirectConversation.objects.count(), 1)

        self.client.force_login(recipient)
        received = self.client.get(
            reverse("chat:direct_messages", args=[sender.pk])
        )
        self.assertEqual(received.status_code, 200, received.content)
        self.assertEqual(received.json()[0]["text"], "Hello privately")
        self.assertFalse(received.json()[0]["is_mine"])

    def test_direct_chat_attachment_is_validated_and_visible_only_to_friends(self):
        sender = User.objects.create_user(username="attachment-sender@example.com")
        recipient = User.objects.create_user(username="attachment-recipient@example.com")
        outsider = User.objects.create_user(username="attachment-outsider@example.com")
        Follow.objects.create(follower=sender, followed=recipient)
        Follow.objects.create(follower=recipient, followed=sender)
        self.client.force_login(sender)
        api_url = reverse("chat:direct_messages", args=[recipient.pk])

        invalid = self.client.post(
            api_url,
            {"text": "", "attachment": SimpleUploadedFile("bad.txt", b"\xff\x00")},
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(DirectMessage.objects.count(), 0)

        sent = self.client.post(
            api_url,
            {"text": "Photo", "attachment": image_upload("photo.png")},
        )
        self.assertEqual(sent.status_code, 201, sent.content)
        self.assertEqual(sent.json()["attachment_name"], "photo.png")
        message = DirectMessage.objects.get()
        try:
            attachment_url = reverse(
                "chat:direct_message_attachment",
                args=[message.pk],
            )
            response = self.client.get(attachment_url)
            self.assertEqual(response.status_code, 200)
            self.assertIn("attachment", response["Content-Disposition"])

            self.client.force_login(outsider)
            self.assertEqual(self.client.get(attachment_url).status_code, 404)
        finally:
            message.attachment.delete(save=False)

    def test_private_messages_older_than_one_day_are_removed(self):
        sender = User.objects.create_user(username="sender@example.com")
        recipient = User.objects.create_user(username="recipient@example.com")
        Follow.objects.create(follower=sender, followed=recipient)
        Follow.objects.create(follower=recipient, followed=sender)
        participant_a, participant_b = sorted((sender, recipient), key=lambda user: user.pk)
        conversation = DirectConversation.objects.create(
            participant_a=participant_a,
            participant_b=participant_b,
        )
        expired = DirectMessage.objects.create(
            conversation=conversation,
            sender=sender,
            text="Expired message",
        )
        recent = DirectMessage.objects.create(
            conversation=conversation,
            sender=recipient,
            text="Recent message",
        )
        DirectMessage.objects.filter(pk=expired.pk).update(
            created_at=timezone.now() - timedelta(days=1, seconds=1)
        )

        self.client.force_login(sender)
        response = self.client.get(
            reverse("chat:direct_messages", args=[recipient.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()], [recent.pk])
        self.assertFalse(DirectMessage.objects.filter(pk=expired.pk).exists())
        self.assertTrue(DirectMessage.objects.filter(pk=recent.pk).exists())

    def test_friend_video_calls_require_mutual_friendship_and_user_consent(self):
        caller = User.objects.create_user(username="caller@example.com")
        callee = User.objects.create_user(username="callee@example.com")
        self.client.force_login(caller)
        call_url = reverse("chat:start_friend_call", args=[callee.pk, "video"])

        self.assertEqual(self.client.post(call_url).status_code, 404)
        Follow.objects.create(follower=caller, followed=callee)
        Follow.objects.create(follower=callee, followed=caller)
        started = self.client.post(call_url)
        call = CallSession.objects.get(caller=caller, callee=callee)
        self.assertRedirects(started, reverse("chat:call", args=[call.call_id]))

        page = self.client.get(reverse("chat:call", args=[call.call_id]))
        self.assertContains(page, "Only you control your devices")
        self.assertContains(page, "The other person cannot turn your microphone or camera on.")
        self.assertContains(page, "Hang up")
        self.assertContains(page, 'data-action="enable-mic"')
        self.assertContains(page, 'data-action="enable-camera"')
        self.assertContains(page, 'data-action="toggle-mic"')
        self.assertContains(page, 'data-action="toggle-camera"')

        api_url = reverse("chat:call_signal", args=[call.call_id])
        self.client.force_login(callee)
        accepted = self.client.post(
            api_url,
            data=json.dumps({"action": "accept"}),
            content_type="application/json",
        )
        self.assertEqual(accepted.status_code, 200)
        self.client.post(
            api_url,
            data=json.dumps({"action": "ready"}),
            content_type="application/json",
        )
        self.client.force_login(caller)
        self.client.post(
            api_url,
            data=json.dumps({"action": "ready"}),
            content_type="application/json",
        )
        offer = {
            "type": CallSignal.TYPE_OFFER,
            "sdp": "test-offer",
        }
        sent = self.client.post(
            api_url,
            data=json.dumps(
                {"action": "signal", "type": CallSignal.TYPE_OFFER, "payload": offer}
            ),
            content_type="application/json",
        )
        self.assertEqual(sent.status_code, 200)

        self.client.force_login(callee)
        signals = self.client.get(api_url).json()["signals"]
        self.assertEqual(signals[0]["payload"], offer)

        self.client.force_login(caller)
        ended = self.client.post(
            api_url,
            data=json.dumps({"action": "end"}),
            content_type="application/json",
        )
        self.assertEqual(ended.status_code, 200)
        self.assertFalse(CallSignal.objects.filter(call=call).exists())

    def test_follow_action_toggles_and_rejects_self_follow(self):
        current_user = User.objects.create_user(
            username="current@example.com",
            email="current@example.com",
            password="safe-test-password-2026",
        )
        person = User.objects.create_user(
            username="person@example.com",
            email="person@example.com",
            password="safe-test-password-2026",
        )
        self.client.force_login(current_user)
        follow_url = reverse("chat:toggle_follow", args=[person.pk])

        response = self.client.post(
            follow_url, {"tab": "followers", "action": "follow"}
        )
        self.assertRedirects(
            response, f"{reverse('chat:friends')}?tab=followers"
        )
        self.assertTrue(
            Follow.objects.filter(follower=current_user, followed=person).exists()
        )

        self.client.post(follow_url, {"tab": "following", "action": "follow"})
        self.assertEqual(
            Follow.objects.filter(follower=current_user, followed=person).count(),
            1,
        )

        self.client.post(follow_url, {"tab": "friends", "action": "unfollow"})
        self.assertFalse(
            Follow.objects.filter(follower=current_user, followed=person).exists()
        )

        self.client.post(
            reverse("chat:toggle_follow", args=[current_user.pk]),
            {"action": "follow"},
        )
        self.assertFalse(Follow.objects.filter(follower=current_user).exists())

    def test_report_action_records_only_one_report_per_user(self):
        reporter = User.objects.create_user(
            username="reporter@example.com",
            email="reporter@example.com",
            password="safe-test-password-2026",
        )
        reported = User.objects.create_user(
            username="reported@example.com",
            email="reported@example.com",
            password="safe-test-password-2026",
        )
        self.client.force_login(reporter)
        report_url = reverse("chat:report_user", args=[reported.pk])

        self.client.post(report_url, {"tab": "friends"})
        self.client.post(report_url, {"tab": "friends"})
        self.client.post(reverse("chat:report_user", args=[reporter.pk]))

        self.assertEqual(
            UserReport.objects.filter(reporter=reporter, reported=reported).count(),
            1,
        )
        self.assertFalse(
            UserReport.objects.filter(reporter=reporter, reported=reporter).exists()
        )

    def test_about_and_privacy_pages_are_available(self):
        for page, template, heading in (
            ("about", "chat/about.html", "About Orbit"),
            ("privacy", "chat/privacy.html", "Privacy Policy"),
        ):
            with self.subTest(page=page):
                response = self.client.get(reverse(f"chat:{page}"))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, heading)
                self.assertTemplateUsed(response, template)

    def test_registration_creates_user(self):
        response = self.client.post(
            reverse("chat:register"),
            {
                "display_name": "Alex Morgan",
                "email": "alex@example.com",
                "password1": "safe-test-password-2026",
                "password2": "safe-test-password-2026",
            },
        )

        user = User.objects.get(email="alex@example.com")
        self.assertRedirects(response, reverse("chat:home"))
        self.assertTrue(user.check_password("safe-test-password-2026"))
        self.assertEqual(user.first_name, "Alex Morgan")
        self.assertIn("_auth_user_id", self.client.session)

    def test_registration_form_contains_only_account_fields(self):
        response = self.client.get(reverse("chat:register"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.context["form"].fields),
            {"email", "display_name", "password1", "password2"},
        )

    def test_registration_rejects_duplicate_email(self):
        User.objects.create_user(
            username="existing@example.com",
            email="existing@example.com",
            password="safe-test-password-2026",
        )

        response = self.client.post(
            reverse("chat:register"),
            {
                "display_name": "New User",
                "email": "EXISTING@example.com",
                "password1": "safe-test-password-2026",
                "password2": "safe-test-password-2026",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "An account with this email already exists.")
        self.assertEqual(User.objects.count(), 1)

    @override_settings(
        GOOGLE_OAUTH_CLIENT_ID="test-client-id",
        GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
    )
    def test_login_page_renders_google_signin_link_when_configured(self):
        response = self.client.get(reverse("chat:login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Continue with Google")

    def test_login_and_post_logout_end_session(self):
        user = User.objects.create_user(
            username="alex@example.com",
            email="alex@example.com",
            password="safe-test-password-2026",
        )
        self.client.force_login(user)

        response = self.client.post(reverse("chat:logout"))

        self.assertRedirects(response, reverse("chat:login"))
        self.assertNotIn("_auth_user_id", self.client.session)

        response = self.client.post(
            reverse("chat:login"),
            {"username": "alex@example.com", "password": "safe-test-password-2026"},
        )
        self.assertRedirects(response, reverse("chat:home"))
        self.assertIn("_auth_user_id", self.client.session)

    def test_session_lifetime_is_30_days_and_sliding(self):
        self.assertEqual(settings.SESSION_COOKIE_AGE, 30 * 24 * 60 * 60)
        self.assertTrue(settings.SESSION_SAVE_EVERY_REQUEST)

    def test_get_messages_returns_selected_channel(self):
        user = User.objects.create_user(username="messages@example.com")
        self.client.force_login(user)
        session_id = str(uuid4())
        self.client.get(
            reverse("chat:messages"),
            {"channel": "general", "session_id": session_id},
        )
        general_message = Message.objects.create(
            channel="general",
            author="Alex",
            text="Hello team",
        )
        Message.objects.create(channel="design", author="Sam", text="Mockup ready")

        response = self.client.get(
            reverse("chat:messages"),
            {"channel": "general", "session_id": session_id},
        )

        self.assertEqual(response.status_code, 200)
        messages = response.json()
        self.assertTrue(any(message["id"] == general_message.id for message in messages))
        self.assertTrue(all(message["channel"] == "general" for message in messages))

    def test_get_messages_rejects_unknown_channel(self):
        self.client.force_login(User.objects.create_user(username="messages@example.com"))
        response = self.client.get(reverse("chat:messages"), {"channel": "private"})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "Unknown channel."})

    def test_post_creates_message_in_custom_room(self):
        user = User.objects.create_user(username="messages@example.com")
        room = Room.objects.create(name="Book Club", slug="book-club", owner=user)
        RoomMembership.objects.create(room=room, user=user)
        self.client.force_login(user)
        session_id = str(uuid4())

        response = self.client.post(
            reverse("chat:messages"),
            data=json.dumps(
                {
                    "channel": "book-club",
                    "author": "Alex",
                    "session_id": session_id,
                    "text": "Hello room",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(Message.objects.filter(channel="book-club").exists())

    def test_room_messages_are_pruned_when_the_last_viewer_leaves(self):
        user = User.objects.create_user(username="messages@example.com")
        self.client.force_login(user)
        url = reverse("chat:messages")
        first_session = str(uuid4())
        second_session = str(uuid4())

        self.client.get(
            url,
            {"channel": "general", "session_id": first_session},
        )
        sent = self.client.post(
            url,
            data=json.dumps(
                {
                    "channel": "general",
                    "session_id": first_session,
                    "text": "Temporary message",
                }
            ),
            content_type="application/json",
        )
        message_id = sent.json()["id"]

        second_view = self.client.get(
            url,
            {"channel": "general", "session_id": second_session},
        )
        self.assertEqual(second_view.json(), [])
        first_view = self.client.get(
            url,
            {"channel": "general", "session_id": first_session},
        )
        self.assertEqual([item["id"] for item in first_view.json()], [message_id])

        left = self.client.post(
            url,
            data=json.dumps(
                {
                    "action": "leave",
                    "channel": "general",
                    "session_id": first_session,
                    "text": "",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(left.status_code, 200)
        self.assertFalse(Message.objects.filter(pk=message_id).exists())
        self.assertEqual(
            self.client.get(
                url,
                {"channel": "general", "session_id": first_session},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.get(
                url,
                {"channel": "general", "session_id": second_session},
            ).json(),
            [],
        )

    def test_post_creates_message(self):
        self.client.force_login(
            User.objects.create_user(
                username="alex@example.com",
                first_name="Alex",
            )
        )
        session_id = str(uuid4())
        self.client.get(
            reverse("chat:messages"),
            {"channel": "general", "session_id": session_id},
        )
        initial_count = Message.objects.count()
        response = self.client.post(
            reverse("chat:messages"),
            data=json.dumps(
                {
                    "channel": "general",
                    "author": "Alex",
                    "session_id": session_id,
                    "text": "Hello team",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["text"], "Hello team")
        self.assertEqual(Message.objects.count(), initial_count + 1)

    def test_post_rejects_empty_message(self):
        self.client.force_login(User.objects.create_user(username="messages@example.com"))
        session_id = str(uuid4())
        self.client.get(
            reverse("chat:messages"),
            {"channel": "general", "session_id": session_id},
        )
        initial_count = Message.objects.count()
        response = self.client.post(
            reverse("chat:messages"),
            data=json.dumps(
                {
                    "channel": "general",
                    "session_id": session_id,
                    "author": "Alex",
                    "text": "  ",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Message.objects.count(), initial_count)

    def test_post_rejects_invalid_json(self):
        self.client.force_login(User.objects.create_user(username="messages@example.com"))
        response = self.client.post(
            reverse("chat:messages"),
            data="{",
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)

    def test_story_visibility_uses_each_story_audience_and_expiry(self):
        viewer = User.objects.create_user(username="viewer@example.com")
        follower_author = User.objects.create_user(
            username="follower@example.com", first_name="Follower Story"
        )
        mutual_author = User.objects.create_user(
            username="mutual@example.com", first_name="Mutual Story"
        )
        one_way_author = User.objects.create_user(
            username="oneway@example.com", first_name="One Way Story"
        )
        unrelated_author = User.objects.create_user(
            username="unrelated@example.com", first_name="Unrelated Story"
        )
        Follow.objects.create(follower=viewer, followed=follower_author)
        Follow.objects.create(follower=viewer, followed=mutual_author)
        Follow.objects.create(follower=mutual_author, followed=viewer)
        Follow.objects.create(follower=viewer, followed=one_way_author)
        self.client.force_login(viewer)

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                own_story = Story.objects.create(
                    author=viewer,
                    media=image_upload(),
                    audience=Story.AUDIENCE_FOLLOWERS,
                )
                follower_story = Story.objects.create(
                    author=follower_author,
                    media=image_upload(),
                    audience=Story.AUDIENCE_FOLLOWERS,
                )
                friends_story = Story.objects.create(
                    author=mutual_author,
                    media=image_upload(),
                    audience=Story.AUDIENCE_FRIENDS,
                )
                public_story = Story.objects.create(
                    author=unrelated_author,
                    media=image_upload(),
                    audience=Story.AUDIENCE_EVERYONE,
                )
                Story.objects.create(
                    author=one_way_author,
                    media=image_upload(),
                    audience=Story.AUDIENCE_FRIENDS,
                )
                Story.objects.create(
                    author=unrelated_author,
                    media=image_upload(),
                    audience=Story.AUDIENCE_FOLLOWERS,
                )
                expired_story = Story.objects.create(
                    author=unrelated_author,
                    media=image_upload(),
                    audience=Story.AUDIENCE_EVERYONE,
                    expires_at=timezone.now() - timedelta(seconds=1),
                )

                response = self.client.get(reverse("chat:status"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.context["stories"].values_list("pk", flat=True)),
            {own_story.pk, follower_story.pk, friends_story.pk, public_story.pk},
        )
        self.assertNotIn(
            expired_story.pk,
            response.context["stories"].values_list("pk", flat=True),
        )
        self.assertContains(response, "Followers")
        self.assertContains(response, "Friends")
        self.assertContains(response, "Everyone")

    def test_story_upload_sets_selected_audience_and_expires_after_24_hours(self):
        user = User.objects.create_user(username="story-author@example.com")
        self.client.force_login(user)

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    reverse("chat:status"),
                    {
                        "media": image_upload(),
                        "audience": Story.AUDIENCE_FRIENDS,
                    },
                )

        story = Story.objects.get(author=user)
        self.assertRedirects(response, reverse("chat:status"))
        self.assertEqual(story.audience, Story.AUDIENCE_FRIENDS)
        self.assertAlmostEqual(
            (story.expires_at - story.created_at).total_seconds(),
            24 * 60 * 60,
            delta=2,
        )

    def test_story_upload_rejects_invalid_image_contents(self):
        user = User.objects.create_user(username="invalid-story@example.com")
        self.client.force_login(user)

        response = self.client.post(
            reverse("chat:status"),
            {
                "media": SimpleUploadedFile(
                    "story.png", b"not an image", content_type="image/png"
                ),
                "audience": Story.AUDIENCE_EVERYONE,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Story.objects.count(), 0)
        self.assertContains(response, "Upload a supported image or video file.")

    def test_profile_counts_editing_and_shareable_profile(self):
        user = User.objects.create_user(
            username="profile-owner@example.com",
            email="profile-owner@example.com",
            first_name="Profile Owner",
        )
        friend = User.objects.create_user(
            username="profile-friend@example.com",
            email="profile-friend@example.com",
            first_name="Profile Friend",
        )
        following = User.objects.create_user(username="following@example.com")
        follower = User.objects.create_user(username="follower-profile@example.com")
        Follow.objects.create(follower=user, followed=friend)
        Follow.objects.create(follower=friend, followed=user)
        Follow.objects.create(follower=user, followed=following)
        Follow.objects.create(follower=follower, followed=user)
        self.client.force_login(user)

        response = self.client.get(reverse("chat:profile"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["friends_count"], 1)
        self.assertEqual(response.context["following_count"], 2)
        self.assertEqual(response.context["followers_count"], 2)
        self.assertContains(response, reverse("chat:user_profile", args=[user.pk]))

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                update_response = self.client.post(
                    reverse("chat:update_profile"),
                    {
                        "display_name": "Updated Name",
                        "avatar": image_upload("avatar.png"),
                    },
                )

        user.refresh_from_db()
        profile = Profile.objects.get(user=user)
        self.assertRedirects(update_response, reverse("chat:profile"))
        self.assertEqual(user.first_name, "Updated Name")
        self.assertTrue(profile.avatar.name.endswith(".png"))

        public_response = self.client.get(
            reverse("chat:user_profile", args=[friend.pk])
        )
        self.assertEqual(public_response.status_code, 200)
        self.assertContains(public_response, "Profile Friend")
        self.assertNotContains(public_response, "profile-friend@example.com")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_email_change_verification_keeps_old_login_until_three_day_delay(self):
        user = User.objects.create_user(
            username="old-address@example.com",
            email="old-address@example.com",
            password="safe-test-password-2026",
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse("chat:request_email_change"),
            {"email": "new-address@example.com"},
        )
        profile = Profile.objects.get(user=user)
        self.assertRedirects(response, reverse("chat:profile"))
        self.assertEqual(mail.outbox[-1].to, ["new-address@example.com"])
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        self.assertNotEqual(profile.pending_email_otp_hash, code)
        self.assertIsNone(profile.pending_email_verified_at)

        self.client.post(reverse("chat:verify_email_change"), {"code": code})
        profile.refresh_from_db()
        user.refresh_from_db()
        activation_at = profile.pending_email_activation_at
        self.assertEqual(user.email, "old-address@example.com")
        self.assertEqual(user.username, "old-address@example.com")
        self.assertEqual(
            activation_at - profile.pending_email_verified_at,
            timedelta(days=3),
        )

        self.client.post(reverse("chat:logout"))
        early_login = self.client.post(
            reverse("chat:login"),
            {
                "username": "new-address@example.com",
                "password": "safe-test-password-2026",
            },
        )
        self.assertEqual(early_login.status_code, 200)

        old_login = self.client.post(
            reverse("chat:login"),
            {
                "username": "old-address@example.com",
                "password": "safe-test-password-2026",
            },
        )
        self.assertRedirects(old_login, reverse("chat:home"))
        self.client.post(reverse("chat:logout"))

        with patch(
            "chat.views.timezone.now",
            return_value=activation_at + timedelta(seconds=1),
        ):
            new_login = self.client.post(
                reverse("chat:login"),
                {
                    "username": "new-address@example.com",
                    "password": "safe-test-password-2026",
                },
            )

        user.refresh_from_db()
        profile.refresh_from_db()
        self.assertRedirects(new_login, reverse("chat:home"))
        self.assertEqual(user.email, "new-address@example.com")
        self.assertEqual(user.username, "new-address@example.com")
        self.assertEqual(profile.pending_email, "")
