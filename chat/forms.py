from uuid import uuid4

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.utils.text import slugify

from .models import Message, Profile, Room, Story, validate_avatar_file


User = get_user_model()


class RegistrationForm(UserCreationForm):
    email = forms.EmailField(
        max_length=150,
        widget=forms.EmailInput(
            attrs={"autocomplete": "email", "placeholder": "you@example.com"}
        ),
    )
    display_name = forms.CharField(
        max_length=150,
        widget=forms.TextInput(
            attrs={"autocomplete": "name", "placeholder": "Your name"}
        ),
    )

    class Meta:
        model = User
        fields = ("email", "display_name")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if (
            User.objects.filter(email__iexact=email).exists()
            or User.objects.filter(username__iexact=email).exists()
            or Profile.objects.filter(pending_email__iexact=email).exists()
        ):
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.username = self.cleaned_data["email"]
        user.email = self.cleaned_data["email"]
        user.first_name = self.cleaned_data["display_name"].strip()
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user


class RoomForm(forms.ModelForm):
    max_members = forms.TypedChoiceField(
        choices=[
            (1, "1 person (owner only)"),
            (2, "2 people"),
            (3, "3 people"),
            (5, "5 people"),
            (10, "10 people"),
            ("", "No limit"),
        ],
        coerce=int,
        empty_value=None,
        initial=3,
    )

    class Meta:
        model = Room
        fields = ("name", "room_type", "max_members")
        widgets = {
            "name": forms.TextInput(
                attrs={"maxlength": 50, "placeholder": "e.g. Book club"}
            )
        }

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        slug = slugify(name)
        if not slug:
            raise forms.ValidationError("Enter a room name using letters or numbers.")
        if len(slug) > 50:
            raise forms.ValidationError("Room names must be 50 characters or fewer.")
        if slug in dict(Message.CHANNEL_CHOICES):
            raise forms.ValidationError("That name is reserved for a default channel.")
        return name

    def save(self, commit=True):
        room = super().save(commit=False)
        base_slug = slugify(self.cleaned_data["name"])[:40]
        room.slug = f"{base_slug}-{uuid4().hex[:8]}"
        if commit:
            room.save()
        return room


class StoryForm(forms.ModelForm):
    class Meta:
        model = Story
        fields = ("media", "audience")
        widgets = {
            "media": forms.FileInput(
                attrs={
                    "accept": (
                        "image/jpeg,image/png,image/gif,image/webp,"
                        "video/mp4,video/quicktime,video/webm"
                    )
                }
            ),
            "audience": forms.RadioSelect,
        }


class ProfileUpdateForm(forms.Form):
    display_name = forms.CharField(max_length=150)
    avatar = forms.FileField(
        required=False,
        validators=[validate_avatar_file],
        widget=forms.FileInput(
            attrs={"accept": "image/jpeg,image/png,image/gif,image/webp"}
        ),
    )

    def clean_display_name(self):
        display_name = self.cleaned_data["display_name"].strip()
        if not display_name:
            raise forms.ValidationError("Enter a display name.")
        return display_name

    def save(self, user, profile):
        user.first_name = self.cleaned_data["display_name"]
        user.save(update_fields=["first_name"])
        avatar = self.cleaned_data.get("avatar")
        if avatar:
            profile.avatar = avatar
            profile.save(update_fields=["avatar"])


class EmailChangeRequestForm(forms.Form):
    email = forms.EmailField(max_length=254)

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if email.casefold() == self.user.email.casefold():
            raise forms.ValidationError(
                "Enter an email address different from your current one."
            )
        user_model = get_user_model()
        if (
            user_model.objects.filter(email__iexact=email)
            .exclude(pk=self.user.pk)
            .exists()
            or user_model.objects.filter(username__iexact=email)
            .exclude(pk=self.user.pk)
            .exists()
            or Profile.objects.filter(pending_email__iexact=email)
            .exclude(user=self.user)
            .exists()
        ):
            raise forms.ValidationError("That email address is already associated with an account.")
        return email


class EmailVerificationForm(forms.Form):
    code = forms.RegexField(
        regex=r"^\d{6}$",
        error_messages={"invalid": "Enter the 6-digit verification code."},
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "maxlength": "6",
            }
        ),
    )
