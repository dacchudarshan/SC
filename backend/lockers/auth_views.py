import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time
import uuid
import base64
from datetime import datetime, timedelta, timezone as datetime_timezone

import jwt
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth_serializers import (
    AdminChallengeSerializer,
    AdminPasswordChangeSerializer,
    AdminRegistrationSerializer,
    AdminSecurityCodeChangeSerializer,
    LegacyLoginSerializer,
    LoginPrepareSerializer,
    LoginVerifySerializer,
    PasswordResetCompleteSerializer,
    PasswordResetSerializer,
    PasswordResetStartSerializer,
    StudentNameSerializer,
    StudentPasswordChangeSerializer,
    StudentRegistrationSerializer,
)
from .models import AdminRegistrationState, AuditEvent, UserAccount
from .passwords import hash_password, verify_password

ADMIN_EMAIL = "jssstucampusadmin@jssstu.edu.in"
ADMIN_DISPLAY_NAME = "JSSSTU CAMPUS ADMIN"
STUDENT_BRANCHES = (
    "Computer Science & Engineering",
    "Mechanical Engineering",
    "Information Science & Engineering",
    "Civil Engineering",
    "Electrical Engineering",
    "Electronics and Communication Engineering",
    "Chemical Engineering",
    "MSc",
    "MBA",
    "MCA",
)
CHALLENGE_TTL_SECONDS = 30
ADMIN_CREDENTIAL_FAILURE_LIMIT = 5
ADMIN_CREDENTIAL_FAILURE_WINDOW = timedelta(hours=1)


def _error(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"message": message}, status=code)


def _admin_credential_attempts_limited(user, operation):
    since = timezone.now() - ADMIN_CREDENTIAL_FAILURE_WINDOW
    return AuditEvent.objects.filter(
        action="ADMIN_CREDENTIAL_CHANGE_FAILED",
        actor=user.email,
        details=operation,
        created_at__gte=since,
    ).count() >= ADMIN_CREDENTIAL_FAILURE_LIMIT


def _record_admin_credential_failure(user, operation):
    AuditEvent.objects.create(
        action="ADMIN_CREDENTIAL_CHANGE_FAILED",
        actor=user.email,
        details=operation,
    )


def _challenge_key(kind, challenge_id):
    return "scdls:{}:{}".format(kind, challenge_id)


def _new_challenge(kind, values, ttl=CHALLENGE_TTL_SECONDS):
    challenge_id = str(uuid.uuid4())
    cache.set(_challenge_key(kind, challenge_id), values, timeout=ttl)
    return challenge_id


def _get_challenge(kind, challenge_id):
    if not challenge_id:
        return None
    return cache.get(_challenge_key(kind, challenge_id))


def _consume_challenge(kind, challenge_id):
    cache.delete(_challenge_key(kind, challenge_id))


def _captcha_digest(code):
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _new_captcha(purpose="GENERAL", email=None):
    code = "{:06d}".format(secrets.randbelow(1_000_000))
    challenge_id = _new_challenge(
        "captcha",
        {
            "digest": _captcha_digest(code),
            "purpose": purpose,
            "email": email,
            "attempts": 0,
            "used": False,
        },
    )
    return challenge_id, code


def _captcha_image(code):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="180" height="54">'
        '<rect width="180" height="54" rx="8" fill="#f4f7fb"/>'
        '<path d="M10 42L170 12M12 14L168 44" stroke="#cbd5e1" stroke-width="2"/>'
        f'<text x="90" y="36" text-anchor="middle" font-family="monospace" '
        f'font-size="28" font-weight="700" letter-spacing="8" fill="#17283d">{code}</text>'
        '</svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def _verify_captcha(challenge_id, code, purpose="GENERAL", email=None):
    challenge = _get_challenge("captcha", challenge_id)
    accepted_purposes = (
        set(purpose)
        if isinstance(purpose, (tuple, list, set))
        else {purpose}
    )
    if (
        challenge is None
        or challenge["used"]
        or challenge["purpose"] not in accepted_purposes
        or (challenge["email"] is not None and challenge["email"] != email)
    ):
        return False
    if challenge["attempts"] >= 5:
        _consume_challenge("captcha", challenge_id)
        return False
    if not hmac.compare_digest(challenge["digest"], _captcha_digest(code)):
        challenge["attempts"] += 1
        cache.set(
            _challenge_key("captcha", challenge_id),
            challenge,
            timeout=CHALLENGE_TTL_SECONDS,
        )
        return False
    _consume_challenge("captcha", challenge_id)
    return True


def _student_domain():
    return os.getenv("APP_STUDENT_EMAIL_DOMAIN", "jssstu.in").strip().lstrip("@").lower()


def _student_identifier(value):
    identifier = value.strip()
    if identifier.casefold() == ADMIN_EMAIL.casefold():
        return None, None
    if re.fullmatch(r"UP[0-9]{6}", identifier):
        return "sr_number", identifier
    domain = re.escape(_student_domain())
    if re.fullmatch(r"[^@\s]+@" + domain, identifier, flags=re.IGNORECASE):
        return "email", identifier.lower()
    return None, None


def _find_student(identifier, kind):
    if kind == "sr_number":
        return UserAccount.objects.filter(sr_number=identifier, role="STUDENT").first()
    if kind == "email":
        return UserAccount.objects.filter(email__iexact=identifier, role="STUDENT").first()
    return None


def _issue_token(user):
    secret = os.getenv("APP_JWT_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError("APP_JWT_SECRET must be configured with at least 32 bytes.")
    now = int(time.time())
    return jwt.encode(
        {
            "sub": user.email,
            "role": user.role,
            "authTokenVersion": user.auth_token_version,
            "iat": now,
            "exp": now + 8 * 60 * 60,
        },
        secret,
        algorithm="HS256",
    )


def _login_response(user):
    if not user.auth_token_version:
        user.auth_token_version = str(uuid.uuid4())
        user.save(update_fields=("auth_token_version",))
    return Response(
        {
            "token": _issue_token(user),
            "role": user.role,
            "name": ADMIN_DISPLAY_NAME if user.role == UserAccount.Role.ADMIN else user.name,
            "email": user.email,
            "mustChangeCredentials": _must_change_admin_credentials(user),
        }
    )


def _must_change_admin_credentials(user):
    return bool(
        user.role == UserAccount.Role.ADMIN
        and (user.must_change_password or user.must_change_security_code)
    )


def _format_branch(branch):
    if not branch or not branch.strip():
        return "Not specified"
    return re.sub(r"^MSc(?=\s|—|–|-|$)", "M.Sc", branch.strip())


def _normalize_branch(branch):
    if not branch or not branch.strip():
        return "Not specified"
    normalized = re.sub(r"^M\.Sc\.?(?=\s|—|–|-|$)", "MSc", branch.strip())
    normalized = re.sub(r"^MSC(?=\s|—|–|-|$)", "MSc", normalized)
    normalized = re.sub(r"\s*[—–-]\s*All Specializations\s*$", "", normalized).strip()
    return normalized or "Not specified"


def _safe_student(user):
    return {
        "name": user.name,
        "srNumber": user.sr_number or "",
        "email": user.email,
        "branch": _format_branch(user.branch),
        "registrationDate": user.registration_date.isoformat(),
        "status": "Active" if user.active else "Inactive",
    }


def _ensure_configured_admin():
    administrators = list(
        UserAccount.objects.filter(role=UserAccount.Role.ADMIN).values_list(
            "email", flat=True
        )
    )
    if administrators:
        if (
            len(administrators) != 1
            or administrators[0].casefold() != ADMIN_EMAIL.casefold()
        ):
            return "Administrator account configuration conflict"
        return None
    names = (
        "APP_INITIAL_ADMIN_EMAIL",
        "APP_INITIAL_ADMIN_NAME",
        "APP_INITIAL_ADMIN_PASSWORD",
        "APP_INITIAL_ADMIN_SECURITY_CODE",
    )
    values = {name: os.getenv(name, "") for name in names}
    if not any(values.values()):
        return None
    if any(not value for value in values.values()):
        return "Initial Admin provisioning requires all four configuration values"
    email = values["APP_INITIAL_ADMIN_EMAIL"].strip().lower()
    name = values["APP_INITIAL_ADMIN_NAME"].strip()
    password = values["APP_INITIAL_ADMIN_PASSWORD"]
    security_code = values["APP_INITIAL_ADMIN_SECURITY_CODE"]
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return "Initial Admin email is invalid"
    if email != ADMIN_EMAIL:
        return "Initial Admin email must match the configured administrator address"
    if not re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)*", name):
        return "Initial Admin name must contain letters and spaces only"
    if len(password) < 12:
        return "Initial Admin password must contain at least 12 characters"
    if not re.fullmatch(r"[0-9]{6}", security_code):
        return "Initial Admin security code must contain exactly 6 digits"
    if UserAccount.objects.filter(email__iexact=email).exists():
        return "Initial Admin email is already assigned to another account"

    with transaction.atomic():
        state = AdminRegistrationState.objects.select_for_update().filter(pk=1).first()
        if state is None:
            return "Admin registration state is not ready"
        if UserAccount.objects.filter(role=UserAccount.Role.ADMIN).exists():
            return None
        UserAccount.objects.create(
            email=email,
            name=name,
            password_hash=hash_password(password),
            security_code_hash=hash_password(security_code),
            role=UserAccount.Role.ADMIN,
            active=True,
            must_change_password=True,
            must_change_security_code=True,
        )
        state.closed = True
        state.save(update_fields=("closed",))
    return None


class AdminRegistrationStatusView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request):
        provisioning_error = _ensure_configured_admin()
        if provisioning_error:
            return _error(provisioning_error, status.HTTP_503_SERVICE_UNAVAILABLE)
        state = AdminRegistrationState.objects.filter(pk=1).first()
        available = bool(
            state
            and not state.closed
            and not UserAccount.objects.filter(role=UserAccount.Role.ADMIN).exists()
        )
        return Response({"available": available})


class AdminRegistrationView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        provisioning_error = _ensure_configured_admin()
        if provisioning_error:
            return _error(provisioning_error, status.HTTP_503_SERVICE_UNAVAILABLE)
        serializer = AdminRegistrationSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid Admin registration details")
        data = serializer.validated_data
        full_name = data["fullName"].strip()
        if not re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)*", full_name):
            return _error("Name must contain letters and normal spaces only")
        if data["password"] != data["confirmPassword"]:
            return _error("Passwords do not match")
        submitted_email = data["email"].strip()
        at_index = submitted_email.rfind("@")
        if at_index <= 0 or submitted_email[at_index:].lower() != "@jssstu.edu.in":
            return _error("Admin email must use the @jssstu.edu.in domain")
        username = submitted_email[:at_index]
        if (
            len(username) > 64
            or not re.fullmatch(r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*", username)
        ):
            return _error("Enter a valid Admin email username")
        email = username.lower() + "@jssstu.edu.in"
        if email != ADMIN_EMAIL:
            return _error("Admin email must match the configured administrator address")
        remote_address = request.META.get("REMOTE_ADDR", "")
        try:
            is_loopback = ipaddress.ip_address(remote_address).is_loopback
        except ValueError:
            is_loopback = False
        if not is_loopback:
            return _error(
                "Initial Admin registration is only available from this computer",
                status.HTTP_403_FORBIDDEN,
            )

        with transaction.atomic():
            state = AdminRegistrationState.objects.select_for_update().filter(pk=1).first()
            if state is None:
                return _error("Admin registration is not ready", status.HTTP_503_SERVICE_UNAVAILABLE)
            admin_exists = UserAccount.objects.filter(role=UserAccount.Role.ADMIN).exists()
            if state.closed or admin_exists:
                if admin_exists and not state.closed:
                    state.closed = True
                    state.save(update_fields=("closed",))
                return _error("Admin registration is closed", status.HTTP_409_CONFLICT)
            if UserAccount.objects.filter(email__iexact=email).exists():
                return _error("Email is already registered", status.HTTP_409_CONFLICT)
            try:
                UserAccount.objects.create(
                    email=email,
                    name=full_name,
                    password_hash=hash_password(data["password"]),
                    security_code_hash=hash_password(data["securityCode"]),
                    role=UserAccount.Role.ADMIN,
                    active=True,
                )
            except IntegrityError:
                return _error("Email is already registered", status.HTTP_409_CONFLICT)
            state.closed = True
            state.save(update_fields=("closed",))
        return Response({"message": "Admin account created"}, status=status.HTTP_201_CREATED)


class StudentBranchesView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request):
        return Response(sorted(STUDENT_BRANCHES))


class StudentRegistrationView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = StudentRegistrationSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid student registration details")
        data = serializer.validated_data
        full_name = data["fullName"].strip()
        if not re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)*", full_name):
            return _error("Name must contain letters and normal spaces only")
        if data["srNumber"] is None or not re.fullmatch(r"UP[0-9]{6}", data["srNumber"]):
            return _error("SR number must be UP followed by exactly 6 digits")
        if not re.fullmatch(r"[a-z]+", data["username"]):
            return _error("Email username must contain lowercase letters only")
        if data["password"] != data["confirmPassword"]:
            return _error("Passwords do not match")
        if data["branch"] not in STUDENT_BRANCHES:
            return _error("Select an available specialization, branch, or course")
        email = data["username"] + "@" + _student_domain()
        if email.casefold() == ADMIN_EMAIL.casefold():
            return _error("The permanent Admin email cannot be used for a Student account")
        if UserAccount.objects.filter(sr_number=data["srNumber"]).exists():
            return _error("SR number is already registered", status.HTTP_409_CONFLICT)
        if UserAccount.objects.filter(email__iexact=email).exists():
            return _error("Email is already registered", status.HTTP_409_CONFLICT)
        try:
            UserAccount.objects.create(
                email=email,
                name=full_name,
                password_hash=hash_password(data["password"]),
                role=UserAccount.Role.STUDENT,
                sr_number=data["srNumber"],
                active=True,
                branch=data["branch"],
            )
        except IntegrityError:
            return _error(
                "SR number or email is already registered", status.HTTP_409_CONFLICT
            )
        return Response({"message": "Student account created"}, status=status.HTTP_201_CREATED)


class LoginPrepareView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = LoginPrepareSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid login request")
        data = serializer.validated_data
        role = data["role"].upper()
        if role not in UserAccount.Role.values:
            return _error("Invalid role")
        identifier = data["email"].strip()
        if role == UserAccount.Role.ADMIN:
            provisioning_error = _ensure_configured_admin()
            if provisioning_error:
                return _error(provisioning_error, status.HTTP_503_SERVICE_UNAVAILABLE)
            identifier = identifier.lower()
            if identifier != ADMIN_EMAIL:
                return _error("Invalid Admin Email ID")
            user = UserAccount.objects.filter(email__iexact=identifier).first()
        else:
            identifier_type, normalized = _student_identifier(identifier)
            if identifier_type is None:
                return _error(
                    "Enter a valid student email or SR number in UP followed by 6 digits format"
                )
            user = _find_student(normalized, identifier_type)
        if (
            user is None
            or user.role != role
            or not user.active
            or not verify_password(data["password"], user.password_hash)
        ):
            return _error("Invalid username or password", status.HTTP_401_UNAUTHORIZED)
        if role == UserAccount.Role.ADMIN:
            challenge_id = _new_challenge("admin-login", {"email": user.email, "attempts": 0}, 300)
            return Response({"requiresSecurityCode": True, "challengeId": challenge_id})

        credential_id = _new_challenge(
            "login-credential", {"email": user.email, "role": role}
        )
        captcha_id, captcha_code = _new_captcha(email=user.email)
        return Response(
            {
                "credentialChallengeId": credential_id,
                "captchaChallengeId": captcha_id,
                "captchaCode": captcha_code,
                "expiresInSeconds": CHALLENGE_TTL_SECONDS,
            }
        )


class LoginVerifyView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = LoginVerifySerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid or expired CAPTCHA")
        data = serializer.validated_data
        credential = _get_challenge("login-credential", data["credentialChallengeId"])
        if credential is None:
            return _error("Login session expired", status.HTTP_410_GONE)
        if not _verify_captcha(
            data["captchaChallengeId"],
            data["captchaCode"],
            email=credential["email"],
        ):
            return _error("CAPTCHA expired or invalid", status.HTTP_410_GONE)
        _consume_challenge("login-credential", data["credentialChallengeId"])
        user = UserAccount.objects.filter(
            email__iexact=credential["email"],
            role=credential["role"],
            active=True,
        ).first()
        if user is None:
            return _error("Unable to authenticate", status.HTTP_401_UNAUTHORIZED)
        return _login_response(user)


class LoginCaptchaView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        challenge_id, code = _new_captcha()
        return Response(
            {
                "challengeId": challenge_id,
                "challengeCode": code,
                "expiresInSeconds": CHALLENGE_TTL_SECONDS,
            }
        )


class AdminPasswordCaptchaView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        current_password = str(request.data.get("currentPassword", "")).strip()
        security_code = str(request.data.get("securityCode", "")).strip()
        new_password = str(request.data.get("newPassword", "")).strip()
        confirm_password = str(request.data.get("confirmPassword", "")).strip()
        if not current_password or not re.fullmatch(r"[0-9]{6}", security_code):
            return _error("Enter the correct current password and 6-digit security code.")
        if len(new_password) < 8 or new_password != confirm_password:
            return _error("New passwords must match and contain at least 8 characters.")
        if not verify_password(current_password, request.user.password_hash):
            return _error("Invalid current credentials.", status.HTTP_401_UNAUTHORIZED)
        if not request.user.security_code_hash or not verify_password(
            security_code, request.user.security_code_hash
        ):
            return _error("Invalid current credentials.", status.HTTP_401_UNAUTHORIZED)
        challenge_id, code = _new_captcha(
            purpose="ADMIN_PASSWORD_CHANGE",
            email=request.user.email,
        )
        return Response(
            {
                "challengeId": challenge_id,
                "captchaImage": _captcha_image(code),
                "expiresInSeconds": CHALLENGE_TTL_SECONDS,
            }
        )


class AdminSecurityCodeCaptchaView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        password = str(request.data.get("password", "")).strip()
        current_code = str(request.data.get("currentCode", "")).strip()
        new_code = str(request.data.get("newCode", "")).strip()
        confirm_code = str(request.data.get("confirmNewCode", "")).strip()
        if not password or not re.fullmatch(r"[0-9]{6}", current_code):
            return _error("Enter the correct password and current 6-digit security code.")
        if not re.fullmatch(r"[0-9]{6}", new_code) or new_code != confirm_code:
            return _error("New security codes must match and contain 6 digits.")
        if new_code == current_code:
            return _error("New security code must be different.")
        if not verify_password(password, request.user.password_hash):
            return _error("Invalid current credentials.", status.HTTP_401_UNAUTHORIZED)
        if not request.user.security_code_hash or not verify_password(
            current_code, request.user.security_code_hash
        ):
            return _error("Invalid current credentials.", status.HTTP_401_UNAUTHORIZED)
        challenge_id, code = _new_captcha(
            purpose=("GENERAL", "ADMIN_SECURITY_CODE_CHANGE"),
            email=request.user.email,
        )
        return Response(
            {
                "challengeId": challenge_id,
                "captchaImage": _captcha_image(code),
                "expiresInSeconds": CHALLENGE_TTL_SECONDS,
            }
        )


class LegacyLoginView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = LegacyLoginSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid login request")
        data = serializer.validated_data
        role = data["role"].upper()
        if role not in UserAccount.Role.values:
            return _error("Invalid role")
        identifier = data["email"].strip()
        if role == UserAccount.Role.STUDENT:
            if not _verify_captcha(
                data.get("captchaChallengeId"), data.get("captchaCode", "")
            ):
                return _error(
                    "CAPTCHA expired or invalid. Generate a new CAPTCHA.",
                    status.HTTP_410_GONE,
                )
            identifier_type, normalized = _student_identifier(identifier)
            if identifier_type is None:
                return _error(
                    "Enter a valid student email or SR number in UP followed by 6 digits format"
                )
            user = _find_student(normalized, identifier_type)
        else:
            identifier = identifier.lower()
            if identifier != ADMIN_EMAIL:
                return _error("Invalid Admin Email ID")
            user = UserAccount.objects.filter(email__iexact=identifier).first()

        attempt_key = "scdls:password-attempts:" + identifier.lower()
        if int(cache.get(attempt_key, 0)) >= 5:
            return _error("Too many login attempts", status.HTTP_429_TOO_MANY_REQUESTS)
        if (
            user is None
            or user.role != role
            or not user.active
            or not verify_password(data["password"], user.password_hash)
        ):
            cache.set(attempt_key, int(cache.get(attempt_key, 0)) + 1, timeout=3600)
            return _error("Invalid email or password", status.HTTP_401_UNAUTHORIZED)
        cache.delete(attempt_key)
        if role == UserAccount.Role.ADMIN:
            challenge_id = _new_challenge(
                "admin-login", {"email": user.email, "attempts": 0}, 300
            )
            return Response({"challengeId": challenge_id, "requiresSecurityCode": True})
        return _login_response(user)


class AdminChallengeView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = AdminChallengeSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid security challenge")
        data = serializer.validated_data
        challenge = _get_challenge("admin-login", data["challengeId"])
        if challenge is None or challenge["attempts"] >= 3:
            _consume_challenge("admin-login", data["challengeId"])
            return _error("Security challenge expired or locked", status.HTTP_410_GONE)
        user = UserAccount.objects.filter(
            email__iexact=challenge["email"],
            role=UserAccount.Role.ADMIN,
            active=True,
        ).first()
        if user is None or not user.security_code_hash or not verify_password(
            data["securityCode"], user.security_code_hash
        ):
            challenge["attempts"] += 1
            cache.set(
                _challenge_key("admin-login", data["challengeId"]),
                challenge,
                timeout=300,
            )
            return _error("Invalid security code", status.HTTP_401_UNAUTHORIZED)
        _consume_challenge("admin-login", data["challengeId"])
        return _login_response(user)


class PasswordResetStartView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = PasswordResetStartSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid password recovery request")
        identifier = serializer.validated_data["identifier"].strip()
        role = serializer.validated_data["role"].upper()
        if role == UserAccount.Role.ADMIN:
            if identifier != ADMIN_EMAIL:
                return _error("Invalid Admin Email ID")
            user = UserAccount.objects.filter(email__iexact=ADMIN_EMAIL).first()
        elif role == UserAccount.Role.STUDENT:
            identifier_type, normalized = _student_identifier(identifier)
            if identifier_type is None:
                return _error(
                    "Enter a valid student email or SR number in UP followed by 6 digits format"
                )
            user = _find_student(normalized, identifier_type)
        else:
            return _error("Invalid role")
        if user is None or user.role != role or not user.active:
            return _error("Account not found", status.HTTP_404_NOT_FOUND)

        values = {"email": user.email, "role": role, "attempts": 0}
        if role == UserAccount.Role.ADMIN:
            values["stage"] = "SECURITY_CODE"
            challenge_id = _new_challenge("password-reset", values)
            return Response(
                {
                    "challengeId": challenge_id,
                    "expiresInSeconds": CHALLENGE_TTL_SECONDS,
                    "role": role,
                    "next": "SECURITY_CODE",
                }
            )
        code = "{:06d}".format(secrets.randbelow(1_000_000))
        values.update({"stage": "CAPTCHA", "digest": _captcha_digest(code)})
        challenge_id = _new_challenge("password-reset", values)
        return Response(
            {
                "challengeId": challenge_id,
                "challengeCode": code,
                "expiresInSeconds": CHALLENGE_TTL_SECONDS,
                "role": role,
            }
        )


class PasswordResetCaptchaView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = PasswordResetSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid or expired verification challenge", status.HTTP_401_UNAUTHORIZED)
        data = serializer.validated_data
        challenge = _get_challenge("password-reset", data["challengeId"])
        if (
            challenge is None
            or challenge["role"] != UserAccount.Role.STUDENT
            or challenge["stage"] != "CAPTCHA"
            or challenge["attempts"] >= 5
        ):
            _consume_challenge("password-reset", data["challengeId"])
            return _error("Invalid or expired verification challenge", status.HTTP_401_UNAUTHORIZED)
        if not hmac.compare_digest(challenge["digest"], _captcha_digest(data["code"])):
            challenge["attempts"] += 1
            cache.set(
                _challenge_key("password-reset", data["challengeId"]),
                challenge,
                timeout=CHALLENGE_TTL_SECONDS,
            )
            return _error("Invalid or expired verification challenge", status.HTTP_401_UNAUTHORIZED)
        challenge["stage"] = "READY"
        challenge["attempts"] = 0
        cache.set(
            _challenge_key("password-reset", data["challengeId"]),
            challenge,
            timeout=CHALLENGE_TTL_SECONDS,
        )
        return Response({"next": "PASSWORD"})


class PasswordResetAdminSecurityView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = AdminChallengeSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid recovery step")
        data = serializer.validated_data
        challenge = _get_challenge("password-reset", data["challengeId"])
        if (
            challenge is None
            or challenge["role"] != UserAccount.Role.ADMIN
            or challenge["email"] != ADMIN_EMAIL
            or challenge["stage"] != "SECURITY_CODE"
        ):
            return _error("Invalid recovery step")
        user = UserAccount.objects.filter(
            email__iexact=challenge["email"], role=UserAccount.Role.ADMIN, active=True
        ).first()
        if user is None or not user.security_code_hash or not verify_password(
            data["securityCode"], user.security_code_hash
        ):
            challenge["attempts"] += 1
            if challenge["attempts"] >= 5:
                _consume_challenge("password-reset", data["challengeId"])
            else:
                cache.set(
                    _challenge_key("password-reset", data["challengeId"]),
                    challenge,
                    timeout=CHALLENGE_TTL_SECONDS,
                )
            return _error("Invalid Admin security code", status.HTTP_401_UNAUTHORIZED)
        challenge["stage"] = "READY"
        challenge["attempts"] = 0
        cache.set(
            _challenge_key("password-reset", data["challengeId"]),
            challenge,
            timeout=CHALLENGE_TTL_SECONDS,
        )
        return Response({"next": "PASSWORD"})


class PasswordResetRegenerateView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        challenge_id = request.data.get("challengeId")
        challenge = _get_challenge("password-reset", challenge_id)
        if challenge and challenge["role"] == UserAccount.Role.ADMIN:
            return _error("Invalid recovery step")
        if (
            challenge is None
            or challenge["role"] != UserAccount.Role.STUDENT
            or challenge["stage"] != "CAPTCHA"
        ):
            return _error("Challenge expired", status.HTTP_410_GONE)
        code = "{:06d}".format(secrets.randbelow(1_000_000))
        challenge.update({"digest": _captcha_digest(code), "attempts": 0})
        cache.set(
            _challenge_key("password-reset", challenge_id),
            challenge,
            timeout=CHALLENGE_TTL_SECONDS,
        )
        return Response({"challengeCode": code, "expiresInSeconds": CHALLENGE_TTL_SECONDS})


class PasswordResetCompleteView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = PasswordResetCompleteSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid password reset request")
        data = serializer.validated_data
        if data["newPassword"] != data["confirmPassword"]:
            return _error("Passwords do not match")
        challenge = _get_challenge("password-reset", data["challengeId"])
        if challenge is None or challenge["stage"] != "READY":
            return _error(
                "Recovery challenge expired or incomplete", status.HTTP_410_GONE
            )
        if challenge["role"] == UserAccount.Role.ADMIN and challenge["email"] != ADMIN_EMAIL:
            return _error("Invalid Admin Email ID")
        user = UserAccount.objects.filter(
            email__iexact=challenge["email"], active=True
        ).first()
        if user is None:
            return _error("Account not found", status.HTTP_404_NOT_FOUND)
        user.password_hash = hash_password(data["newPassword"])
        user.auth_token_version = str(uuid.uuid4())
        update_fields = ["password_hash", "auth_token_version"]
        if user.role == UserAccount.Role.ADMIN:
            user.must_change_password = False
            update_fields.append("must_change_password")
        user.save(update_fields=update_fields)
        _consume_challenge("password-reset", data["challengeId"])
        return Response({"message": "Password reset successfully"})


class AuthMeView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = request.user
        return Response(
            {
                "name": ADMIN_DISPLAY_NAME if user.role == UserAccount.Role.ADMIN else user.name,
                "email": user.email,
                "role": user.role,
                "mustChangeCredentials": _must_change_admin_credentials(user),
            }
        )


class LogoutView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        request.user.auth_token_version = str(uuid.uuid4())
        request.user.save(update_fields=("auth_token_version",))
        request.session.flush()
        return Response({"message": "Signed out successfully"})


class WebSessionView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        user = request.user
        token_expiry = datetime.fromtimestamp(
            request.auth["exp"], tz=datetime_timezone.utc
        )
        expires_at = token_expiry
        if user.role == UserAccount.Role.STUDENT:
            expires_at = min(expires_at, timezone.now() + timedelta(minutes=30))

        request.session.flush()
        request.session["user_id"] = user.pk
        request.session["role"] = user.role
        request.session["auth_token_version"] = user.auth_token_version
        request.session["expires_at"] = int(expires_at.timestamp())
        request.session.set_expiry(
            max(1, int((expires_at - timezone.now()).total_seconds()))
        )
        return Response({"expiresAt": expires_at.isoformat()})


class StudentProfileView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.role != UserAccount.Role.STUDENT:
            return _error("Student access required", status.HTTP_403_FORBIDDEN)
        user = request.user
        return Response(
            {
                "name": user.name,
                "srNumber": user.sr_number or "",
                "email": user.email,
                "branch": _format_branch(user.branch),
                "registrationDate": user.registration_date.isoformat(),
                "status": "Active" if user.active else "Inactive",
            }
        )


class StudentPasswordView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        if request.user.role != UserAccount.Role.STUDENT:
            return _error("Student access required", status.HTTP_403_FORBIDDEN)
        serializer = StudentPasswordChangeSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid password change request")
        data = serializer.validated_data
        if not _verify_captcha(data["captchaChallengeId"], data["captchaCode"]):
            return _error("CAPTCHA expired or invalid", status.HTTP_410_GONE)
        if data["newPassword"] != data["confirmPassword"]:
            return _error("New passwords do not match")
        if not verify_password(data["currentPassword"], request.user.password_hash):
            return _error("Current password is incorrect", status.HTTP_401_UNAUTHORIZED)
        request.user.password_hash = hash_password(data["newPassword"])
        request.user.save(update_fields=("password_hash",))
        return Response({"message": "Password changed successfully"})


class AdminSecurityCodeView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        serializer = AdminSecurityCodeChangeSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid security code change request")
        data = serializer.validated_data
        if not _verify_captcha(
            data["captchaChallengeId"],
            data["captchaCode"],
            purpose=("GENERAL", "ADMIN_SECURITY_CODE_CHANGE"),
            email=request.user.email,
        ):
            return _error("CAPTCHA expired or invalid", status.HTTP_410_GONE)
        if data["newCode"] != data["confirmNewCode"]:
            return _error("New security codes do not match")
        if data["newCode"] == data["currentCode"]:
            return _error("New security code must be different")
        with transaction.atomic():
            user = UserAccount.objects.select_for_update().get(pk=request.user.pk)
            if _admin_credential_attempts_limited(user, "SECURITY_CODE"):
                return _error(
                    "Too many credential change attempts. Try again later.",
                    status.HTTP_429_TOO_MANY_REQUESTS,
                )
            if not verify_password(data["password"], user.password_hash):
                _record_admin_credential_failure(user, "SECURITY_CODE")
                return _error("Invalid current password", status.HTTP_401_UNAUTHORIZED)
            if not user.security_code_hash or not verify_password(
                data["currentCode"], user.security_code_hash
            ):
                _record_admin_credential_failure(user, "SECURITY_CODE")
                return _error(
                    "Invalid current security code", status.HTTP_401_UNAUTHORIZED
                )
            user.security_code_hash = hash_password(data["newCode"])
            user.must_change_security_code = False
            user.auth_token_version = str(uuid.uuid4())
            token = _issue_token(user)
            user.save(update_fields=(
                "security_code_hash",
                "must_change_security_code",
                "auth_token_version",
            ))
            AuditEvent.objects.create(
                action="ADMIN_SECURITY_CODE_CHANGED",
                actor=user.email,
                details="Administrator security code changed.",
            )
        return Response(
            {
                "message": "Admin security code changed",
                "mustChangeCredentials": _must_change_admin_credentials(user),
                "token": token,
            }
        )


class AdminPasswordView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        serializer = AdminPasswordChangeSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Invalid Admin password change request")
        data = serializer.validated_data
        if not _verify_captcha(
            data["captchaChallengeId"],
            data["captchaCode"],
            purpose=("GENERAL", "ADMIN_PASSWORD_CHANGE"),
            email=request.user.email,
        ):
            return _error("CAPTCHA expired or invalid", status.HTTP_410_GONE)
        if data["newPassword"] != data["confirmPassword"]:
            return _error("New passwords do not match")
        with transaction.atomic():
            user = UserAccount.objects.select_for_update().get(pk=request.user.pk)
            if _admin_credential_attempts_limited(user, "PASSWORD"):
                return _error(
                    "Too many credential change attempts. Try again later.",
                    status.HTTP_429_TOO_MANY_REQUESTS,
                )
            if not verify_password(
                data["currentPassword"], user.password_hash
            ) or not user.security_code_hash or not verify_password(
                data["securityCode"], user.security_code_hash
            ):
                _record_admin_credential_failure(user, "PASSWORD")
                return _error(
                    "Invalid current credentials", status.HTTP_401_UNAUTHORIZED
                )
            user.password_hash = hash_password(data["newPassword"])
            user.must_change_password = False
            user.auth_token_version = str(uuid.uuid4())
            token = _issue_token(user)
            user.save(update_fields=(
                "password_hash",
                "must_change_password",
                "auth_token_version",
            ))
            AuditEvent.objects.create(
                action="ADMIN_PASSWORD_CHANGED",
                actor=user.email,
                details="Administrator password changed.",
            )
        return Response(
            {
                "message": "Admin password changed successfully",
                "mustChangeCredentials": _must_change_admin_credentials(user),
                "token": token,
            }
        )


class AdminStudentStatisticsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        students = UserAccount.objects.filter(role=UserAccount.Role.STUDENT)
        branches = {}
        branch_counts = students.values("branch").annotate(total=Count("pk"))
        for branch, count in branch_counts.values_list("branch", "total"):
            normalized = _normalize_branch(branch)
            branches[normalized] = branches.get(normalized, 0) + count
        recent = students.order_by("-registration_date")[:10]
        counts = students.aggregate(
            student_total=Count("pk"),
            active_total=Count("pk", filter=Q(active=True)),
            inactive_total=Count("pk", filter=Q(active=False)),
        )
        return Response(
            {
                "total": counts["student_total"],
                "active": counts["active_total"],
                "inactive": counts["inactive_total"],
                "branches": branches,
                "recentRegistrations": [_safe_student(user) for user in recent],
            }
        )


class AdminStudentSearchView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        sr_number = request.query_params.get("srNumber", "")
        if not re.fullmatch(r"UP[0-9]{6}", sr_number):
            return _error("SR number must be UP followed by exactly 6 digits")
        student = UserAccount.objects.filter(
            sr_number=sr_number, role=UserAccount.Role.STUDENT
        ).first()
        if student is None:
            return _error("Student not found", status.HTTP_404_NOT_FOUND)
        return Response(_safe_student(student))


class AdminStudentDirectorySearchView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        query = request.query_params.get("q", "").strip()
        students = UserAccount.objects.filter(role=UserAccount.Role.STUDENT)
        if query:
            students = students.filter(
                Q(name__icontains=query)
                | Q(sr_number__icontains=query)
                | Q(email__icontains=query)
                | Q(branch__icontains=query)
            )
        students = students.order_by("name", "sr_number")[:50]
        return Response({"results": [_safe_student(student) for student in students]})


class AdminStudentLookupView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        query = request.query_params.get("identifier", "").strip()
        if re.fullmatch(r"UP[0-9]{6}", query):
            student = UserAccount.objects.filter(sr_number=query).first()
            matches = [student] if student else []
        elif re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", query):
            student = UserAccount.objects.filter(email__iexact=query).first()
            matches = [student] if student else []
        elif query:
            matches = list(
                UserAccount.objects.filter(
                    role=UserAccount.Role.STUDENT, name__icontains=query
                )[:2]
            )
        else:
            return _error("Enter a student name, SR number or email address")
        matches = [student for student in matches if student and student.role == "STUDENT"]
        if len(matches) > 1:
            return _error("Multiple students match that name", status.HTTP_409_CONFLICT)
        if not matches:
            return _error("Student not found", status.HTTP_404_NOT_FOUND)
        student = matches[0]
        if not student.active:
            return _error("Student account is inactive", status.HTTP_409_CONFLICT)
        return Response(
            {
                "name": student.name,
                "srNumber": student.sr_number or "",
                "email": student.email,
                "branch": _normalize_branch(student.branch),
                "status": "Active",
            }
        )


class AdminStudentNameView(APIView):
    permission_classes = (IsAuthenticated,)

    def put(self, request, sr_number):
        if request.user.role != UserAccount.Role.ADMIN:
            return _error("Admin access required", status.HTTP_403_FORBIDDEN)
        if not re.fullmatch(r"UP[0-9]{6}", sr_number):
            return _error("SR number must be UP followed by exactly 6 digits")
        serializer = StudentNameSerializer(data=request.data)
        if not serializer.is_valid():
            return _error("Name must contain letters and normal spaces only")
        student = UserAccount.objects.filter(
            sr_number=sr_number, role=UserAccount.Role.STUDENT
        ).first()
        if student is None:
            return _error("Student not found", status.HTTP_404_NOT_FOUND)
        previous = student.name
        student.name = serializer.validated_data["name"].strip()
        student.save(update_fields=("name",))
        AuditEvent.objects.create(
            action="STUDENT_NAME_UPDATED",
            actor=request.user.email,
            details="SR {} name changed from {} to {}".format(
                sr_number, previous, student.name
            ),
        )
        return Response(
            {"message": "Student name updated", "student": _safe_student(student)}
        )
