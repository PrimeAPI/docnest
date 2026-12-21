"""Django settings for DocNest.

All configuration comes from environment variables (see `deploy/.env.example`).
Secrets are read from files via `*_FILE` variables (Docker secrets).
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from urllib.parse import urlparse

from docnest import instance_key
from docnest.config import ConfigError, env, env_bool, env_int, is_dev, secret

BASE_DIR = Path(__file__).resolve().parent.parent
TESTING = "pytest" in sys.modules or env_bool("DOCNEST_TESTING", default=False)
DEV = is_dev() or TESTING

# --- Core -------------------------------------------------------------------

DEBUG = DEV and env_bool("DOCNEST_DEBUG", default=False)

SECRET_KEY = secret("DOCNEST_SECRET_KEY", required=not DEV, min_length=50) or (
    "insecure-dev-only-secret-key-do-not-use-in-production-0123456789"
)

BASE_URL = (env("DOCNEST_BASE_URL") or ("http://localhost:8000" if DEV else "")).rstrip("/")
if not BASE_URL:
    raise ConfigError("DOCNEST_BASE_URL is required (e.g. https://docs.example.com)")
_parsed_base = urlparse(BASE_URL)
if _parsed_base.scheme not in {"http", "https"} or not _parsed_base.hostname:
    raise ConfigError("DOCNEST_BASE_URL must be an absolute http(s) URL")
if _parsed_base.scheme != "https" and _parsed_base.hostname not in {"localhost", "127.0.0.1"} and not DEV:
    raise ConfigError("DOCNEST_BASE_URL must use https (http is only allowed for localhost)")

ALLOWED_HOSTS = [_parsed_base.hostname, "localhost", "127.0.0.1"]
if TESTING:
    ALLOWED_HOSTS.append("testserver")
CSRF_TRUSTED_ORIGINS = [BASE_URL]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "ninja",
    "apps.core",
    "apps.accounts",
    "apps.audit",
    "apps.taxonomy",
    "apps.documents",
    "apps.scanners",
    "apps.processing",
    "apps.search",
    "apps.analysis",
    "apps.storage",
    "apps.paper",
    "apps.mail",
    "apps.assist",
    "apps.transfer",
    "apps.mobile",
]

MIDDLEWARE = [
    "apps.core.middleware.SecurityHeadersMiddleware",
    "apps.core.middleware.UploadSizeLimitMiddleware",
    "apps.transfer.middleware.TransferPauseMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.SessionTimeoutMiddleware",
]

ROOT_URLCONF = "docnest.urls"
WSGI_APPLICATION = "docnest.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    }
]

# --- Database ---------------------------------------------------------------

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": env("DOCNEST_DB_HOST", "db"),
        "PORT": env("DOCNEST_DB_PORT", "5432"),
        "NAME": env("DOCNEST_DB_NAME", "docnest"),
        "USER": env("DOCNEST_DB_USER", "docnest"),
        "PASSWORD": secret("DOCNEST_DB_PASSWORD", required=not DEV) or env("DOCNEST_DB_PASSWORD", "docnest"),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"sslmode": env("DOCNEST_DB_SSLMODE", "prefer")},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Auth -------------------------------------------------------------------

AUTH_USER_MODEL = "accounts.User"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.accounts.validators.CharacterClassValidator"},
]

SECURE_COOKIES = _parsed_base.scheme == "https" or not DEV
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "__Host-docnest_session" if SECURE_COOKIES else "docnest_session"
SESSION_COOKIE_SECURE = SECURE_COOKIES
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
# A signed-in browser stays signed in while it is used: it signs out after a week without use,
# and five weeks after the sign-in at the latest. Sensitive actions (password, second factors,
# recovery codes) ask for the password again regardless (REAUTH_MAX_AGE_SECONDS).
SESSION_ABSOLUTE_TIMEOUT = env_int("DOCNEST_SESSION_ABSOLUTE_TIMEOUT_MINUTES", 35 * 24 * 60) * 60
SESSION_IDLE_TIMEOUT = env_int("DOCNEST_SESSION_IDLE_TIMEOUT_MINUTES", 7 * 24 * 60) * 60
SESSION_COOKIE_AGE = SESSION_ABSOLUTE_TIMEOUT
SESSION_EXPIRE_AT_BROWSER_CLOSE = False  # survives closing the browser; the limits above still apply
SESSION_SAVE_EVERY_REQUEST = False

CSRF_COOKIE_NAME = "__Host-docnest_csrf" if SECURE_COOKIES else "docnest_csrf"
CSRF_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_HTTPONLY = False  # the SPA reads it to send X-CSRFToken
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_HEADER_NAME = "HTTP_X_CSRFTOKEN"

WEBAUTHN_RP_ID = _parsed_base.hostname
WEBAUTHN_RP_NAME = "DocNest"
WEBAUTHN_ORIGIN = BASE_URL

LOGIN_RATE_LIMIT_PER_ACCOUNT = env_int("DOCNEST_LOGIN_MAX_FAILURES", 5)
LOGIN_RATE_LIMIT_PER_IP = env_int("DOCNEST_LOGIN_MAX_FAILURES_PER_IP", 20)
LOGIN_LOCKOUT_SECONDS = env_int("DOCNEST_LOGIN_LOCKOUT_SECONDS", 15 * 60)
REAUTH_MAX_AGE_SECONDS = 10 * 60

# --- HTTP security ----------------------------------------------------------

if env_bool("DOCNEST_BEHIND_PROXY", default=True):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = False
SECURE_HSTS_SECONDS = 0 if DEV else 63072000
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "no-referrer"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_SSL_REDIRECT = False  # TLS is terminated by the reverse proxy
SILENCED_SYSTEM_CHECKS = [
    "security.W002",  # X-Frame-Options is set by SecurityHeadersMiddleware
    "security.W005",  # HSTS subdomains: the operator's domain policy, not ours to decide
    "security.W008",  # HTTPS redirect happens at the reverse proxy
    "security.W021",  # HSTS preload is an explicit opt-in by the operator
]

MAX_UPLOAD_BYTES = env_int("DOCNEST_MAX_UPLOAD_MB", 100) * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 0  # always stream uploads to a temp file
DATA_UPLOAD_MAX_NUMBER_FIELDS = 200

# --- Paths & storage --------------------------------------------------------

DATA_DIR = Path(env("DOCNEST_DATA_DIR", str(BASE_DIR / ".data")))
INTAKE_DIR = Path(env("DOCNEST_INTAKE_DIR", str(DATA_DIR / "intake")))
WORK_DIR = Path(env("DOCNEST_WORK_DIR", str(DATA_DIR / "work")))
VIEW_CACHE_DIR = Path(env("DOCNEST_VIEW_CACHE_DIR", str(DATA_DIR / "view-cache")))
FILE_UPLOAD_TEMP_DIR = str(WORK_DIR / "uploads")
for _dir in (DATA_DIR, INTAKE_DIR, WORK_DIR, Path(FILE_UPLOAD_TEMP_DIR)):
    with contextlib.suppress(OSError):  # reported by Django's system checks
        _dir.mkdir(parents=True, exist_ok=True, mode=0o700)
FILE_UPLOAD_PERMISSIONS = 0o600

STORAGE_BACKEND = env("DOCNEST_STORAGE_BACKEND", "local" if DEV else "proton")
STORAGE_LOCAL_DIR = Path(env("DOCNEST_STORAGE_LOCAL_DIR", str(DATA_DIR / "storage")))
PROTON_ROOT = env("DOCNEST_PROTON_ROOT", "/my-files/DocNest")
PROTON_CLI = env("DOCNEST_PROTON_CLI", "docnest-proton")
PROTON_TIMEOUT_SECONDS = env_int("DOCNEST_PROTON_TIMEOUT_SECONDS", 600)
# The Proton Drive CLI's sign-in (encrypted by docker/proton/docnest-pass) and cache; set by the image
PROTON_SESSION_DIR = env("DOCNEST_PROTON_SESSION_DIR")
PROTON_CACHE_DIR = env("PROTON_DRIVE_CACHE_DIR")
VIEW_CACHE_MB = env_int("DOCNEST_VIEW_CACHE_MB", 0)  # 0 = disabled
# Database backups uploaded to the storage backend (see docs/operations.md)
BACKUP_INTERVAL_HOURS = env_int("DOCNEST_BACKUP_INTERVAL_HOURS", 24)  # 0 = disabled
BACKUP_KEEP = max(1, env_int("DOCNEST_BACKUP_KEEP", 14))
BACKUP_TIMEOUT_SECONDS = env_int("DOCNEST_BACKUP_TIMEOUT_SECONDS", 3600)
# Instance export/import (apps/transfer): archives wait in TRANSFER_DIR on the data volume
TRANSFER_DIR = Path(env("DOCNEST_TRANSFER_DIR", str(DATA_DIR / "transfer")))
MAX_IMPORT_BYTES = env_int("DOCNEST_MAX_IMPORT_MB", 50_000) * 1024 * 1024

# --- Crypto -----------------------------------------------------------------

LOCAL_MASTER_KEY = secret("DOCNEST_MASTER_KEY", required=not DEV, min_length=32) or (
    "insecure-dev-only-master-key-0123456789abcdef" if DEV else None
)
# After an import (apps/transfer) the exported instance's key, stored encrypted with the local one.
MASTER_KEY = instance_key.effective(LOCAL_MASTER_KEY, DATA_DIR)

# --- Processing -------------------------------------------------------------

OCR_BACKEND = env("DOCNEST_OCR_BACKEND", "ocrmypdf").lower()
if OCR_BACKEND not in {"ocrmypdf", "docling"}:
    raise ConfigError("DOCNEST_OCR_BACKEND must be 'ocrmypdf' or 'docling'")
OCR_LANGUAGES = env("DOCNEST_OCR_LANGUAGES", "deu+eng")
OCR_TIMEOUT_SECONDS = env_int("DOCNEST_OCR_TIMEOUT_SECONDS", 900)
OCR_JOBS = env_int("DOCNEST_OCR_JOBS", 2)
DOCLING_THREADS = env_int("DOCNEST_DOCLING_THREADS", 2)
DOCLING_DEVICE = env("DOCNEST_DOCLING_DEVICE", "cpu").lower()
DOCLING_ARTIFACTS_PATH = Path(env("DOCNEST_DOCLING_ARTIFACTS_PATH", "/var/lib/docnest/models"))
DOCLING_FIELD_DETECTION = env("DOCNEST_DOCLING_FIELD_DETECTION", "layout").lower()
if DOCLING_FIELD_DETECTION not in {"layout", "vlm", "hybrid"}:
    raise ConfigError("DOCNEST_DOCLING_FIELD_DETECTION must be 'layout', 'vlm', or 'hybrid'")
# AI analysis: a local vision-language model served by Ollama (see docs/operations.md)
OLLAMA_URL = env("DOCNEST_OLLAMA_URL", "").rstrip("/")
OLLAMA_API_KEY = env("DOCNEST_OLLAMA_API_KEY", "")
AI_MODEL = env("DOCNEST_AI_MODEL", "")
AI_TIMEOUT_SECONDS = env_int("DOCNEST_AI_TIMEOUT_SECONDS", 3600)
# num_ctx sent with every request; 0 (default) sends none, so the server's OLLAMA_CONTEXT_LENGTH applies
AI_CONTEXT_TOKENS = env_int("DOCNEST_AI_CONTEXT_TOKENS", 0)
# What the model reads per document. Every image tile and text token costs time on a CPU;
# the sender, title and date are on the first page, and the image beats the OCR text.
AI_PAGES = env_int("DOCNEST_AI_PAGES", 1)  # default limit for both page images and OCR text
AI_IMAGE_SIZE = env_int("DOCNEST_AI_IMAGE_SIZE", 1280)  # pixels along the longer side
AI_TEXT_CHARS = env_int("DOCNEST_AI_TEXT_CHARS", 3000)  # OCR text from the start of the document
MAX_PAGES = env_int("DOCNEST_MAX_PAGES", 500)
# Scanner uploads of page images / multi-part scans (see docs/scanner-api.md)
MAX_SCAN_BYTES = env_int("DOCNEST_MAX_SCAN_MB", 2000) * 1024 * 1024
SCAN_SESSION_HOURS = env_int("DOCNEST_SCAN_SESSION_HOURS", 24)
# A paired phone that is not used for this long is signed out; pairing codes live this long.
MOBILE_IDLE_DAYS = env_int("DOCNEST_MOBILE_IDLE_DAYS", 30)
MOBILE_PAIRING_SECONDS = 120
MAX_OPEN_SCAN_SESSIONS = env_int("DOCNEST_MAX_OPEN_SCAN_SESSIONS", 10)
DATA_UPLOAD_MAX_NUMBER_FILES = MAX_PAGES
JOB_LEASE_SECONDS = env_int("DOCNEST_JOB_LEASE_SECONDS", 1800)
JOB_MAX_ATTEMPTS = env_int("DOCNEST_JOB_MAX_ATTEMPTS", 5)
# Hard limit per stage, including native model hangs. Analysis may legitimately take longer.
PROCESSING_STAGE_TIMEOUT_SECONDS = env_int("DOCNEST_PROCESSING_STAGE_TIMEOUT_SECONDS", 1800)
# Added per page beyond the first where a stage works page by page (enhancement, recognition),
# so a long document is not mistaken for a hung process.
PROCESSING_PAGE_TIMEOUT_SECONDS = env_int("DOCNEST_PROCESSING_PAGE_TIMEOUT_SECONDS", 60)
WORKER_POLL_SECONDS = env_int("DOCNEST_WORKER_POLL_SECONDS", 30)
PROCESSING_CONCURRENCY = env_int("DOCNEST_PROCESSING_CONCURRENCY", 1)
JOB_HISTORY_HOURS = env_int("DOCNEST_JOB_HISTORY_HOURS", 24)
AUDIT_RETENTION_DAYS = env_int("DOCNEST_AUDIT_RETENTION_DAYS", 365)

# --- Static / SPA -----------------------------------------------------------

STATIC_URL = "/static/"
FRONTEND_DIR = Path(env("DOCNEST_FRONTEND_DIR", str(BASE_DIR.parent / "frontend" / "dist")))
WHITENOISE_ROOT = FRONTEND_DIR if FRONTEND_DIR.exists() else None
WHITENOISE_INDEX_FILE = False
WHITENOISE_MAX_AGE = 3600

# --- I18N -------------------------------------------------------------------

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("DOCNEST_TIME_ZONE", "Europe/Berlin")
USE_I18N = False
USE_TZ = True

# --- Logging ----------------------------------------------------------------

LOG_LEVEL = env("DOCNEST_LOG_LEVEL", "INFO").upper()
# Troubleshooting: every process also writes everything (DEBUG level) to a file per day
# in DEBUG_LOG_DIR, starting with its configuration (see apps/core/debuglog.py).
DEBUG_LOG = env_bool("DOCNEST_DEBUG_LOG", default=False)
DEBUG_LOG_DIR = Path(env("DOCNEST_DEBUG_LOG_DIR", str(DATA_DIR / "debug-logs")))
DEBUG_LOG_DAYS = env_int("DOCNEST_DEBUG_LOG_DAYS", 7)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact": {"()": "apps.core.logging.RedactingFilter"}},
    "formatters": {
        "json": {"()": "apps.core.logging.JsonFormatter"},
        "text": {"()": "apps.core.debuglog.TextFormatter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": "json",
            "filters": ["redact"],
            "level": LOG_LEVEL,
        }
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django.security.DisallowedHost": {"level": "ERROR"},
        "ocrmypdf": {"level": "WARNING"},
        "pikepdf": {"level": "WARNING"},
        "PIL": {"level": "WARNING"},
    },
}
if DEBUG_LOG:
    LOGGING["handlers"]["debug_file"] = {  # type: ignore[index]
        "()": "apps.core.debuglog.DailyFileHandler",
        "directory": str(DEBUG_LOG_DIR),
        "keep_days": DEBUG_LOG_DAYS,
        "formatter": "text",
        "filters": ["redact"],
        "level": "DEBUG",
    }
    LOGGING["root"] = {"handlers": ["console", "debug_file"], "level": "DEBUG"}
    LOGGING["loggers"].update(  # type: ignore[attr-defined]
        {
            # Chatty libraries: what they do at DEBUG level says nothing about DocNest.
            "django.db.backends": {"level": "INFO"},
            "django.template": {"level": "INFO"},
            "django.utils.autoreload": {"level": "INFO"},
            "urllib3": {"level": "INFO"},
            "httpx": {"level": "INFO"},
            "httpcore": {"level": "INFO"},
            "asyncio": {"level": "INFO"},
            "filelock": {"level": "INFO"},
            "multipart": {"level": "INFO"},
            "matplotlib": {"level": "INFO"},
            "ocrmypdf": {"level": "INFO"},
        }
    )
    MIDDLEWARE.insert(0, "apps.core.debuglog.RequestLogMiddleware")
