# chat app

A Django chat app with email/password registration, optional Google OAuth sign-in, public rooms, friend-only direct messages and calls, follow-based friends, 24-hour stories, profile editing, and delayed verified email changes.

## Run locally

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Sessions use a rolling 30-day lifetime, and logging out immediately invalidates the current session.

## Neon PostgreSQL

The app uses local SQLite when `DATABASE_URL` is not set and `DEBUG` is enabled. To use Neon locally, set `DATABASE_URL` in your shell to the connection string from Neon, then run `python manage.py migrate`. Keep the connection string secret and do not commit it.

For Railway, create a Neon project, copy its pooled connection string (the hostname contains `-pooler`), and add it as the `DATABASE_URL` variable in the Railway app service's Variables settings. Neon connection strings should include `sslmode=require`; Django also requires SSL for this connection. Before deploying a schema change, run `python manage.py migrate` against the Neon database using its direct, non-pooled connection string. Do not paste database credentials into source code or chat.

## Deploy to Railway

The project includes Gunicorn and WhiteNoise for serving Django and static assets in production. Connect the GitHub repository to Railway, leave the build command on automatic detection, and set the service start command to:

```sh
python manage.py collectstatic --noinput && python manage.py migrate --noinput && gunicorn config.wsgi:application --bind 0.0.0.0:$PORT
```

Set these variables in the Railway service before deploying:

- `DJANGO_DEBUG` = `false`
- `DJANGO_SECRET_KEY` = a newly generated Django secret key
- `DJANGO_ALLOWED_HOSTS` = the Railway domain without `https://`
- `DJANGO_CSRF_TRUSTED_ORIGINS` = the Railway domain with `https://`
- `DATABASE_URL` = Neon's pooled connection string

Generate a secret locally with `.venv/bin/python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`. Never add the generated value or Neon connection string to Git.

Railway's local filesystem is not a permanent file store. Profile photos and private chat/story attachments can disappear after a redeploy or restart unless persistent storage is configured. Neon stores the database, not uploaded files. For a demo, avoid relying on uploaded files until a persistent volume or private object storage is configured.

## Google OAuth setup

Create a Google OAuth client for a web application and add this authorized redirect URI:

```text
http://localhost:8000/accounts/google/login/callback/
```
  
Set the client credentials in your environment before starting Django:

```sh
export GOOGLE_OAUTH_CLIENT_ID="your-client-id"
export GOOGLE_OAUTH_CLIENT_SECRET="your-client-secret"
```

The Google sign-in button remains disabled with a setup warning until both values are present.

## Stories and profile

Stories accept supported image/video uploads and expire after 24 hours. Each story can be shared with Followers, Friends (mutual follows), or Everyone. Story media is stored separately under `PRIVATE_STORY_ROOT` and served only after the viewer's audience access is checked. Profile photos are stored under `MEDIA_ROOT` and served through the app.

Changing the login email sends a one-time verification code. In local development, when `EMAIL_HOST` is not set, Django prints the email and code in the runserver console. Configure SMTP for delivery:

```sh
export EMAIL_HOST="smtp.example.com"
export EMAIL_PORT="587"
export EMAIL_HOST_USER="your-smtp-user"
export EMAIL_HOST_PASSWORD="your-smtp-password"
export EMAIL_USE_TLS="true"
export DEFAULT_FROM_EMAIL="no-reply@example.com"
```

The current email remains the login email for three days after the new address is verified. Once that delay has passed, signing in with the new email activates it. In production, keep `PRIVATE_STORY_ROOT` outside any publicly served directory and configure durable private storage for story media. Use a properly configured media host or object storage for public profile photos rather than Django's development media handler.

## Public rooms and calls

Rooms are public and joinable by anyone until their owner-selected capacity is reached. The capacity includes the owner; a limit of one creates an owner-only room. Room names may be reused because each room has its own generated URL slug. Chat mode is text-only; Voice mode permits text and audio but not video; Video mode permits text, audio, and video. Voice and Video rooms support live group calls with a per-person microphone control and (for Video) camera control. Active call participation follows room membership, so a room with no member limit also has no call participant limit; large peer-to-peer calls can overwhelm browsers and should use an owner-selected room limit.

Direct messages and 1:1 calls are available only between mutual friends. Private messages and their attachments are deleted after 24 hours. Both room and private chats include emoji, link insertion for Chrome/YouTube/Spotify, user-approved location sharing, and image/document attachments up to 10 MB. Location is only inserted as a map link after browser permission; it is shared only when the user sends the message. Attachments are stored under `PRIVATE_CHAT_ROOT` and served through access-checked routes, not exposed by the static media server. Keep that directory outside any publicly served location and back it up only as private user content. Room messages are visible only to chat sessions that were present when the message was sent; messages are removed when no active session can still see them. Active room sessions send a heartbeat, and close their session when leaving.

Run `python manage.py cleanup_chat_data` periodically (for example, hourly in the deployment scheduler) to remove expired private messages, room messages left behind by disconnected browsers, and old call-signaling records. Room-presence heartbeats expire after 30 seconds. Reports, follows, and friend relationships remain stored.

Calls use browser WebRTC; each person must accept and enable their own microphone/camera. The other participants cannot activate those devices remotely. Room calls connect participants peer-to-peer and can require a mesh of connections; large unbounded rooms may be unreliable. Signaling records are kept only while needed for a call and deleted when the call ends; the cleanup command also removes signaling records older than 24 hours. Calls require HTTPS outside localhost. For connections across different networks, configure your own STUN/TURN services as a JSON list in `WEBRTC_ICE_SERVERS`; no third-party ICE service is enabled by default:

```sh
export WEBRTC_ICE_SERVERS='[{"urls":["stun:your-stun-host:3478"]},{"urls":["turn:your-turn-host:3478"],"username":"your-user","credential":"your-password"}]'
```

Keep TURN credentials in the deployment environment, not source control. The application temporarily stores WebRTC signaling messages in the database and polls them over authenticated HTTP.

## Project layout

```text
config/                  Django project settings and root URLs
chat/
  migrations/            Database schema changes
  static/chat/css/       Room, friends, status, profile, and account styles
  static/chat/js/        Room, friends, status, profile, and account behavior
  templates/chat/        Django page and component templates
  admin.py               Message, follow, profile, and story administration
  models.py              Message, room, follow, profile, and story models
  tests.py               Account, social, story, room, and API tests
  urls.py                Chat, account, and information page routes
  views.py               Room, account, information, and API views
manage.py                Django command-line entry point
requirements.txt         Python dependencies
```

HTML, CSS, and JavaScript are maintained separately. This project is a Django-rendered web app, not a React Native app.
gmail = funcation@gmail.com
password = 12345