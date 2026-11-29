"""
Django settings for MagicWand project.
This is the main Django project that integrates all MagicWand functionality.
"""

import os
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit
from decouple import config, Csv

from enquiries.constants import MAX_AUTO_FOLLOWUPS


def _load_env_from_secret_manager() -> None:
    """Populate environment variables from Google Secret Manager when running in GCP."""

    settings_name = os.getenv("SETTINGS_NAME")
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")

    if not settings_name or not project_id:
        return

    marker = f"{project_id}:{settings_name}"
    if os.environ.get("MAGICWAND_SECRET_LOADED") == marker:
        return

    try:
        from google.cloud import secretmanager  # type: ignore
    except Exception:
        # Library missing locally; assume env vars provided through other means.
        return

    version = os.getenv("SETTINGS_VERSION", "latest")
    resource_name = f"projects/{project_id}/secrets/{settings_name}/versions/{version}"

    try:
        client = secretmanager.SecretManagerServiceClient()
        response = client.access_secret_version(name=resource_name)
    except Exception as exc:  # pragma: no cover - defensive against GCP runtime failures
        print(f"⚠️  Failed to load Secret Manager settings '{resource_name}': {exc}")
        return

    payload = response.payload.data.decode("utf-8")
    allow_overwrite = os.getenv("ALLOW_SECRET_OVERWRITE", "false").lower() in {"1", "true", "yes"}

    for raw_line in payload.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator:
            continue
        if allow_overwrite or key not in os.environ:
            os.environ[key] = value

    os.environ["MAGICWAND_SECRET_LOADED"] = marker


_load_env_from_secret_manager()

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = config('SECRET_KEY', default='django-insecure-change-me-in-production')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = config('DEBUG', default=False, cast=bool)

# Emergency lockout switch. The requested env key is lower-case
# `contract_enabled`; the upper-case variant is accepted for deploy systems that
# normalize env names.
CONTRACT_ENABLED = config(
    "contract_enabled",
    default=config("CONTRACT_ENABLED", default=False, cast=bool),
    cast=bool,
)

# Internal service authentication. The warmup endpoint reuses the existing
# service auth token unless a dedicated deploy warmup token is provided.
AUTH_BYPASS_TOKEN = config("AUTH_BYPASS_TOKEN", default="")
AUTH_BYPASS_HEADER = config("AUTH_BYPASS_HEADER", default="X-Service-Auth")
INTERNAL_WARMUP_TOKEN = config("INTERNAL_WARMUP_TOKEN", default=AUTH_BYPASS_TOKEN)
INTERNAL_WARMUP_HEADER = config("INTERNAL_WARMUP_HEADER", default=AUTH_BYPASS_HEADER)

# Allowed hosts
ALLOWED_HOSTS = config(
    'ALLOWED_HOSTS',
    default='.run.app,.appspot.com,magicalwand.in,www.magicalwand.in,localhost,127.0.0.1',
    cast=Csv()
)

if DEBUG and config('MAGICWAND_DEV_ALLOW_ALL_HOSTS', default=False, cast=bool):
    ALLOWED_HOSTS = ['*']

# Comma-separated emails that should always have admin access (auto-promoted on login).
_super_admin_emails = config('SUPER_ADMIN_EMAILS', default='', cast=Csv())
SUPER_ADMIN_EMAILS = {
    (email or '').strip().lower()
    for email in (_super_admin_emails or [])
    if (email or '').strip()
}

# CSRF trusted origins
_DEFAULT_CSRF = 'https://magicalwand.in,https://www.magicalwand.in'
CSRF_TRUSTED_ORIGINS = list(config('CSRF_TRUSTED_ORIGINS', default=_DEFAULT_CSRF, cast=Csv()))

# Ensure Django knows the original request scheme/host when behind Cloud Run's proxy
USE_X_FORWARDED_HOST = True
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Application definition
DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
]

THIRD_PARTY_APPS = [
    'corsheaders',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
]

LOCAL_APPS = [
    'dashboard',  # Gmail dashboard functionality
    'enquiries',  # Enquiry management shell
    'marketing',  # Lost enquiries (Rejected / No response) and win-back
    'kyc',  # Customer master: customer codes and contacts by team
    'quotations',  # Quotation and feasibility reports: versions, approval and the PDF to send
    'compounding',  # Compounding production plan board
    'discussion',  # Discussion forum
    'docscanner',  # Phone camera document scanning + AI extraction
    'push_notifications',  # Native Android push notification tokens
    'gasket_counter',  # Native Android camera gasket counting
    'mrp',  # Native MRP layer for factory planning, integrations, and AI
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'magicwand.middleware.CanonicalHostMiddleware',
    'magicwand.middleware.ContractExpiredMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'magicwand.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'magicwand.context_processors.service_access',
            ],
        },
    },
]

WSGI_APPLICATION = 'magicwand.wsgi.application'

# Disable APPEND_SLASH to prevent redirect loops when served behind reverse proxies
APPEND_SLASH = False

# Session configuration for localhost development
SESSION_COOKIE_DOMAIN = None  # Allow cookies on localhost
SESSION_COOKIE_SECURE = False  # Allow cookies over HTTP in development
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_AGE = 1209600  # 2 weeks
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_NAME = 'magicwand_sessionid'  # Custom name for clarity

# CSRF settings for localhost development
CSRF_COOKIE_DOMAIN = None
CSRF_COOKIE_SECURE = False
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = 'Lax'

# Service portals (optional)
CAD_PORTAL_URL = config('CAD_PORTAL_URL', default='http://localhost:8000/cad/')
ENQUIRY_PORTAL_URL = config('ENQUIRY_PORTAL_URL', default='http://localhost:8405/docs')
ACCOUNTS_PORTAL_URL = config('ACCOUNTS_PORTAL_URL', default='')
ACCOUNTS_PROXY_TIMEOUT = config('ACCOUNTS_PROXY_TIMEOUT', default=120, cast=int)
IOT_PORTAL_URL = config('IOT_PORTAL_URL', default='')
IOT_PROXY_TIMEOUT = config('IOT_PROXY_TIMEOUT', default=20, cast=int)
IOT_SERVICE_TOKEN = config('IOT_SERVICE_TOKEN', default='')
IOT_MACHINE_ID_DEFAULT = config('IOT_MACHINE_ID_DEFAULT', default='mixing-mill-2')
IOT_MACHINE_ID_SOURCE = config('IOT_MACHINE_ID_SOURCE', default='extrusion-mill-1')
IOT_DASHBOARD_TIME_ZONE = config('IOT_DASHBOARD_TIME_ZONE', default='Asia/Kolkata')
GASKET_COUNTER_TOKEN = config('GASKET_COUNTER_TOKEN', default=IOT_SERVICE_TOKEN)
KANBAN_PORTAL_URL = config('KANBAN_PORTAL_URL', default='')
SETTINGS_PORTAL_URL = config('SETTINGS_PORTAL_URL', default='')

DISCUSSION_UPLOADS_LOCAL_DIR = config('DISCUSSION_UPLOADS_LOCAL_DIR', default='discussion-uploads')
DISCUSSION_UPLOADS_BUCKET = config('DISCUSSION_UPLOADS_BUCKET', default='')
DISCUSSION_UPLOADS_PREFIX = config('DISCUSSION_UPLOADS_PREFIX', default='discussion/uploads')

DESKERA_MRP_BASE_URL = config('DESKERA_MRP_BASE_URL', default='')
DESKERA_MRP_API_KEY = config('DESKERA_MRP_API_KEY', default='')
DESKERA_MRP_TENANT = config('DESKERA_MRP_TENANT', default='')
DESKERA_MRP_KANBAN_PATH = config('DESKERA_MRP_KANBAN_PATH', default='/mrp/api/v1/kanban-board')
DESKERA_MRP_BOARD_ID = config('DESKERA_MRP_BOARD_ID', default='')
DESKERA_MRP_TIMEOUT = config('DESKERA_MRP_TIMEOUT', default=15, cast=int)
DESKERA_MRP_UI_TIMEOUT = config('DESKERA_MRP_UI_TIMEOUT', default=15, cast=int)
DESKERA_PORTAL_BASE_URL = config('DESKERA_PORTAL_BASE_URL', default=DESKERA_MRP_BASE_URL)
DESKERA_WORKORDER_PATH = config('DESKERA_WORKORDER_PATH', default='/v1/mrp/workorder/search')
DESKERA_WORKSTATION_PATH = config('DESKERA_WORKSTATION_PATH', default='/v1/mrp/work-stations/search')
DESKERA_JOBCARD_PATH = config('DESKERA_JOBCARD_PATH', default='/v1/mrp/jobcard/search')
DESKERA_WORKORDER_COMPOUND_CODE_FIELDS = config('DESKERA_WORKORDER_COMPOUND_CODE_FIELDS', default='')

# Deskera pagination defaults (used by MagicWand list views + chat endpoints).
DESKERA_WORKORDER_PAGE_SIZE = config('DESKERA_WORKORDER_PAGE_SIZE', default=100, cast=int)
DESKERA_WORKORDER_MAX_PAGES = config('DESKERA_WORKORDER_MAX_PAGES', default=10, cast=int)
DESKERA_WORKSTATION_PAGE_SIZE = config('DESKERA_WORKSTATION_PAGE_SIZE', default=100, cast=int)
DESKERA_WORKSTATION_MAX_PAGES = config('DESKERA_WORKSTATION_MAX_PAGES', default=10, cast=int)
DESKERA_JOBCARD_PAGE_SIZE = config('DESKERA_JOBCARD_PAGE_SIZE', default=100, cast=int)
DESKERA_JOBCARD_MAX_PAGES = config('DESKERA_JOBCARD_MAX_PAGES', default=10, cast=int)

# Safety cap for pagination loops when "fetch all" is enabled.
DESKERA_PAGINATION_HARD_MAX_PAGES = config('DESKERA_PAGINATION_HARD_MAX_PAGES', default=250, cast=int)

# UI + copilot tuning
DESKERA_WORKORDER_UI_PAGE_SIZE = config('DESKERA_WORKORDER_UI_PAGE_SIZE', default=50, cast=int)
DESKERA_WORKORDER_SNAPSHOT_TTL_SECONDS = config('DESKERA_WORKORDER_SNAPSHOT_TTL_SECONDS', default=900, cast=int)
DESKERA_JOBCARD_UI_PAGE_SIZE = config('DESKERA_JOBCARD_UI_PAGE_SIZE', default=50, cast=int)
DESKERA_JOBCARD_SNAPSHOT_TTL_SECONDS = config('DESKERA_JOBCARD_SNAPSHOT_TTL_SECONDS', default=900, cast=int)
DESKERA_PERSISTENT_SNAPSHOT_CACHE_ENABLED = config('DESKERA_PERSISTENT_SNAPSHOT_CACHE_ENABLED', default=True, cast=bool)
DESKERA_PERSISTENT_SNAPSHOT_RETENTION_SECONDS = config('DESKERA_PERSISTENT_SNAPSHOT_RETENTION_SECONDS', default=86400, cast=int)
DESKERA_LAST_GOOD_SNAPSHOT_RETENTION_SECONDS = config(
    'DESKERA_LAST_GOOD_SNAPSHOT_RETENTION_SECONDS',
    default=2592000,
    cast=int,
)

# Gemini AI
GEMINI_API_KEY = config('GEMINI_API_KEY', default='')
GEMINI_MODEL = config('GEMINI_MODEL', default='gemini-2.5-flash')
AI_REPLY_ALLOW_STUB = config('AI_REPLY_ALLOW_STUB', default=DEBUG, cast=bool)
AI_REPLY_STUB_SIGNATURE = config('AI_REPLY_STUB_SIGNATURE', default="Thanks,\nMagicWand Team")

# Enquiry follow-up emails
FOLLOW_UP_CONTACT_PHONE = config('FOLLOW_UP_CONTACT_PHONE', default='')  # shown under the signature
FOLLOW_UP_MAX_COUNT = config('FOLLOW_UP_MAX_COUNT', default=MAX_AUTO_FOLLOWUPS, cast=int)  # stop after this many sent
FOLLOW_UP_DEFAULT_GAP_DAYS = config('FOLLOW_UP_DEFAULT_GAP_DAYS', default=2, cast=int)
# Addresses prefilled in CC on every follow-up (comma-separated), e.g. customerservice@avigiri.com.
FOLLOW_UP_DEFAULT_CC = config('FOLLOW_UP_DEFAULT_CC', default='')

# Stage 2: automatic follow-ups, run once an hour by App Engine cron (cron.yaml, enquiries/scheduler.py)
FOLLOW_UP_AUTO_ENABLED = config('FOLLOW_UP_AUTO_ENABLED', default=False, cast=bool)  # master on/off switch
FOLLOW_UP_AUTO_DRY_RUN = config('FOLLOW_UP_AUTO_DRY_RUN', default=True, cast=bool)  # log only, send nothing
FOLLOW_UP_AUTO_SENDER = config('FOLLOW_UP_AUTO_SENDER', default='')  # username whose Gmail sends (enquiries)
# Username whose Gmail sends the Marketing follow-ups. Empty = the same as FOLLOW_UP_AUTO_SENDER.
MARKETING_FOLLOW_UP_SENDER = config('MARKETING_FOLLOW_UP_SENDER', default='')
# Days to wait after the quotation / PI (or rejection) email and after each follow-up; the last value
# repeats (no more after FOLLOW_UP_MAX_COUNT).
FOLLOW_UP_AUTO_GAP_DAYS = [
    int(x) for x in config('FOLLOW_UP_AUTO_GAP_DAYS', default='2').split(',') if x.strip()
]
FOLLOW_UP_CLOSE_AFTER_DAYS = config('FOLLOW_UP_CLOSE_AFTER_DAYS', default=2, cast=int)  # close this long after the last follow-up (0 = off)
# CC on every follow-up and closing email (automatic and manual), comma separated. Duplicates and the
# address in To are always dropped.
ENQUIRY_FOLLOW_UP_CC = config('ENQUIRY_FOLLOW_UP_CC',
                              default='customerservice@avigiri.com,rabin@avigiri.com,apai@avigiri.com')
MARKETING_FOLLOW_UP_CC = config('MARKETING_FOLLOW_UP_CC',
                                default='kumar@avigiri.com,manju@avigiri.com,apai@avigiri.com')

# Quotations: the CRO emails approved quotations from the shared customer mailbox (quotations/mailer.py).
# GMAIL_API sends with the portal Google sign-in of the QUOTATION_MAILBOX_ADDRESS user (no password stored).
# SMTP and MS_GRAPH are reserved for later and refuse to send until implemented.
QUOTATION_MAIL_PROVIDER = config('QUOTATION_MAIL_PROVIDER', default='GMAIL_API')
QUOTATION_MAILBOX_ADDRESS = config('QUOTATION_MAILBOX_ADDRESS', default='customerservice@avigiri.com')
QUOTATION_MAILBOX_NAME = config('QUOTATION_MAILBOX_NAME', default='AVIGIRI Customer Service')
QUOTATION_VALIDITY_DAYS = config('QUOTATION_VALIDITY_DAYS', default=30, cast=int)  # shown in the email body
QUOTATION_MAX_PDF_MB = config('QUOTATION_MAX_PDF_MB', default=10, cast=int)
# When management approves a version, the CRO / Customer Service are told it is ready to send (quotations/notify.py):
# users given the CRO section, and the members of these KYC departments (comma separated). In the app always;
# by email too when QUOTATION_READY_NOTIFY_EMAIL is on.
QUOTATION_READY_NOTIFY_DEPARTMENTS = config('QUOTATION_READY_NOTIFY_DEPARTMENTS', default='Sales')
QUOTATION_READY_NOTIFY_EMAIL = config('QUOTATION_READY_NOTIFY_EMAIL', default=False, cast=bool)
# A No-response lead's Marketing Follow-up 1 goes this many days after the enquiry's closing email
# (0 = the next hourly run), so the customer never gets two emails the same day. Rejected leads: next run.
MARKETING_NO_RESPONSE_FIRST_DELAY_DAYS = config('MARKETING_NO_RESPONSE_FIRST_DELAY_DAYS', default=2, cast=int)
# Safety: at most this many automatic emails per hourly run (the rest go on the next runs), never two emails
# to the same customer within FOLLOW_UP_MIN_GAP_HOURS across both portals, and a failed Gmail send is retried
# on the next runs up to FOLLOW_UP_SEND_RETRIES times before it is logged as an error.
FOLLOW_UP_SEND_CAP_PER_RUN = config('FOLLOW_UP_SEND_CAP_PER_RUN', default=20, cast=int)
FOLLOW_UP_MIN_GAP_HOURS = config('FOLLOW_UP_MIN_GAP_HOURS', default=24, cast=int)
FOLLOW_UP_SEND_RETRIES = config('FOLLOW_UP_SEND_RETRIES', default=3, cast=int)
# Deprecated and ignored (kept readable so old .env / app.yaml files still load): FOLLOW_UP_ACK_WITHIN_DAYS
# (there is no acknowledgement email) and MARKETING_WAIT_DAYS (Marketing leads are Ready at once).
FOLLOW_UP_ACK_WITHIN_DAYS = config('FOLLOW_UP_ACK_WITHIN_DAYS', default='')
MARKETING_WAIT_DAYS = config('MARKETING_WAIT_DAYS', default='')
# Sections hidden from the sidebar and the home page for everyone (comma-separated module slugs, see
# magicwand/access.py). They are only hidden: their pages still open from a direct link or bookmark.
# Hidden by default: the sections the live site barely used from 17 Oct to 16 Nov 2026 (under 10 page
# views each), except Gmail AI, Compounding (Operations) and Design Match, which stay visible. Set MAGICWAND_HIDDEN_SERVICES to an empty value to show every section again.
MAGICWAND_HIDDEN_SERVICES = {
    slug.strip() for slug in config(
        'MAGICWAND_HIDDEN_SERVICES',
        default='discussion,document_scanner,gasket_counter,mrp,deskera,accounts',
    ).split(',') if slug.strip()
}
# KYC verification emails. Test mode is on by default: nothing is sent until this is set to False.
KYC_VERIFICATION_DRY_RUN = config('KYC_VERIFICATION_DRY_RUN', default=True, cast=bool)
KYC_VERIFICATION_LINK_DAYS = config('KYC_VERIFICATION_LINK_DAYS', default=30, cast=int)  # how long the link works
# KYC by shareable link (kyc/link_requests.py). Test mode is on by default: emails are recorded, not sent.
KYC_LINK_DRY_RUN = config('KYC_LINK_DRY_RUN', default=True, cast=bool)
KYC_LINK_EXPIRY_HOURS = config('KYC_LINK_EXPIRY_HOURS', default=72, cast=int)  # how long each link works
KYC_LINK_REMINDER_HOURS = config('KYC_LINK_REMINDER_HOURS', default=48, cast=int)  # reminder if not submitted
# Where customer links point, e.g. https://portal.avigiri.com (no trailing slash). Empty: the address the staff
# member is using when they send the link.
KYC_LINK_BASE_URL = config('KYC_LINK_BASE_URL', default='').rstrip('/')# Username whose Gmail sends the emails nobody clicked a button for (OTP, reminders, submitted notices).
KYC_LINK_SENDER = config('KYC_LINK_SENDER', default=FOLLOW_UP_AUTO_SENDER)
# Fernet key(s) for PAN and bank account numbers; comma-separated, the first one encrypts (rotation).
# Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
KYC_FIELD_ENCRYPTION_KEYS = config('KYC_FIELD_ENCRYPTION_KEYS', default='')
# Uploaded KYC documents: a private GCS bucket when set, otherwise a local folder that is not served.
KYC_PRIVATE_BUCKET = config('KYC_PRIVATE_BUCKET', default='')
KYC_PRIVATE_DIR = config('KYC_PRIVATE_DIR', default=str(BASE_DIR / 'private' / 'kyc'))
KYC_UPLOAD_MAX_BYTES = config('KYC_UPLOAD_MAX_BYTES', default=5 * 1024 * 1024, cast=int)
# Follow-ups of an enquiry linked to a KYC customer copy that customer's team (Accounts for payment
# reminders, Sales otherwise). After this many follow-ups with no reply, the next ones also copy the
# customer's Top management contacts. 0 turns the escalation off.
KYC_ESCALATE_AFTER_REMINDERS = config('KYC_ESCALATE_AFTER_REMINDERS', default=2, cast=int)
# Marketing portal: there is no waiting period. A lead is Ready the moment the enquiry is rejected (or gets no
# response); its Follow-up 1 goes automatically (see MARKETING_NO_RESPONSE_FIRST_DELAY_DAYS).
# Working days promised for a revised quote in Marketing Follow-up 2 ("within {x} working days"); empty leaves
# that sentence out.
MARKETING_REVISED_QUOTE_DAYS = config('MARKETING_REVISED_QUOTE_DAYS', default='')
# Site address used in the share links that follow-ups generate when none exists (no trailing slash), e.g.
# https://portal.avigiri.com. Empty: the address of the links already sent, then KYC_LINK_BASE_URL.
ENQUIRY_SHARE_BASE_URL = config('ENQUIRY_SHARE_BASE_URL', default='').rstrip('/')
# Marketing campaign emails. Test mode is on by default: nothing is sent until this is set to False.
MARKETING_CAMPAIGN_DRY_RUN = config('MARKETING_CAMPAIGN_DRY_RUN', default=True, cast=bool)
MARKETING_CAMPAIGN_MAX_RECIPIENTS = config('MARKETING_CAMPAIGN_MAX_RECIPIENTS', default=50, cast=int)
# Do not email the same address again within this many days of an earlier campaign email.
MARKETING_CAMPAIGN_GAP_DAYS = config('MARKETING_CAMPAIGN_GAP_DAYS', default=30, cast=int)
# Scheduled reply checks look at campaigns sent in the last this many days.
MARKETING_REPLY_CHECK_DAYS = config('MARKETING_REPLY_CHECK_DAYS', default=60, cast=int)
# On Revive, also email the chosen salesperson (from the reviver's Gmail) besides the phone notification.
MARKETING_REVIVE_NOTIFY_EMAIL = config('MARKETING_REVIVE_NOTIFY_EMAIL', default=True, cast=bool)
# Rejected enquiries: Marketing follows up automatically in the enquiry's email thread (uses the same
# FOLLOW_UP_AUTO_ENABLED / FOLLOW_UP_AUTO_DRY_RUN switches and FOLLOW_UP_AUTO_GAP_DAYS), then sends a closing email.
MARKETING_AUTO_FOLLOW_UP = config('MARKETING_AUTO_FOLLOW_UP', default=True, cast=bool)
MARKETING_FOLLOW_UP_COUNT = config('MARKETING_FOLLOW_UP_COUNT', default=4, cast=int)  # before the closing email

# Material Test Certificate (MTC) generation (DOCX templates)
MTC_TEMPLATES_BUCKET = config('MTC_TEMPLATES_BUCKET', default='')
MTC_TEMPLATES_PREFIX = config('MTC_TEMPLATES_PREFIX', default='')
MTC_TEMPLATE_INDEX_OBJECT = config('MTC_TEMPLATE_INDEX_OBJECT', default='')
MTC_DEFAULT_TEMPLATE_OBJECT = config('MTC_DEFAULT_TEMPLATE_OBJECT', default='')
MTC_TEMPLATE_CACHE_TTL_SECONDS = config('MTC_TEMPLATE_CACHE_TTL_SECONDS', default=3600, cast=int)
MTC_TEMPLATES_LOCAL_DIR = config('MTC_TEMPLATES_LOCAL_DIR', default='')

CAD_API_ROOT = config('CAD_API_ROOT', default='http://localhost:8300')
CAD_API_TIMEOUT = config('CAD_API_TIMEOUT', default=20, cast=int)
ENQUIRY_API_ROOT = config('ENQUIRY_API_ROOT', default='http://localhost:8405')
ENQUIRY_API_TIMEOUT = config('ENQUIRY_API_TIMEOUT', default=20, cast=int)
ENQUIRY_SERVICE_TOKEN = config('ENQUIRY_SERVICE_TOKEN', default='')
ENQUIRY_SERVICE_AUTH_HEADER = config('ENQUIRY_SERVICE_AUTH_HEADER', default='X-Service-Auth')

# Frontend configuration
MAGICWAND_FRONTEND_URL = config('MAGICWAND_FRONTEND_URL', default='http://localhost:8000/')
if not MAGICWAND_FRONTEND_URL.endswith('/'):
    MAGICWAND_FRONTEND_URL = f"{MAGICWAND_FRONTEND_URL}/"

_FRONTEND_PARTS = urlsplit(MAGICWAND_FRONTEND_URL)
MAGICWAND_FRONTEND_ORIGIN = f"{_FRONTEND_PARTS.scheme}://{_FRONTEND_PARTS.netloc}"

if DEBUG and _FRONTEND_PARTS.hostname in {'localhost', '127.0.0.1'}:
    local_origins = {
        'http://localhost:8000',
        'http://127.0.0.1:8000',
        'http://localhost:3000',
        'http://127.0.0.1:3000',
    }
    for origin in local_origins:
        if origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(origin)

# CORS settings for frontend-backend communication
CORS_ALLOWED_ORIGINS = [MAGICWAND_FRONTEND_ORIGIN]

if _FRONTEND_PARTS.hostname in {'localhost', '127.0.0.1'}:
    fallback_host = '127.0.0.1' if _FRONTEND_PARTS.hostname == 'localhost' else 'localhost'
    fallback_origin = f"{_FRONTEND_PARTS.scheme}://{fallback_host}:{_FRONTEND_PARTS.port or 3000}"
    if fallback_origin not in CORS_ALLOWED_ORIGINS:
        CORS_ALLOWED_ORIGINS.append(fallback_origin)

CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
]

# Database
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Internationalization
LANGUAGE_CODE = 'en-us'
# Times are stored in UTC (USE_TZ) but shown in Indian time everywhere: templates' |date, localtime(), localdate().
TIME_ZONE = config('TIME_ZONE', default='Asia/Kolkata')
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
]

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Design library storage (optional GCS backing for production).
DESIGN_LIBRARY_GCS_BUCKET = os.getenv("DESIGN_LIBRARY_GCS_BUCKET", "").strip()
DESIGN_LIBRARY_GCS_PREFIX = os.getenv("DESIGN_LIBRARY_GCS_PREFIX", "design-library").strip().strip("/")

# Document scanner upload storage. In production, an empty bucket setting falls
# back to the App Engine default bucket.
DOCSCANNER_UPLOADS_BUCKET = os.getenv("DOCSCANNER_UPLOADS_BUCKET", "").strip()
DOCSCANNER_UPLOADS_PREFIX = os.getenv("DOCSCANNER_UPLOADS_PREFIX", "document-scans").strip().strip("/")

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# WhiteNoise configuration for static files
DEPLOY_ENV = os.getenv("DEPLOY_ENV", "").lower()
if DEBUG or DEPLOY_ENV == "local":
    STATICFILES_STORAGE = "django.contrib.staticfiles.storage.StaticFilesStorage"
else:
    STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# Google OAuth2 Configuration
# Accept legacy GOOGLE_OAUTH_* names for backwards compatibility.
GOOGLE_OAUTH2_CLIENT_ID = config('GOOGLE_OAUTH2_CLIENT_ID', default=config('GOOGLE_OAUTH_CLIENT_ID', default=''))
GOOGLE_OAUTH2_CLIENT_SECRET = config('GOOGLE_OAUTH2_CLIENT_SECRET', default=config('GOOGLE_OAUTH_CLIENT_SECRET', default=''))

# Gmail API configuration
GMAIL_API_SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',
    'https://www.googleapis.com/auth/gmail.send',
]
GMAIL_API_SERVICE_NAME = 'gmail'
GMAIL_API_VERSION = 'v1'
DASHBOARD_MAX_EMAIL_RESULTS = config('DASHBOARD_MAX_EMAIL_RESULTS', default=2000, cast=int)
GMAIL_INCLUDE_READ_DEFAULT = config('GMAIL_INCLUDE_READ_DEFAULT', default=False, cast=bool)
GMAIL_ONLY_PRIMARY_DEFAULT = config('GMAIL_ONLY_PRIMARY_DEFAULT', default=True, cast=bool)
DASHBOARD_INITIAL_BATCH = config('DASHBOARD_INITIAL_BATCH', default=50, cast=int)
GMAIL_PUBSUB_TOPIC = config('GMAIL_PUBSUB_TOPIC', default='')
GMAIL_PUBSUB_VERIFICATION_TOKEN = config('GMAIL_PUBSUB_VERIFICATION_TOKEN', default='')

# Django Allauth Configuration
AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

SITE_ID = 1

ACCOUNT_EMAIL_VERIFICATION = 'none'
ACCOUNT_EMAIL_REQUIRED = True
ACCOUNT_USERNAME_REQUIRED = False
ACCOUNT_AUTHENTICATION_METHOD = 'email'
ACCOUNT_UNIQUE_EMAIL = True

# Social account settings
SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'SCOPE': [
            'profile',
            'email',
            'https://www.googleapis.com/auth/gmail.readonly',
            'https://www.googleapis.com/auth/gmail.send',
            'https://www.googleapis.com/auth/spreadsheets',
            'https://www.googleapis.com/auth/drive.file',
        ],
        'AUTH_PARAMS': {
            'access_type': 'offline',
            'prompt': 'consent',  # Force consent screen to always get refresh token
        },
        'OAUTH_PKCE_ENABLED': True,
        'FETCH_USERINFO': True,
    }
}

# Allow login on GET requests for OAuth
SOCIALACCOUNT_LOGIN_ON_GET = True

# Store OAuth tokens
SOCIALACCOUNT_STORE_TOKENS = True

# Auto signup and email verification
SOCIALACCOUNT_AUTO_SIGNUP = True
SOCIALACCOUNT_EMAIL_VERIFICATION = 'none'
SOCIALACCOUNT_EMAIL_REQUIRED = True
SOCIALACCOUNT_QUERY_EMAIL = True

# Login/Logout URLs
LOGIN_URL = '/accounts/google/login/'
LOGIN_REDIRECT_URL = '/api/gmail/magicwand/complete/'  # Redirect to our endpoint first
LOGOUT_REDIRECT_URL = f"{MAGICWAND_FRONTEND_ORIGIN}/?logout=1"

# Custom adapters for OAuth flow and token storage
ACCOUNT_ADAPTER = 'dashboard.adapters.NoNextRedirectAdapter'
SOCIALACCOUNT_ADAPTER = 'dashboard.adapters.CustomSocialAccountAdapter'

# Logging

def _resolve_log_dir() -> Optional[Path]:
    """Pick the first writable log directory, falling back to /tmp."""

    candidate_dirs = []

    # Allow deployments to override the log location explicitly.
    env_dir = config('DJANGO_LOG_DIR', default='')
    if env_dir:
        candidate_dirs.append(Path(env_dir))

    candidate_dirs.extend(
        [
            BASE_DIR / 'logs',
            Path('/tmp/magicwand/logs'),
            Path('/tmp/magicwand-logs'),
        ]
    )

    for path in candidate_dirs:
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        return path

    return None


LOG_DIR = _resolve_log_dir()

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'level': 'DEBUG',
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'dashboard': {
            'handlers': ['console'],
            'level': 'DEBUG',
            'propagate': False,
        },
        'allauth': {
            'handlers': ['console'],
            'level': 'DEBUG',
            'propagate': False,
        },
        'allauth.socialaccount': {
            'handlers': ['console'],
            'level': 'DEBUG',
            'propagate': False,
        },
        'allauth.account': {
            'handlers': ['console'],
            'level': 'DEBUG',
            'propagate': False,
        },
    },
}

if LOG_DIR is not None:
    file_handler_name = 'file'
    LOGGING['handlers'][file_handler_name] = {
        'level': 'DEBUG',
        'class': 'logging.FileHandler',
        'filename': LOG_DIR / 'django.log',
        'formatter': 'verbose',
    }

    LOGGING['root']['handlers'].append(file_handler_name)

    for logger_config in LOGGING['loggers'].values():
        logger_config['handlers'].append(file_handler_name)

# Encryption key for token storage
ENCRYPTION_KEY = config('ENCRYPTION_KEY', default='your-encryption-key-here')

# Firebase Cloud Messaging. Set FIREBASE_PROJECT_ID and either
# FIREBASE_SERVICE_ACCOUNT_JSON or FIREBASE_SERVICE_ACCOUNT_FILE to enable sends.
FIREBASE_PROJECT_ID = config('FIREBASE_PROJECT_ID', default='')
FIREBASE_SERVICE_ACCOUNT_JSON = config('FIREBASE_SERVICE_ACCOUNT_JSON', default='')
FIREBASE_SERVICE_ACCOUNT_FILE = config('FIREBASE_SERVICE_ACCOUNT_FILE', default='')

# Frontend URL for redirects is defined above with MAGICWAND_FRONTEND_URL/MAGICWAND_FRONTEND_ORIGIN
