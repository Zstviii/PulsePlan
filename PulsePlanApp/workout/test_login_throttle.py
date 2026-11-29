from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import SESSION_KEY, get_user_model
from django.core import mail
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from .login_throttle import ACCOUNT_LIMIT, PAIR_LIMIT, SOURCE_LIMIT, WINDOW, _reserve_attempt
from .models import LoginAttemptBucket


@override_settings(
    LOGIN_TRUSTED_PROXY_IPS=set(),
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class LoginThrottleTests(TestCase):
    source = "192.0.2.1"
    password = "Fixture-Waterwheel-413!"

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="login_qa", email="login-qa@example.com", password=cls.password, is_staff=True,
        )

    def login(self, *, username=None, password="wrong", source=None, route="login", **headers):
        data = {"username": username or self.user.username, "password": password}
        if route == "admin:login":
            data["next"] = reverse("admin:index")
        return self.client.post(
            reverse(route),
            data,
            REMOTE_ADDR=source or self.source,
            **headers,
        )

    def test_pair_limit_rejects_before_password_check_and_expires(self):
        now = datetime(2026, 11, 29, 8, tzinfo=timezone.utc)
        with patch("workout.login_throttle.timezone.now", return_value=now) as clock:
            for _ in range(PAIR_LIMIT):
                self.assertEqual(self.login().status_code, 200)

            clock.return_value = now + timedelta(seconds=3)
            with patch("django.contrib.auth.forms.authenticate") as authenticate:
                blocked = self.login(password=self.password)
                authenticate.assert_not_called()

            self.assertContains(blocked, "Слишком много попыток входа.", status_code=429)
            self.assertContains(blocked, reverse("password_reset"), status_code=429)
            self.assertEqual(blocked["Retry-After"], str(int(WINDOW.total_seconds()) - 3))
            self.assertIn("no-store", blocked["Cache-Control"])
            self.assertNotIn(SESSION_KEY, self.client.session)

            clock.return_value = now + WINDOW
            self.assertRedirects(self.login(password=self.password), reverse("dashboard"))
            self.assertIn(SESSION_KEY, self.client.session)

    def test_successful_logins_do_not_consume_limit(self):
        for _ in range(PAIR_LIMIT + 1):
            self.assertRedirects(self.login(password=self.password), reverse("dashboard"))
            self.client.post(reverse("logout"))
        self.assertFalse(LoginAttemptBucket.objects.filter(count__gt=0).exists())

    def test_public_and_admin_login_share_the_pair_limit(self):
        for index in range(PAIR_LIMIT):
            route = "login" if index % 2 else "admin:login"
            self.assertEqual(self.login(route=route).status_code, 200)
        self.assertEqual(self.login(route="admin:login", password=self.password).status_code, 429)
        self.assertEqual(self.login().status_code, 429)
        clean_login = self.login(route="admin:login", source="192.0.2.2", password=self.password)
        self.assertRedirects(clean_login, reverse("admin:index"))

    def test_account_limit_groups_name_variants_across_sources(self):
        for index in range(ACCOUNT_LIMIT):
            username = " ＬＯＧＩＮ_ＱＡ " if index % 2 else self.user.username
            self.assertEqual(self.login(username=username, source=f"192.0.2.{index + 1}").status_code, 200)
        self.assertEqual(self.login(source="192.0.2.250", password=self.password).status_code, 429)

    def test_source_limit_applies_to_different_usernames(self):
        for index in range(SOURCE_LIMIT):
            self.assertEqual(self.login(username=f"unknown_{index}").status_code, 200)
        self.assertEqual(self.login(password=self.password).status_code, 429)
        self.assertRedirects(
            self.login(password=self.password, source="192.0.2.2"),
            reverse("dashboard"),
        )

    @override_settings(LOGIN_TRUSTED_PROXY_IPS={ip_address("127.0.0.1")})
    def test_only_the_trusted_proxy_supplies_the_client_address(self):
        for _ in range(PAIR_LIMIT):
            self.login(source="127.0.0.1", HTTP_X_REAL_IP="192.0.2.80")
        self.assertEqual(
            self.login(source="127.0.0.1", HTTP_X_REAL_IP="192.0.2.80", password=self.password).status_code,
            429,
        )
        self.assertRedirects(
            self.login(source="127.0.0.1", HTTP_X_REAL_IP="192.0.2.81", password=self.password),
            reverse("dashboard"),
        )
        self.client.post(reverse("logout"))

        for index in range(PAIR_LIMIT):
            self.login(HTTP_X_REAL_IP=f"192.0.2.{100 + index}")
        self.assertEqual(
            self.login(HTTP_X_REAL_IP="192.0.2.200", password=self.password).status_code,
            429,
        )

    def test_get_incomplete_form_and_failed_csrf_do_not_consume_limit(self):
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:login")).status_code, 200)
        self.assertEqual(self.login(password="").status_code, 200)
        denied = Client(enforce_csrf_checks=True).post(
            reverse("login"), {"username": self.user.username, "password": "wrong"}, REMOTE_ADDR=self.source,
        )
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(LoginAttemptBucket.objects.exists())

    @override_settings(DEBUG=False)
    def test_unconfigured_loopback_proxy_keeps_the_account_limit(self):
        for _ in range(ACCOUNT_LIMIT):
            self.assertEqual(self.login(source="127.0.0.1").status_code, 200)
        self.assertEqual(self.login(source="127.0.0.1", password=self.password).status_code, 429)

    def test_password_reset_can_send_email_during_login_limit(self):
        for _ in range(PAIR_LIMIT):
            self.login()
        self.assertEqual(self.login().status_code, 429)

        response = self.client.post(
            reverse("password_reset"), {"email": self.user.email}, REMOTE_ADDR=self.source,
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(mail.outbox[0].to, [self.user.email])


class ConcurrentLoginAttemptsTests(TransactionTestCase):
    def test_parallel_reservations_cannot_exceed_the_limit(self):
        key = "concurrent-login-test"
        limits = {key: 1}
        ready = Barrier(4, timeout=10)

        def reserve(_):
            try:
                ready.wait()
                retry_after, _ = _reserve_attempt(limits)
                return bool(retry_after)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            blocked = list(pool.map(reserve, range(4)))

        self.assertCountEqual(blocked, [False, True, True, True])
        self.assertEqual(LoginAttemptBucket.objects.get(pk=key).count, 1)
