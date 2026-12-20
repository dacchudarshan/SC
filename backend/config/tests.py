import os
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
from django.contrib.staticfiles.finders import find as find_static
from django.db import OperationalError
from django.template.loader import render_to_string
from django.urls import resolve
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from config import urls as config_urls
from lockers.models import UserAccount


class HealthViewTests(SimpleTestCase):
    def setUp(self):
        config_urls._health_probe_success_expires_at = 0.0
        self.connection = MagicMock()

    def tearDown(self):
        config_urls._health_probe_success_expires_at = 0.0

    def test_health_returns_ok_when_database_query_succeeds(self):
        with patch("config.urls.connections", {"default": self.connection}):
            response = self.client.get("/api/health/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.connection.cursor.return_value.__enter__.return_value.execute.assert_called_once_with(
            "SELECT 1"
        )

    def test_successful_database_probe_is_reused_briefly(self):
        with patch("config.urls.connections", {"default": self.connection}):
            first = self.client.get("/api/health/")
            second = self.client.get("/api/health/")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.connection.cursor.assert_called_once_with()

    def test_health_returns_service_unavailable_when_database_query_fails(self):
        self.connection.cursor.side_effect = OperationalError("database unavailable")

        with (
            patch("config.urls.connections", {"default": self.connection}),
            self.assertLogs("config.urls", level="ERROR"),
        ):
            response = self.client.get("/api/health/")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"status": "unhealthy", "database": "unavailable"},
        )


class TemplateRouteTests(SimpleTestCase):
    def test_home_redirects_to_django_template_login(self):
        response = self.client.get("/")

        self.assertRedirects(response, "/login", fetch_redirect_response=False)

    def test_login_and_registration_use_shared_template_and_static_assets(self):
        login = self.client.get("/login")
        registration = self.client.get("/register/student")

        self.assertEqual(login.status_code, 200)
        self.assertContains(login, 'data-admin-login')
        self.assertContains(login, 'data-student-login')
        self.assertContains(login, 'role="group"')
        self.assertContains(login, 'Admin Login')
        self.assertContains(login, 'data-role-select="ADMIN"')
        self.assertContains(login, 'data-role-select="STUDENT"')
        self.assertNotContains(login, 'login-form-card')
        self.assertContains(registration, 'data-student-registration')
        self.assertIsNotNone(find_static("css/app.css"))
        self.assertIsNotNone(find_static("images/jss-stu-logo.png"))

    def test_admin_live_sensor_route_precedes_django_admin_route(self):
        self.assertEqual(resolve("/admin/live-sensors").func.__name__, "admin_live_sensors")
        response = self.client.get("/admin/live-sensors")

        self.assertRedirects(
            response,
            "/login?role=admin",
            fetch_redirect_response=False,
        )

    def test_role_dashboard_routes_reject_anonymous_requests(self):
        admin = self.client.get("/admin/dashboard")
        student = self.client.get("/student/dashboard")

        self.assertRedirects(admin, "/login?role=admin", fetch_redirect_response=False)
        self.assertRedirects(student, "/login?role=student", fetch_redirect_response=False)

    def test_invalid_recovery_roles_return_not_found(self):
        self.assertEqual(self.client.get("/forgot/guest").status_code, 404)
        self.assertEqual(self.client.get("/access-expired/guest").status_code, 404)

    def test_admin_header_uses_canonical_branding_for_stale_account_name(self):
        request = SimpleNamespace(
            portal_user=SimpleNamespace(name="SLDLS Presentation Admin")
        )
        html = render_to_string(
            "portal/base.html",
            {
                "request": request,
                "required_role": "ADMIN",
                "navigation": [],
            },
        )

        self.assertIn(
            '<b data-user-name>JSSSTU CAMPUS ADMIN</b>',
            html,
        )
        self.assertIn('<div class="avatar" data-user-initial>J</div>', html)
        self.assertNotIn("SLDLS Presentation Admin", html)

    def test_student_header_keeps_the_student_account_name(self):
        request = SimpleNamespace(
            portal_user=SimpleNamespace(name="Student Example")
        )
        html = render_to_string(
            "portal/base.html",
            {
                "request": request,
                "required_role": "STUDENT",
                "navigation": [],
            },
        )

        self.assertIn('<b data-user-name>Student Example</b>', html)


class TemplateSessionProtectionTests(TestCase):
    jwt_secret = "template-session-test-secret-that-is-long-enough"

    def setUp(self):
        self.environment = patch.dict(os.environ, {"APP_JWT_SECRET": self.jwt_secret})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.admin = UserAccount.objects.create(
            email="template-admin@example.test",
            password_hash="unused",
            name="Template Admin",
            role=UserAccount.Role.ADMIN,
        )
        self.student = UserAccount.objects.create(
            email="template-student@example.test",
            password_hash="unused",
            name="Template Student",
            role=UserAccount.Role.STUDENT,
            sr_number="UP123456",
        )

    def _token(self, user):
        now = int(timezone.now().timestamp())
        return jwt.encode(
            {
                "sub": user.email,
                "role": user.role,
                "authTokenVersion": str(user.auth_token_version),
                "iat": now,
                "exp": now + 8 * 60 * 60,
            },
            self.jwt_secret,
            algorithm="HS256",
        )

    def _create_web_session(self, user):
        return self.client.post(
            "/api/auth/web-session",
            data={},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self._token(user)}",
        )

    def test_portal_redirects_anonymous_requests_and_web_session_requires_jwt(self):
        self.assertRedirects(
            self.client.get("/admin/dashboard"),
            "/login?role=admin",
            fetch_redirect_response=False,
        )

        response = self.client.post(
            "/api/auth/web-session",
            data={},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_web_session_allows_matching_role_and_denies_another_role(self):
        response = self._create_web_session(self.admin)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)
        self.assertContains(self.client.get("/admin/live-sensors"), "LOCKER ID")

        self._create_web_session(self.student)
        self.assertRedirects(
            self.client.get("/admin/dashboard"),
            "/access-denied",
            fetch_redirect_response=False,
        )

    def test_admin_data_pages_render_with_admin_session_and_reject_students(self):
        pages = {
            "/admin/students": "admin-students",
            "/admin/lockers": "admin-lockers",
            "/admin/parcels": "admin-parcels",
            "/admin/alerts": "admin-alerts",
            "/admin/analytics": "admin-analytics",
            "/admin/history": "admin-history",
            "/admin/activity": "admin-activity",
        }
        self._create_web_session(self.admin)
        for path, page in pages.items():
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f'data-portal-data-page="{page}"')
                self.assertContains(response, "js/portal-pages.js")
                self.assertContains(response, "js/portal-preferences.js")
                if page == "admin-lockers":
                    self.assertContains(response, "data-locker-three-scene")
                    self.assertContains(response, "data-locker-three-controls")
                    self.assertContains(response, "data-locker-rows")
                    self.assertContains(response, "generated/locker-three-view.js")

        for path in pages:
            with self.subTest(path=path, role="STUDENT"):
                self._create_web_session(self.student)
                self.assertRedirects(
                    self.client.get(path),
                    "/access-denied",
                    fetch_redirect_response=False,
                )

    def test_student_data_pages_render_with_student_session_and_reject_admins(self):
        pages = {
            "/student/parcels": "student-parcels",
            "/student/collection": "student-collection",
            "/student/history": "student-history",
            "/student/settings": "student-settings",
        }
        self._create_web_session(self.student)
        for path, page in pages.items():
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f'data-portal-data-page="{page}"')
                self.assertContains(response, "js/portal-pages.js")
                self.assertContains(response, "js/portal-preferences.js")
                self.assertContains(response, "js/student-notifications.js")

        for path in pages:
            with self.subTest(path=path, role="ADMIN"):
                self._create_web_session(self.admin)
                self.assertRedirects(
                    self.client.get(path),
                    "/access-denied",
                    fetch_redirect_response=False,
                )

    def test_revoked_and_expired_web_sessions_are_rejected(self):
        self._create_web_session(self.admin)
        self.admin.auth_token_version = "revoked-session-version"
        self.admin.save(update_fields=("auth_token_version",))
        self.assertRedirects(
            self.client.get("/admin/dashboard"),
            "/access-denied",
            fetch_redirect_response=False,
        )

        self._create_web_session(self.student)
        expiry = self.client.session["expires_at"]
        with patch("config.template_views.time", SimpleNamespace(time=lambda: expiry + 1)):
            self.assertRedirects(
                self.client.get("/student/dashboard"),
                "/access-expired/student",
                fetch_redirect_response=False,
            )

    def test_admin_with_forced_credential_change_is_limited_to_settings(self):
        self.admin.must_change_password = True
        self.admin.save(update_fields=("must_change_password",))
        self.assertEqual(self._create_web_session(self.admin).status_code, 200)
        self.assertRedirects(
            self.client.get("/admin/dashboard"),
            "/admin/settings",
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.get("/admin/settings").status_code, 200)

    def test_student_web_session_expires_within_thirty_minutes(self):
        response = self._create_web_session(self.student)

        self.assertEqual(response.status_code, 200)
        expires_at = response.json()["expiresAt"]
        session_expiry = int(datetime.fromisoformat(expires_at).timestamp())
        remaining = session_expiry - int(timezone.now().timestamp())
        self.assertGreater(remaining, 0)
        self.assertLessEqual(remaining, 30 * 60)
