import calendar
import json
from datetime import date
from hashlib import sha256
from time import sleep
from urllib.parse import urlencode
from uuid import UUID, uuid4
from django import forms
from django.contrib import messages
from django.db import OperationalError, connection, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from ..forms import CALENDAR_MAX_DATE, CALENDAR_MIN_DATE
from ..models import CreateSubmission, Workout


def _parse_selected_date(raw_date: str | None) -> date:
    if raw_date:
        try:
            selected = date.fromisoformat(raw_date)
            if CALENDAR_MIN_DATE <= selected <= CALENDAR_MAX_DATE:
                return selected
        except (OverflowError, ValueError):
            pass
    return timezone.localdate()


def _parse_anchor_day(raw_day: str | None, fallback_day: int) -> int:
    if raw_day:
        try:
            val = int(raw_day)
            if 1 <= val <= 31:
                return val
        except ValueError:
            pass
    return fallback_day


def _normalize_view_mode(raw_mode: str | None) -> str:
    return raw_mode if raw_mode in {"week", "month"} else "week"


def _shift_month(target_date: date, delta_months: int, anchor_day: int | None = None) -> date:
    month_index = target_date.year * 12 + target_date.month - 1 + delta_months
    new_year, month_offset = divmod(month_index, 12)
    new_month = month_offset + 1
    if not 1 <= new_year <= 9999:
        return target_date
    _, max_day = calendar.monthrange(new_year, new_month)
    desired_day = anchor_day if anchor_day is not None else target_date.day
    shifted = date(new_year, new_month, min(desired_day, max_day))
    return shifted if CALENDAR_MIN_DATE <= shifted <= CALENDAR_MAX_DATE else target_date


def _dashboard_redirect(target_date: date, view_mode: str | None = None, anchor_day: int | None = None):
    params = {"date": target_date.isoformat()}
    if view_mode in {"week", "month"}:
        params["mode"] = view_mode
    if anchor_day is not None:
        params["day"] = anchor_day
    return redirect(f"{reverse('dashboard')}?{urlencode(params)}")


def _flash_form_errors(request, form) -> None:
    for field_errors in form.errors.values():
        for err in field_errors:
            messages.error(request, err)


def _get_user_workout(user, workout_id: int) -> Workout:
    return get_object_or_404(Workout, id=workout_id, user=user)


def _safe_csv_cell(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        return f"'{text}"
    return text


def _render_entry_form(request, form, title, selected_date, *, token=None, description=None):
    for name, field in form.fields.items():
        input_type = getattr(field.widget, "input_type", None)
        if form.has_error(name) and input_type in {"date", "time", "number"}:
            # Native date and number fields discard malformed strings on render.
            field.widget = forms.TextInput(attrs={"inputmode": "decimal"} if input_type == "number" else {})
        field.widget.attrs["class"] = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
    period = request.POST if request.method == "POST" else request.GET
    return render(request, "workout/entry_form.html", {
        "form": form,
        "heading": title,
        "description": description,
        "selected_date": selected_date,
        "view_mode": _normalize_view_mode(period.get("mode")),
        "anchor_day": _parse_anchor_day(period.get("day"), selected_date.day),
        "submission_token": token,
    })


def _add_model_errors(form, error):
    if hasattr(error, "error_dict"):
        for name, errors in error.error_dict.items():
            field = {"workout": "workout_id", "activity_date": "date"}.get(name, name)
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, error)


def _submission_key(request, form, valid):
    token = request.POST.get("submission_token")
    if "submission_token" in request.POST:
        try:
            parsed_token = UUID(token)
        except (ValueError, AttributeError):
            form.add_error(None, "Не удалось распознать отправку. Проверьте поля и отправьте форму ещё раз.")
            return None, uuid4()
        return parsed_token.hex if valid else None, parsed_token

    # Older clients omitted the token. Their exact payload still gets a stable key.
    payload = json.dumps({name: request.POST.get(name, "") for name in form.fields}, sort_keys=True)
    return sha256(payload.encode()).hexdigest() if valid else None, uuid4()


def _save_once(request, action, key, target_date, save):
    for attempt in range(5):
        try:
            with transaction.atomic():
                submission, created = CreateSubmission.objects.get_or_create(
                    user=request.user, action=action, key=key,
                    defaults={"redirect_date": target_date},
                )
                if created:
                    actual_date, notice = save()
                    if actual_date != submission.redirect_date:
                        submission.redirect_date = actual_date
                        submission.save(update_fields=["redirect_date"])
                else:
                    notice = "Эта отправка уже была обработана."
            messages.success(request, notice)
            return _dashboard_redirect(
                submission.redirect_date, request.POST.get("mode"), submission.redirect_date.day,
            )
        except OperationalError as error:
            if connection.vendor != "sqlite" or "locked" not in str(error).lower() or attempt == 4:
                raise
            sleep(0.05 * (attempt + 1))
