from datetime import timedelta
from functools import wraps
from ipaddress import ip_address
from math import ceil
from sqlite3 import SQLITE_LOCKED
from time import sleep
from unicodedata import normalize

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import OperationalError, connection, models, transaction
from django.shortcuts import render
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.deprecation import MiddlewareMixin

from .models import LoginAttemptBucket


LOGIN_VIEWS = {"login", "admin:login"}
WINDOW = timedelta(minutes=15)
ACCOUNT_LIMIT = 20
SOURCE_LIMIT = 50
PAIR_LIMIT = 5


def _parse_ip(raw):
    if not raw or "%" in raw:
        return None
    try:
        return ip_address(raw)
    except ValueError:
        return None


def _source_ip(request):
    peer = _parse_ip(request.META.get("REMOTE_ADDR"))
    if peer in settings.LOGIN_TRUSTED_PROXY_IPS:
        client = _parse_ip(request.META.get("HTTP_X_REAL_IP"))
        if client is None:
            raise ImproperlyConfigured(
                "Доверенный прокси не передал корректный X-Real-IP; настройте Nginx на перезапись заголовка."
            )
        return client
    if peer and (settings.DEBUG or not peer.is_loopback):
        return peer
    if peer and peer.is_loopback:
        raise ImproperlyConfigured(
            "Адрес прокси из REMOTE_ADDR отсутствует в DJANGO_LOGIN_TRUSTED_PROXY_IPS."
        )
    return None


def _bucket_key(scope, *values):
    return salted_hmac(f"workout.login.{scope}", "\x1f".join(values), algorithm="sha256").hexdigest()


def _attempt_limits(request, username):
    limits = {_bucket_key("account", username): ACCOUNT_LIMIT}
    source = _source_ip(request)
    if source is not None:
        address = str(getattr(source, "ipv4_mapped", None) or source)
        limits[_bucket_key("source", address)] = SOURCE_LIMIT
        limits[_bucket_key("pair", address, username)] = PAIR_LIMIT
    return limits


def _retry_table_lock(operation):
    @wraps(operation)
    def run(*args):
        for delay in (0.02, 0.05, 0.1, None):
            try:
                return operation(*args)
            except OperationalError as error:
                code = getattr(error.__cause__, "sqlite_errorcode", 0)
                if delay is None or connection.vendor != "sqlite" or code & 0xFF != SQLITE_LOCKED:
                    raise
                sleep(delay)
    return run


@_retry_table_lock
def _reserve_attempt(limits):
    # SQLite uses BEGIN IMMEDIATE in settings, so concurrent requests reserve
    # their slots before any of them can start checking a password.
    with transaction.atomic():
        now = timezone.now()
        active = {
            bucket.pk: bucket
            for bucket in LoginAttemptBucket.objects.select_for_update().filter(
                pk__in=limits, expires_at__gt=now,
            ).order_by("pk")
        }
        blocked_until = max(
            (bucket.expires_at for key, bucket in active.items() if bucket.count >= limits[key]),
            default=None,
        )
        if blocked_until is not None:
            return ceil((blocked_until - now).total_seconds()), []

        expired = LoginAttemptBucket.objects.filter(expires_at__lte=now).order_by("expires_at").values("pk")[:200]
        LoginAttemptBucket.objects.filter(pk__in=expired).delete()
        buckets = [
            active.get(key) or LoginAttemptBucket(key=key, expires_at=now + WINDOW)
            for key in limits
        ]
        for bucket in buckets:
            bucket.count += 1
        LoginAttemptBucket.objects.bulk_create(
            buckets, update_conflicts=True, unique_fields=["key"], update_fields=["count", "expires_at"],
        )
        return 0, buckets


@_retry_table_lock
def _release_successful_attempt(buckets):
    current_window = models.Q()
    for bucket in buckets:
        current_window |= models.Q(pk=bucket.pk, expires_at=bucket.expires_at)
    LoginAttemptBucket.objects.filter(current_window, count__gt=0).update(count=models.F("count") - 1)


class LoginThrottleMiddleware(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        route = request.resolver_match.view_name
        if request.method != "POST" or route not in LOGIN_VIEWS:
            return None
        if route == "login" and request.user.is_authenticated:
            return None

        username = request.POST.get("username", "").strip()
        password = request.POST.get("password")
        user_model = get_user_model()
        max_length = user_model._meta.get_field(user_model.USERNAME_FIELD).max_length
        if not username or len(username) > max_length or not password:
            return None

        retry_after, buckets = _reserve_attempt(_attempt_limits(request, normalize("NFKC", username).casefold()))
        if retry_after:
            response = render(request, "workout/login.html", {"login_rate_limited": True}, status=429)
            response["Retry-After"] = str(retry_after)
            response["Cache-Control"] = "no-store"
            return response

        request.login_attempt_buckets = buckets
        return None

    def process_response(self, request, response):
        buckets = getattr(request, "login_attempt_buckets", ())
        if buckets and response.status_code == 302 and request.user.is_authenticated:
            _release_successful_attempt(buckets)
        return response
