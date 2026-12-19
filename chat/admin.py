from django.contrib import admin

from .models import Follow, Message, Profile, Story, UserReport


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ("author", "channel", "created_at")
    list_filter = ("channel", "created_at")
    search_fields = ("author", "text")


@admin.register(Follow)
class FollowAdmin(admin.ModelAdmin):
    list_display = ("follower", "followed", "created_at")
    list_filter = ("created_at",)
    search_fields = ("follower__email", "followed__email")


@admin.register(UserReport)
class UserReportAdmin(admin.ModelAdmin):
    list_display = ("reporter", "reported", "created_at")
    list_filter = ("created_at",)
    search_fields = ("reporter__email", "reported__email")


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "pending_email")
    search_fields = ("user__email", "user__username", "pending_email")


@admin.register(Story)
class StoryAdmin(admin.ModelAdmin):
    list_display = ("author", "audience", "created_at", "expires_at")
    list_filter = ("audience", "created_at", "expires_at")
    search_fields = ("author__email", "author__username")
