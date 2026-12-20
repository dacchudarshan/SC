import os
from datetime import timedelta
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


_LOCAL_SECRET_KEYS = (
    "APP_JWT_SECRET",
    "APP_IOT_SHARED_SECRET",
    "APP_IOT_DEVICE_TOKEN_001",
    "APP_IOT_DEVICE_TOKEN_002",
    "APP_IOT_DEVICE_TOKEN_003",
    "APP_IOT_DEVICE_TOKEN_004",
    "APP_IOT_DEVICE_TOKEN_005",
)


def _load_local_secrets():
    """Load configured owner-only local secrets without overriding the environment."""
    missing_keys = {key for key in _LOCAL_SECRET_KEYS if not os.getenv(key)}
    if not missing_keys:
        return
    env_file = BASE_DIR.parent / ".env"
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        key, separator, value = line.partition("=")
        key = key.strip()
        if separator and key in missing_keys:
            secret = value.strip().strip("\"'")
            if secret:
                os.environ[key] = secret


_load_local_secrets()

_iot_secret_names = (
    "APP_IOT_SHARED_SECRET",
    "APP_IOT_DEVICE_TOKEN_001",
    "APP_IOT_DEVICE_TOKEN_002",
    "APP_IOT_DEVICE_TOKEN_003",
    "APP_IOT_DEVICE_TOKEN_004",
    "APP_IOT_DEVICE_TOKEN_005",
)
_missing_iot_secrets = tuple(name for name in _iot_secret_names if not os.getenv(name, "").strip())
if _missing_iot_secrets:
    raise ImproperlyConfigured(
        "Missing required IoT runtime configuration: "
        + ", ".join(_missing_iot_secrets)
    )
_iot_device_tokens = tuple(
    os.environ[name].strip() for name in _iot_secret_names[1:]
)
if len(set(_iot_device_tokens)) != len(_iot_device_tokens):
    raise ImproperlyConfigured("APP_IOT_DEVICE_TOKEN_001 through APP_IOT_DEVICE_TOKEN_005 must be distinct.")
if any(len(token.encode("utf-8")) < 32 for token in _iot_device_tokens) or len(os.environ[_iot_secret_names[0]].strip().encode("utf-8")) < 32:
    raise ImproperlyConfigured("IoT shared and device secrets must contain at least 32 bytes.")
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "development-only-change-me")
DEBUG = os.getenv("DJANGO_DEBUG", "true").lower() == "true"
ALLOWED_HOSTS = [host.strip() for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if host.strip()]

INSTALLED_APPS = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "channels",
    "rest_framework",
    "rest_framework_simplejwt",
    "corsheaders",
    "lockers",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_AGE = 8 * 60 * 60

ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "frontend" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.csrf",
            ],
        },
    },
]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

REDIS_URL = os.getenv("REDIS_URL", "").strip()
if REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {"hosts": [REDIS_URL]},
        }
    }
else:
    CHANNEL_LAYERS = {
        "default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}
    }

DATABASE_ENGINE = os.getenv("DB_ENGINE", "sqlite")
if DATABASE_ENGINE == "mysql":
    database_options = {"charset": "utf8mb4"}
    ssl_ca = os.getenv("DB_SSL_CA", "").strip()
    ssl_mode = os.getenv("DB_SSL_MODE", "").strip().upper()
    if ssl_ca or ssl_mode:
        if not ssl_ca:
            raise ImproperlyConfigured(
                "DB_SSL_CA is required when MySQL TLS verification is enabled."
            )
        if not Path(ssl_ca).is_file():
            raise ImproperlyConfigured("DB_SSL_CA must point to an existing CA file.")
        ssl_mode = ssl_mode or "VERIFY_IDENTITY"
        if ssl_mode not in {"VERIFY_CA", "VERIFY_IDENTITY"}:
            raise ImproperlyConfigured(
                "DB_SSL_MODE must be VERIFY_CA or VERIFY_IDENTITY."
            )
        database_options.update(
            {"ssl": {"ca": ssl_ca}, "ssl_mode": ssl_mode}
        )
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": os.getenv("DB_NAME", "smart_lockers"),
            "USER": os.getenv("DB_USER", "locker"),
            "PASSWORD": os.getenv("DB_PASSWORD", ""),
            "HOST": os.getenv("DB_HOST", "127.0.0.1"),
            "PORT": os.getenv("DB_PORT", "3306"),
            "OPTIONS": database_options,
            "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
            "CONN_HEALTH_CHECKS": True,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": Path(os.getenv("DB_SQLITE_PATH", str(BASE_DIR / "smartlockers.sqlite3"))),
        }
    }

CLOUD_DATABASE_ALIAS = ""
cloud_db_host = os.getenv("CLOUD_DB_HOST", "").strip()
if cloud_db_host:
    cloud_db_name = os.getenv("CLOUD_DB_NAME", "").strip()
    cloud_db_user = os.getenv("CLOUD_DB_USER", "").strip()
    cloud_db_password = os.getenv("CLOUD_DB_PASSWORD", "")
    cloud_db_ca = os.getenv("CLOUD_DB_SSL_CA", "").strip()
    cloud_db_ssl_mode = os.getenv("CLOUD_DB_SSL_MODE", "VERIFY_IDENTITY").strip().upper()
    if not cloud_db_name or not cloud_db_user or not cloud_db_password:
        raise ImproperlyConfigured(
            "CLOUD_DB_NAME, CLOUD_DB_USER, and CLOUD_DB_PASSWORD are required "
            "when CLOUD_DB_HOST is configured."
        )
    if not cloud_db_ca or not Path(cloud_db_ca).is_file():
        raise ImproperlyConfigured(
            "CLOUD_DB_SSL_CA must point to an existing CA file when CLOUD_DB_HOST is configured."
        )
    if cloud_db_ssl_mode != "VERIFY_IDENTITY":
        raise ImproperlyConfigured(
            "CLOUD_DB_SSL_MODE must be VERIFY_IDENTITY."
        )
    DATABASES["cloud"] = {
        "ENGINE": "django.db.backends.mysql",
        "NAME": cloud_db_name,
        "USER": cloud_db_user,
        "PASSWORD": cloud_db_password,
        "HOST": cloud_db_host,
        "PORT": os.getenv("CLOUD_DB_PORT", "4000"),
        "OPTIONS": {
            "charset": "utf8mb4",
            "ssl": {"ca": cloud_db_ca},
            "ssl_mode": "VERIFY_IDENTITY",
        },
    }
    CLOUD_DATABASE_ALIAS = "cloud"

ML_ARTIFACT_DIR = BASE_DIR / "ml" / "artifacts"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "frontend" / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "lockers.authentication.CampusJWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=8),
    "AUTH_HEADER_TYPES": ("Bearer",),
}

CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000",
    ).split(",")
    if origin.strip()
]
