import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must contain at least 50 characters.")

DEBUG = False
if not os.getenv("REDIS_URL", "").strip():
    raise ImproperlyConfigured(
        "REDIS_URL is required for the production WebSocket channel layer."
    )

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "").split(",")
    if host.strip()
]
if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must contain the deployment hostname.")

IOT_SHARED_SECRET = os.getenv("APP_IOT_SHARED_SECRET", "")
if len(IOT_SHARED_SECRET.encode("utf-8")) < 32:
    raise ImproperlyConfigured("APP_IOT_SHARED_SECRET must contain at least 32 bytes.")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31_536_000
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_CONTENT_TYPE_NOSNIFF = True
