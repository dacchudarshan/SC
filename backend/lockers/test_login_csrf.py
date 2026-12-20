import re

from django.test import Client, SimpleTestCase


class LoginCsrfTests(SimpleTestCase):
    def test_admin_login_sets_csrf_cookie_and_accepts_tokenized_post(self):
        client = Client(enforce_csrf_checks=True)
        response = client.get("/login?role=admin", HTTP_HOST="127.0.0.1")

        self.assertEqual(response.status_code, 200)
        self.assertIn("csrftoken", response.cookies)
        token = re.search(
            rb'<meta name="csrf-token" content="([^"]+)"',
            response.content,
        )
        self.assertIsNotNone(token)

        rejected = Client(enforce_csrf_checks=True).post(
            "/login?role=admin",
            {},
            HTTP_HOST="127.0.0.1",
        )
        accepted = client.post(
            "/login?role=admin",
            {},
            HTTP_X_CSRFTOKEN=token.group(1).decode(),
            HTTP_HOST="127.0.0.1",
        )

        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(accepted.status_code, 200)

    def test_student_login_page_still_renders(self):
        response = Client().get(
            "/login?role=student",
            HTTP_HOST="127.0.0.1",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-student-login")
        self.assertContains(response, 'name="csrf-token"')
