from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from threading import Barrier
from unittest.mock import patch

from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from django.db import OperationalError
from .login_throttle import _retry_table_lock

from django.contrib.auth import SESSION_KEY, get_user_model
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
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

    def test_untrusted_client_cannot_spoof_x_real_ip_to_rotate_sources(self):
        for index in range(PAIR_LIMIT):
            self.login(source="198.51.100.10", HTTP_X_REAL_IP=f"192.0.2.{index + 1}")

        blocked = self.login(
            source="198.51.100.10",
            HTTP_X_REAL_IP="192.0.2.200",
            password=self.password,
        )
        self.assertEqual(blocked.status_code, 429)

    def test_get_incomplete_form_and_failed_csrf_do_not_consume_limit(self):
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:login")).status_code, 200)
        self.assertEqual(self.login(password="").status_code, 200)
        denied = Client(enforce_csrf_checks=True).post(
            reverse("login"), {"username": self.user.username, "password": "wrong"}, REMOTE_ADDR=self.source,
        )
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(LoginAttemptBucket.objects.exists())

    @override_settings(DEBUG=False, LOGIN_TRUSTED_PROXY_IPS=set())
    def test_untrusted_loopback_proxy_fails_explicitly(self):
        with self.assertRaises(ImproperlyConfigured):
            self.login(source="127.0.0.1")

    @override_settings(LOGIN_TRUSTED_PROXY_IPS={ip_address("127.0.0.1")})
    def test_trusted_proxy_must_supply_a_valid_client_ip(self):
        for header in ({}, {"HTTP_X_REAL_IP": "not-an-ip"}):
            with self.subTest(header=header), self.assertRaises(ImproperlyConfigured):
                self.login(source="127.0.0.1", **header)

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


@override_settings(
    LOGIN_TRUSTED_PROXY_IPS=set(),
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class LoginThrottleEdgeCaseTests(TestCase):
    source = "192.0.2.10"
    password = "Fixture-Waterwheel-413!"

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="edge_qa", email="edge-qa@example.com", password=cls.password, is_staff=True,
        )

    def test_authenticated_user_post_to_login_does_not_consume_limit(self):
        """Авторизованный пользователь на /login/ не тратит попытки."""
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": "wrong"},
            REMOTE_ADDR=self.source,
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertFalse(LoginAttemptBucket.objects.exists())

    def test_oversized_or_whitespace_username_does_not_create_buckets(self):
        """Слишком длинный логин или логин из пробелов игнорируются middleware."""
        max_len = get_user_model()._meta.get_field("username").max_length
        too_long = "a" * (max_len + 1)

        for bad_username in ("   ", too_long):
            res = self.client.post(
                reverse("login"),
                {"username": bad_username, "password": "wrong"},
                REMOTE_ADDR=self.source,
            )
            self.assertEqual(res.status_code, 200)

        self.assertFalse(LoginAttemptBucket.objects.exists())

    def test_ipv4_mapped_ipv6_shares_limit_with_ipv4(self):
        """IPv4-mapped адрес (::ffff:192.0.2.10) учитывается в том же лимите, что и 192.0.2.10."""
        for _ in range(PAIR_LIMIT - 1):
            self.client.post(
                reverse("login"),
                {"username": self.user.username, "password": "wrong"},
                REMOTE_ADDR="192.0.2.10",
            )

        self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": "wrong"},
            REMOTE_ADDR="::ffff:192.0.2.10",
        )

        blocked = self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": self.password},
            REMOTE_ADDR="192.0.2.10",
        )
        self.assertEqual(blocked.status_code, 429)

    def test_zone_id_and_invalid_ip_fallback_to_account_limit_only(self):
        """IP с zone ID (fe80::1%eth0) или мусорный IP не падают и не создают source/pair бакетов."""
        for invalid_ip in ("fe80::1%eth0", "not-an-ip"):
            res = self.client.post(
                reverse("login"),
                {"username": self.user.username, "password": "wrong"},
                REMOTE_ADDR=invalid_ip,
            )
            self.assertEqual(res.status_code, 200)

        self.assertEqual(LoginAttemptBucket.objects.count(), 1)
        self.assertEqual(LoginAttemptBucket.objects.first().count, 2)

    def test_expired_buckets_are_cleaned_up_on_next_attempt(self):
        """Истёкшие записи в LoginAttemptBucket удаляются при следующей попытке входа."""
        past = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        LoginAttemptBucket.objects.create(key="expired-bucket-1", count=5, expires_at=past)
        LoginAttemptBucket.objects.create(key="expired-bucket-2", count=3, expires_at=past)

        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        with patch("workout.login_throttle.timezone.now", return_value=now):
            self.client.post(
                reverse("login"),
                {"username": self.user.username, "password": "wrong"},
                REMOTE_ADDR=self.source,
            )

        self.assertFalse(
            LoginAttemptBucket.objects.filter(key__in=["expired-bucket-1", "expired-bucket-2"]).exists()
        )

    def test_retry_table_lock_retries_only_sqlite_locked(self):
        """_retry_table_lock повторяет вызов при SQLITE_LOCKED и сразу падает на других ошибках."""
        calls = 0

        @_retry_table_lock
        def flaky_op():
            nonlocal calls
            calls += 1
            if calls < 3:
                cause = Exception("table locked")
                cause.sqlite_errorcode = SQLITE_LOCKED
                err = OperationalError("database table is locked")
                err.__cause__ = cause
                raise err
            return "ok"

        with patch("workout.login_throttle.sleep") as mocked_sleep:
            self.assertEqual(flaky_op(), "ok")
            self.assertEqual(calls, 3)
            self.assertEqual(mocked_sleep.call_count, 2)

        @_retry_table_lock
        def other_error_op():
            cause = Exception("busy")
            cause.sqlite_errorcode = SQLITE_BUSY
            err = OperationalError("database is busy")
            err.__cause__ = cause
            raise err

        with self.assertRaises(OperationalError):
            other_error_op()
