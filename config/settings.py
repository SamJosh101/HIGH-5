"""
HIGH 5 – Django settings.

All secrets and machine-specific values come from environment variables,
loaded from a `.env` file in the project root (see `.env.example`).
Never hardcode passwords or keys in this file.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load variables from .env into os.environ (real environment variables win).
# HIGH5_ENV_FILE picks another file, e.g. .env.tidb to run migrate against the
# hosted database from this PC (docs/DEPLOY_RENDER_TIDB.md).
load_dotenv(BASE_DIR / os.environ.get("HIGH5_ENV_FILE", ".env"))


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(
            f"Environment variable {name} is not set. Copy .env.example to .env and fill it in."
        )
    return value


def env_bool(name, default=False):
    return str(env(name, str(default))).strip().lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


# ------------------------------------------------------------------
# Core security
# ------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY", required=True)
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
# Render tells the app its own address (e.g. high5.onrender.com).
RENDER_EXTERNAL_HOSTNAME = env("RENDER_EXTERNAL_HOSTNAME", "")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

# ------------------------------------------------------------------
# Applications
# ------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # HIGH 5 applications
    "accounts.apps.AccountsConfig",
    "transport.apps.TransportConfig",
    "bookings.apps.BookingsConfig",
    "dashboard.apps.DashboardConfig",
    # Third-party apps
    "rest_framework",  # Django REST Framework: booking API (bookings/views.py)
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves the collected CSS/JS/images when hosted (no separate web server).
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Completes arrived trips while the site is used, for hosts without an
    # hourly job (PythonAnywhere free). Off unless AUTO_COMPLETE_TRIPS_MINUTES is set.
    "config.middleware.AutoCompleteTripsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "config.context_processors.asset_version",
                "config.context_processors.currency",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ------------------------------------------------------------------
# Database – MySQL 8.x is the official database.
#
# DB_ENGINE=sqlite exists ONLY for temporary, isolated local testing when
# MySQL is not reachable. It does NOT satisfy the project's MySQL
# requirement and must never be used for the real project database.
# ------------------------------------------------------------------
DB_ENGINE = env("DB_ENGINE", "mysql").lower()

if DB_ENGINE == "mysql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": env("DB_NAME", "high5_db"),
            "USER": env("DB_USER", required=True),
            "PASSWORD": env("DB_PASSWORD", ""),
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "3306"),
            "OPTIONS": {
                "charset": "utf8mb4",
                # Strict mode makes MySQL reject invalid data instead of
                # silently truncating it.
                "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
            },
            "TEST": {
                "NAME": env("DB_TEST_NAME", "test_high5_db"),
                "CHARSET": "utf8mb4",
                "COLLATION": "utf8mb4_unicode_ci",
            },
        }
    }
    # Hosted databases (TiDB Cloud, Aiven...) need an encrypted connection.
    # DB_SSL_CA = path to the certificate bundle, e.g.
    # /etc/ssl/certs/ca-certificates.crt on Render (Linux), or the .pem file
    # TiDB Cloud offers for download on Windows.
    if env("DB_SSL_CA", ""):
        DATABASES["default"]["OPTIONS"]["ssl"] = {"ca": env("DB_SSL_CA")}
    # DB_DRIVER=pymysql is for running commands from a Windows PC against TiDB
    # Cloud only: the Windows build of mysqlclient cannot open TiDB's encrypted
    # connection (SEC_E_DECRYPT_FAILURE). PyMySQL is NOT in requirements.txt;
    # install it in your own .venv (pip install PyMySQL). Render and normal
    # local MySQL use mysqlclient and leave this unset.
    if env("DB_DRIVER", "mysqlclient").lower() == "pymysql":
        import pymysql

        pymysql.version_info = (2, 2, 1, "final", 0)  # Django checks the mysqlclient version
        pymysql.install_as_MySQLdb()
elif DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "dev-temp.sqlite3",
        }
    }
else:
    raise ImproperlyConfigured("DB_ENGINE must be 'mysql' (official) or 'sqlite' (temporary testing only).")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ------------------------------------------------------------------
# Authentication
# ------------------------------------------------------------------
# Custom user model. This MUST stay set before the first migration.
AUTH_USER_MODEL = "accounts.User"

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "accounts:after_login"
LOGOUT_REDIRECT_URL = "home"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ------------------------------------------------------------------
# Sessions and cookies
# ------------------------------------------------------------------
SESSION_COOKIE_AGE = 60 * 60 * 8  # 8 hours
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True

if not DEBUG:
    # Production-only hardening (requires HTTPS).
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", True)
    SECURE_HSTS_SECONDS = int(env("DJANGO_HSTS_SECONDS", "0"))

# Hosts that put HTTPS in front of Django (PythonAnywhere, Render...) say so in
# this header. Only switch it on when the host sets and overwrites it.
if env_bool("DJANGO_BEHIND_HTTPS_PROXY", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Minutes between automatic runs of `complete_bookings` while the site is in
# use (config/middleware.py). 0 = off: run the command on a schedule instead.
AUTO_COMPLETE_TRIPS_MINUTES = int(env("AUTO_COMPLETE_TRIPS_MINUTES", "0"))

CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "")
if RENDER_EXTERNAL_HOSTNAME:
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_EXTERNAL_HOSTNAME}")

# ------------------------------------------------------------------
# Email – SMTP is the default backend for verification and password resets.
# Supply provider-specific connection details through environment variables;
# do not put SMTP credentials in source control.
# ------------------------------------------------------------------
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", "localhost")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_TIMEOUT = int(env("EMAIL_TIMEOUT", "10"))
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "HIGH 5 <no-reply@example.com>")
# Brevo email API key, for hosts that block SMTP (Render free plan). Used when
# EMAIL_BACKEND=config.email_backends.BrevoEmailBackend. Keep it in .env / the host only.
BREVO_API_KEY = env("BREVO_API_KEY", "")

if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled.")

# ------------------------------------------------------------------
# Internationalisation
# ------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", "Africa/Lagos")  # Nigeria (SRS Q7)
USE_I18N = True
USE_TZ = True

# ------------------------------------------------------------------
# Static and media files
# ------------------------------------------------------------------
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# ------------------------------------------------------------------
# HIGH 5 business configuration
# ------------------------------------------------------------------
# Passengers cannot cancel a booking later than this many hours before
# departure. The SRS (FR-28) leaves the number open; the team chose 5 h (docs/DATABASE.md Q2).
BOOKING_CANCELLATION_CUTOFF_HOURS = int(env("BOOKING_CANCELLATION_CUTOFF_HOURS", "5"))
CURRENCY_SYMBOL = env("CURRENCY_SYMBOL", "₦")  # Naira (SRS Q7)

# Cache-busting value added to CSS/JS links (see config/context_processors.py).
# Leave empty in development; set it per release in production.
ASSET_VERSION = env("ASSET_VERSION", "")
