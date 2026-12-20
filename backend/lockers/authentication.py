import hmac
import logging
import os

import jwt
from django.db import DatabaseError, OperationalError, connection
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import APIException, AuthenticationFailed, PermissionDenied
from rest_framework.permissions import BasePermission

from .models import UserAccount


logger = logging.getLogger(__name__)

_RETRYABLE_CONNECTION_ERROR_CODES = frozenset({2002, 2003, 2005, 2006, 2013, 2055})


class AuthenticationDatabaseUnavailable(APIException):
    status_code = 503
    default_detail = "Authentication service is temporarily unavailable."
    default_code = "authentication_database_unavailable"


def _connection_error_code(error):
    try:
        return int(error.args[0])
    except (IndexError, TypeError, ValueError):
        return None


def _is_retryable_connection_error(error):
    return _connection_error_code(error) in _RETRYABLE_CONNECTION_ERROR_CODES


def _discard_failed_connection(error_code):
    try:
        connection.close()
    except DatabaseError:
        logger.warning(
            "Could not cleanly close a failed authentication database connection "
            "(error code %s); discarding its Django wrapper.",
            error_code,
            exc_info=True,
        )


def _get_active_user(email):
    try:
        return UserAccount.objects.get(email__iexact=email, active=True)
    except OperationalError as error:
        if not _is_retryable_connection_error(error):
            raise

        error_code = _connection_error_code(error)
        logger.warning(
            "Transient database connection error during authentication "
            "(error code %s); retrying the read once.",
            error_code,
        )
        _discard_failed_connection(error_code)

    try:
        return UserAccount.objects.get(email__iexact=email, active=True)
    except OperationalError as error:
        if not _is_retryable_connection_error(error):
            raise

        error_code = _connection_error_code(error)
        _discard_failed_connection(error_code)
        logger.error(
            "Authentication database remained unavailable after one retry "
            "(error code %s).",
            error_code,
            exc_info=True,
        )
        raise AuthenticationDatabaseUnavailable() from error


class CampusJWTAuthentication(BaseAuthentication):
    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts:
            return None
        if len(parts) != 2 or parts[0].lower() != b"bearer":
            raise AuthenticationFailed("Invalid authorization header")

        secret = os.getenv("APP_JWT_SECRET", "")
        if len(secret.encode("utf-8")) < 32:
            raise AuthenticationFailed("Authentication is not configured")
        try:
            claims = jwt.decode(
                parts[1],
                secret,
                algorithms=["HS256", "HS384", "HS512"],
                options={"require": ["exp", "iat", "sub"]},
            )
        except jwt.PyJWTError as error:
            raise AuthenticationFailed("Invalid or expired token") from error

        email = claims.get("sub")
        role = claims.get("role")
        token_version = claims.get("authTokenVersion")
        if not email or role not in UserAccount.Role.values or not token_version:
            raise AuthenticationFailed("Invalid token claims")
        try:
            user = _get_active_user(email)
        except UserAccount.DoesNotExist as error:
            raise AuthenticationFailed("User is inactive or no longer exists") from error
        if user.role != role or user.auth_token_version != token_version:
            raise AuthenticationFailed("Token is no longer valid")
        if (
            user.role == UserAccount.Role.ADMIN
            and (user.must_change_password or user.must_change_security_code)
            and request.path
            not in {
                "/api/auth/me",
                "/api/auth/logout",
                "/api/auth/web-session",
                "/api/auth/login/captcha",
                "/api/admin/password",
                "/api/admin/security-code",
            }
        ):
            raise PermissionDenied(
                "Change the default administrator password and security code before using admin features."
            )
        return user, claims

    def authenticate_header(self, request):
        return "Bearer"


class IoTSensorPermission(BasePermission):
    def has_permission(self, request, view):
        supplied = request.headers.get("X-IoT-Token", "")
        if not supplied:
            return False
        if request.data.get("source") == "PICO_W":
            locker_code = _pico_locker_code(request.data.get("locker_id"))
            expected = (
                os.getenv(f"APP_IOT_DEVICE_TOKEN_{locker_code}", "").strip()
                if locker_code
                else ""
            )
            if len(expected.encode("utf-8")) < 32:
                self.message = "Per-locker Pico W telemetry authentication is not configured."
                return False
            return hmac.compare_digest(expected, supplied)

        expected = os.getenv("APP_IOT_SHARED_SECRET", "").strip()
        return bool(expected) and hmac.compare_digest(expected, supplied)


def _pico_locker_code(value):
    normalized = str(value or "").strip().upper()
    if normalized.startswith("LOCKER_"):
        normalized = normalized.removeprefix("LOCKER_")
    if not normalized.isdigit():
        return None
    number = int(normalized)
    if not 1 <= number <= 5:
        return None
    return f"{number:03d}"
