"""Translate transient SQLite write contention into a retryable HTTP error."""
import logging
import sqlite3
from django.db import OperationalError, connection

logger = logging.getLogger(__name__)


class DatabaseBusyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if connection.vendor != 'sqlite' or not isinstance(exception, OperationalError):
            return None
        code = getattr(exception.__cause__, 'sqlite_errorcode', 0) or 0
        if (code & 0xFF) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and not any(
            token in str(exception).lower() for token in ('database is locked', 'database table is locked', 'database schema is locked')
        ):
            return None
        logger.warning('SQLite temporarily busy; request was not completed')
        # Avoid accessing request.user or rendering DB-backed context on a busy DB.
        from django.http import HttpResponse
        response = HttpResponse('База данных временно занята. Повторите действие через несколько секунд.', status=503, content_type='text/plain; charset=utf-8')
        response['Retry-After'] = '2'
        return response
