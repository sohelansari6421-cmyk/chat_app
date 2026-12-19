from django.urls import path

from . import views

app_name = "chat"

urlpatterns = [
    path("", views.chat_home, name="home"),
    path("friends/", views.friends_page, name="friends"),
    path("friends/<int:user_id>/message/", views.direct_message_page, name="direct_message"),
    path(
        "api/friends/<int:user_id>/messages/",
        views.direct_messages_api,
        name="direct_messages",
    ),
    path(
        "messages/direct/<int:message_id>/attachment/",
        views.direct_message_attachment,
        name="direct_message_attachment",
    ),
    path(
        "messages/room/<int:message_id>/attachment/",
        views.room_message_attachment,
        name="room_message_attachment",
    ),
    path(
        "api/rooms/<slug:slug>/call/",
        views.room_call_api,
        name="room_call",
    ),
    path(
        "friends/<int:user_id>/call/<str:mode>/",
        views.start_friend_call,
        name="start_friend_call",
    ),
    path("calls/incoming/", views.incoming_calls_api, name="incoming_calls"),
    path("calls/<uuid:call_id>/", views.call_page, name="call"),
    path(
        "api/calls/<uuid:call_id>/",
        views.call_signal_api,
        name="call_signal",
    ),
    path("status/", views.status_page, name="status"),
    path("profile/", views.profile_page, name="profile"),
    path("profile/update/", views.update_profile, name="update_profile"),
    path("profile/email/request/", views.request_email_change, name="request_email_change"),
    path("profile/email/verify/", views.verify_email_change, name="verify_email_change"),
    path("stories/<int:story_id>/media/", views.story_media, name="story_media"),
    path("users/<int:user_id>/avatar/", views.avatar_media, name="avatar_media"),
    path("users/<int:user_id>/profile/", views.public_profile, name="user_profile"),
    path("users/<int:user_id>/follow/", views.toggle_follow, name="toggle_follow"),
    path("users/<int:user_id>/report/", views.report_user, name="report_user"),
    path("rooms/create/", views.create_room, name="create_room"),
    path("rooms/<slug:slug>/join/", views.join_room, name="join_room"),
    path("rooms/<slug:slug>/chat/", views.room_chat, name="room_chat"),
    path("about/", views.about, name="about"),
    path("privacy/", views.privacy_policy, name="privacy"),
    path("register/", views.register, name="register"),
    path("login/", views.sign_in, name="login"),
    path("logout/", views.sign_out, name="logout"),
    path("api/messages/", views.messages_api, name="messages"),
]
