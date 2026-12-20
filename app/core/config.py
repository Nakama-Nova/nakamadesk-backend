import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    APP_NAME: str = os.getenv("APP_NAME", "NakamaDesk")

    ENV: str = os.getenv("ENV", "dev")
    # ENV defaults to "dev", so running on Vercel also counts as production.
    IS_PROD: bool = ENV not in ("dev", "test") or bool(os.getenv("VERCEL"))

    DATABASE_URL: str = os.getenv("DATABASE_URL", "")
    DEV_DATABASE_URL: str = os.getenv("DEV_DATABASE_URL", "")
    TEST_DATABASE_URL: str = os.getenv("TEST_DATABASE_URL", "")

    # --- Public website API -------------------------------------------------
    # Where product photos / .glb models are stored on disk (served at /media).
    MEDIA_DIR: str = os.getenv("MEDIA_DIR", "media")
    # Pincodes we deliver to, comma separated. Empty = no restriction yet.
    DELIVERY_PINCODES: list = [
        v.strip() for v in os.getenv("DELIVERY_PINCODES", "").split(",") if v.strip()
    ]
    # E-way bill: states whose own limit differs from Rs 50,000, as "code:rupees" (GST state
    # codes; 27 Maharashtra, 33 Tamil Nadu).
    EWAY_STATE_LIMITS: dict = dict(
        pair.strip().split(":")
        for pair in os.getenv("EWAY_STATE_LIMITS", "27:100000,33:100000").split(",")
        if ":" in pair
    )
    # Storefront origins allowed to call the API from a browser (CORS).
    CORS_ORIGINS: list = [
        v.strip() for v in os.getenv("CORS_ORIGINS", "").split(",") if v.strip()
    ]
    # Phones reporting a GPS fix vaguer than this (metres) cannot mark attendance.
    GPS_MAX_ACCURACY_M: float = float(os.getenv("GPS_MAX_ACCURACY_M", "100"))
    # --- Email (sign-in codes and, later, order updates) ----------------------
    # Any SMTP server works (Amazon SES, Brevo, Resend...). Empty SMTP_HOST in
    # production makes "send me a code" answer 503 instead of dropping the email.
    SMTP_HOST: str = os.getenv("SMTP_HOST", "")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str = os.getenv("SMTP_USER", "")
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
    EMAIL_FROM: str = os.getenv("EMAIL_FROM") or "Vriksha Studios <no-reply@localhost>"
    # The logo shown at the top of HTML emails (this server's GET /public/logo.jpg).
    EMAIL_LOGO_URL: str = os.getenv(
        "EMAIL_LOGO_URL", "https://api.vrikshastudios.com/public/logo.jpg"
    )
    # Where a shopper's reply goes, if different from the sender (e.g. info@).
    EMAIL_REPLY_TO: str = os.getenv("EMAIL_REPLY_TO", "")
    # EMAIL_PROVIDER=ses sends through Amazon SES with the server's AWS role: no password to store,
    # but the sender's domain must be verified in SES. Empty = SMTP (above) when SMTP_HOST is set.
    EMAIL_PROVIDER: str = os.getenv("EMAIL_PROVIDER", "")
    SES_REGION: str = os.getenv("SES_REGION", "ap-southeast-2")
    # --- SMS (one-time codes to a shopper's phone) ------------------------------
    # SMS_PROVIDER=sns sends through Amazon SNS with the server's AWS role. Empty: in
    # development the message is only logged; in production the routes answer 503.
    SMS_PROVIDER: str = os.getenv("SMS_PROVIDER", "")
    SMS_AWS_REGION: str = os.getenv("SMS_AWS_REGION", "ap-southeast-2")
    # India (TRAI DLT): a registered header and the id of an approved template. The
    # text sent must match that template, so SMS_OTP_TEMPLATE is set to the same words.
    SMS_SENDER_ID: str = os.getenv("SMS_SENDER_ID", "")
    SMS_DLT_ENTITY_ID: str = os.getenv("SMS_DLT_ENTITY_ID", "")
    SMS_DLT_TEMPLATE_ID: str = os.getenv("SMS_DLT_TEMPLATE_ID", "")
    SMS_OTP_TEMPLATE: str = os.getenv("SMS_OTP_TEMPLATE") or (
        "Your Vriksha Studios verification code is {code}. "
        "It is valid for 10 minutes. Do not share it with anyone."
    )
    # Only numbers starting with one of these get a code. Stops anyone using the form to
    # make the shop pay for texts to expensive foreign numbers.
    SMS_ALLOWED_PREFIXES: list = [
        v.strip()
        for v in os.getenv("SMS_ALLOWED_PREFIXES", "+91").split(",")
        if v.strip()
    ]
    # Hard daily ceilings on codes sent to anyone (every account and number together). The
    # per-IP limit is per server instance and the per-account limits are beaten by making
    # new accounts, so these are what actually stop someone running up the SMS/email bill.
    SMS_DAILY_LIMIT: int = int(os.getenv("SMS_DAILY_LIMIT", "300"))
    CODE_EMAILS_DAILY_LIMIT: int = int(os.getenv("CODE_EMAILS_DAILY_LIMIT", "1000"))
    # "Continue with Google" for shoppers. The shop's OAuth *web client ID* (public,
    # not a secret; no client secret is needed). Defaulted here so every way of running
    # the server has it; set GOOGLE_CLIENT_ID to use another.
    GOOGLE_CLIENT_ID: str = (
        os.getenv("GOOGLE_CLIENT_ID", "").strip()
        or "371889987519-vvbbh58c2luh9om9v3nj2pq7adbkvv41.apps.googleusercontent.com"
    )
    # --- Newsletter (Brevo) ---------------------------------------------------
    # Double opt-in sign-up. The confirmation email goes through Brevo's transactional API,
    # and a confirmed address is added to the Brevo list the owner writes campaigns for.
    # Empty BREVO_API_KEY (or list id / sender): sign-up answers 503; in ENV=dev the
    # confirm link is only logged so it can be tried locally.
    BREVO_API_KEY: str = os.getenv("BREVO_API_KEY", "")
    # WhatsApp Cloud API: empty = WhatsApp notifications are skipped cleanly.
    WHATSAPP_TOKEN: str = os.getenv("WHATSAPP_TOKEN", "")
    WHATSAPP_PHONE_ID: str = os.getenv("WHATSAPP_PHONE_ID", "")
    WHATSAPP_API_URL: str = os.getenv(
        "WHATSAPP_API_URL", "https://graph.facebook.com/v21.0"
    )
    WHATSAPP_USE_TEMPLATES: bool = os.getenv(
        "WHATSAPP_USE_TEMPLATES", "false"
    ).strip().lower() in ("1", "true", "yes", "on")
    WHATSAPP_TEMPLATE_LANG: str = os.getenv("WHATSAPP_TEMPLATE_LANG", "en")
    WHATSAPP_TEMPLATE_ORDER_CONFIRMED: str = os.getenv(
        "WHATSAPP_TEMPLATE_ORDER_CONFIRMED", ""
    )
    WHATSAPP_TEMPLATE_PAYMENT: str = os.getenv("WHATSAPP_TEMPLATE_PAYMENT", "")
    WHATSAPP_TEMPLATE_READY: str = os.getenv("WHATSAPP_TEMPLATE_READY", "")
    BREVO_LIST_ID: int = int(os.getenv("BREVO_LIST_ID") or "0")
    BREVO_SENDER_EMAIL: str = os.getenv("BREVO_SENDER_EMAIL", "")  # a verified sender
    BREVO_SENDER_NAME: str = os.getenv("BREVO_SENDER_NAME") or "Vriksha Studios"
    # The storefront's public address (no trailing slash): the confirm and unsubscribe
    # links in the emails point at its /newsletter/confirm and /newsletter/unsubscribe.
    STOREFRONT_URL: str = os.getenv("STOREFRONT_URL", "").strip().rstrip("/")
    # Signs the confirm/unsubscribe links. Empty = the app's SECRET_KEY is used.
    NEWSLETTER_TOKEN_SECRET: str = os.getenv("NEWSLETTER_TOKEN_SECRET", "")
    # Shared secret Brevo must present when it calls POST /public/newsletter/brevo-webhook
    # (unsubscribes, hard bounces and spam complaints made inside Brevo). Empty = that
    # endpoint refuses every request (503).
    BREVO_WEBHOOK_SECRET: str = os.getenv("BREVO_WEBHOOK_SECRET", "").strip()
    # --- Order emails (Brevo) ------------------------------------------------
    # Order received / confirmed / payment received, sent to the address a shopper gave
    # at website checkout. Uses the same Brevo key, sender and STOREFRONT_URL as the
    # newsletter. Any of those empty = nothing is sent (recorded as skipped). Set to
    # false to stop all of them at once.
    ORDER_EMAILS_ENABLED: bool = os.getenv(
        "ORDER_EMAILS_ENABLED", "true"
    ).strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )
    # Where this API is reached from outside (shown to the owner as the webhook address).
    API_PUBLIC_URL: str = (
        os.getenv("API_PUBLIC_URL") or "https://api.vrikshastudios.com"
    ).rstrip("/")
    # --- Paying by cash or UPI (card and online keys are set in the desktop app) --
    # The shop's UPI id and the name it shows under; shoppers pay after staff confirm
    # the order by phone. Empty PAY_UPI_ID = no UPI link is shown.
    PAY_UPI_ID: str = os.getenv("PAY_UPI_ID", "")
    PAY_UPI_NAME: str = os.getenv("PAY_UPI_NAME") or "Vriksha Studios"
    PAY_PHONE: str = os.getenv("PAY_PHONE", "")  # the number shoppers are told to call
    # Max checkout/enquiry/track calls per IP per minute (in-process limiter).
    PUBLIC_RATE_LIMIT: int = int(os.getenv("PUBLIC_RATE_LIMIT", "20"))

    # --- Private object store (scans, STL/OBJ/G-code, part models) -----------
    # Any S3-compatible service: AWS S3, or Cloudflare R2 via S3_ENDPOINT_URL.
    # Empty S3_BUCKET = not configured (the presign endpoints answer 503).
    S3_BUCKET: str = os.getenv("S3_BUCKET", "")
    S3_ENDPOINT_URL: str = os.getenv("S3_ENDPOINT_URL", "")
    S3_REGION: str = os.getenv("S3_REGION", "auto")
    S3_ACCESS_KEY_ID: str = os.getenv("S3_ACCESS_KEY_ID", "")
    S3_SECRET_ACCESS_KEY: str = os.getenv("S3_SECRET_ACCESS_KEY", "")

    # --- Website cache -------------------------------------------------------
    # e.g. redis://redis:6379/0. Empty = no cache; everything is read from Postgres.
    REDIS_URL: str = os.getenv("REDIS_URL", "")

    # --- Mail to the owner -----------------------------------------------------
    # Instant alerts and the evening digest go here (notifications@ forwards to the owner).
    ALERT_EMAIL: str = os.getenv("ALERT_EMAIL") or "notifications@vrikshastudios.com"
    ALERTS_ENABLED: bool = os.getenv("ALERTS_ENABLED", "true").lower() == "true"

    # --- The ledger ------------------------------------------------------------
    # Post new and changed records into the accounts every few minutes by itself.
    FINANCE_AUTO_POST: bool = os.getenv("FINANCE_AUTO_POST", "true").lower() == "true"
    # Firebase service account (JSON, base64). Empty: no push, phones check by themselves.
    FCM_SERVICE_ACCOUNT: str = os.getenv("FCM_SERVICE_ACCOUNT") or ""

    # --- AI assistant (the chat box in the apps) ------------------------------
    # Answers staff questions by reading the same API the apps use, with the asker's own
    # login, so it can show nothing their role could not already open. Empty
    # ANTHROPIC_API_KEY = not set up: /assistant/chat answers 503.
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "").strip()
    ASSISTANT_MODEL: str = os.getenv("ASSISTANT_MODEL") or "claude-haiku-5-5"
    ASSISTANT_MAX_TOKENS: int = int(os.getenv("ASSISTANT_MAX_TOKENS") or "1024")
    # Chat messages per person per minute (each one can cost several model calls).
    ASSISTANT_RATE_LIMIT: int = int(os.getenv("ASSISTANT_RATE_LIMIT") or "10")

    # --- Desktop app updates ------------------------------------------------
    # The installers are GitHub Releases. While the repos are public no token is needed
    # (GitHub is asked anonymously, 60 questions an hour). A fine-grained token with
    # read-only "Contents" access is only for a private repo or a higher limit.
    # Shift times are wall-clock times at the workshop; check-ins are stored in UTC.
    # India has no daylight saving, so a fixed offset (minutes east of UTC) is enough.
    BUSINESS_UTC_OFFSET_MINUTES: int = int(
        os.getenv("BUSINESS_UTC_OFFSET_MINUTES", "330")
    )
    GITHUB_RELEASES_REPO: str = os.getenv(
        "GITHUB_RELEASES_REPO", "Nakama-Nova/nakama-desktop"
    )
    GITHUB_RELEASES_TOKEN: str = os.getenv("GITHUB_RELEASES_TOKEN", "")
    # the phone app's releases (an .apk and its .sha256 attached to a v1.2.3 release)
    GITHUB_MOBILE_RELEASES_REPO: str = os.getenv(
        "GITHUB_MOBILE_RELEASES_REPO", "Nakama-Nova/vriksha-mobile"
    )

    if not DATABASE_URL:
        if ENV == "test":
            DATABASE_URL = os.getenv(
                "TEST_DATABASE_URL",
                "postgresql://postgres:postgres@localhost:5432/furnbiz_test",
            )
        else:
            DATABASE_URL = os.getenv(
                "DEV_DATABASE_URL",
                "postgresql://postgres:postgres@localhost:5432/furnbiz_dev",
            )


settings = Settings()
