import calendar
from datetime import date, timedelta
from uuid import uuid4
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.shortcuts import render
from django.utils import timezone
from ..forms import CALENDAR_MAX_DATE, CALENDAR_MIN_DATE
from ..models import DailyCalories, Workout, WorkoutTemplate
from .common import _normalize_view_mode, _parse_anchor_day, _parse_selected_date, _shift_month


@login_required
def dashboard_view(request):
    selected_date = _parse_selected_date(request.GET.get("date"))
    anchor_day = _parse_anchor_day(request.GET.get("day"), selected_date.day)
    view_mode = _normalize_view_mode(request.GET.get("mode"))
    today = timezone.localdate()

    start_of_week = selected_date - timedelta(days=selected_date.weekday())
    end_of_week = start_of_week + timedelta(days=6)

    if view_mode == "month":
        cal = calendar.Calendar(firstweekday=0)
        month_weeks = cal.monthdatescalendar(selected_date.year, selected_date.month)
        range_start = month_weeks[0][0]
        range_end = month_weeks[-1][-1]
        prev_date = _shift_month(selected_date, -1, anchor_day)
        next_date = _shift_month(selected_date, 1, anchor_day)
    else:
        month_weeks = [[start_of_week + timedelta(days=i) for i in range(7)]]
        range_start = start_of_week
        range_end = end_of_week
        previous_week = selected_date - timedelta(days=7)
        following_week = selected_date + timedelta(days=7)
        prev_date = (
            previous_week
            if previous_week >= CALENDAR_MIN_DATE
            else selected_date
        )
        next_date = (
            following_week
            if following_week <= CALENDAR_MAX_DATE
            else selected_date
        )

    can_navigate_previous = prev_date != selected_date
    can_navigate_next = next_date != selected_date

    stats_range_start = min(range_start, start_of_week)
    stats_range_end = max(range_end, end_of_week)

    tz = timezone.get_current_timezone()
    dt_start = timezone.make_aware(
        timezone.datetime.combine(stats_range_start, timezone.datetime.min.time()), tz
    )
    dt_end = timezone.make_aware(
        timezone.datetime.combine(
            stats_range_end + timedelta(days=1), timezone.datetime.min.time()
        ),
        tz,
    )

    workouts_qs = (
        Workout.objects.filter(
            user=request.user,
            scheduled_at__gte=dt_start,
            scheduled_at__lt=dt_end,
        )
        .prefetch_related("exercises", "calorie_entries")
        .order_by("scheduled_at")
    )

    workouts_by_day: dict[date, list[Workout]] = {}
    for w in workouts_qs:
        w_date = timezone.localtime(w.scheduled_at).date()
        workouts_by_day.setdefault(w_date, []).append(w)

    calories_by_day_qs = (
        DailyCalories.for_user(request.user).filter(effective_date__range=(stats_range_start, stats_range_end))
        .filter(Q(workout__isnull=True) | Q(workout__status=Workout.Status.COMPLETED))
        .order_by().values("effective_date")
        .annotate(day_total=Sum("calories_burned"))
    )
    calories_by_day = {row["effective_date"]: row["day_total"] for row in calories_by_day_qs}

    calendar_weeks = []
    for week in month_weeks:
        week_days = []
        for day in week:
            day_workouts = workouts_by_day.get(day, [])
            week_days.append(
                {
                    "date": day,
                    "is_navigable": CALENDAR_MIN_DATE <= day <= CALENDAR_MAX_DATE,
                    "is_today": day == today,
                    "is_selected": day == selected_date,
                    "in_current_month": day.month == selected_date.month,
                    "workouts": day_workouts,
                    "planned_count": sum(
                        workout.status == Workout.Status.PLANNED
                        for workout in day_workouts
                    ),
                    "completed_count": sum(
                        workout.status == Workout.Status.COMPLETED
                        for workout in day_workouts
                    ),
                    "skipped_count": sum(
                        workout.status == Workout.Status.SKIPPED
                        for workout in day_workouts
                    ),
                    "total_calories": calories_by_day.get(day, 0),
                }
            )
        calendar_weeks.append(week_days)

    selected_day_workouts = workouts_by_day.get(selected_date, [])
    selected_day_calorie_logs = (
        DailyCalories.for_user(request.user).filter(effective_date=selected_date)
        .filter(Q(workout__isnull=True) | Q(workout__status=Workout.Status.COMPLETED))
        .select_related("workout")
    )
    selected_day_calorie_logs = list(selected_day_calorie_logs)
    workout_calorie_logs = [entry for entry in selected_day_calorie_logs if entry.workout_id]
    activity_calorie_logs = [entry for entry in selected_day_calorie_logs if not entry.workout_id]
    selected_day_total_calories = sum(entry.calories_burned for entry in selected_day_calorie_logs)

    total_completed_workouts = Workout.objects.filter(
        user=request.user, status=Workout.Status.COMPLETED
    ).count()

    week_total_calories = sum(
        calories_by_day.get(start_of_week + timedelta(days=i), 0) for i in range(7)
    )

    week_workouts_count = sum(
        len(workouts_by_day.get(start_of_week + timedelta(days=i), []))
        for i in range(7)
    )

    completed_on_selected_day = [
        w for w in selected_day_workouts if w.status == Workout.Status.COMPLETED
    ]

    week_workouts = [w for i in range(7) for w in workouts_by_day.get(start_of_week + timedelta(days=i), [])]
    usable_templates = WorkoutTemplate.objects.filter(user=request.user).annotate(
        exercise_count=Count("exercises")
    ).filter(exercise_count__gt=0)

    context = {
        "usable_templates": usable_templates,
        "template_submission_token": uuid4(),
        "selected_day_workout_calories": sum(entry.calories_burned for entry in workout_calorie_logs),
        "selected_day_activity_calories": sum(entry.calories_burned for entry in activity_calorie_logs),
        "week_active_days": sum(calories_by_day.get(start_of_week + timedelta(days=i), 0) > 0 for i in range(7)),
        "day_completed_count": len(completed_on_selected_day),
        "week_completed_count": sum(w.status == Workout.Status.COMPLETED for w in week_workouts),
        "week_planned_count": sum(w.status == Workout.Status.PLANNED for w in week_workouts),
        "week_skipped_count": sum(w.status == Workout.Status.SKIPPED for w in week_workouts),
        "selected_date": selected_date,
        "anchor_day": anchor_day,
        "today": today,
        "is_future_selected": selected_date > today,
        "view_mode": view_mode,
        "calendar_weeks": calendar_weeks,
        "prev_date": prev_date,
        "next_date": next_date,
        "can_navigate_previous": can_navigate_previous,
        "can_navigate_next": can_navigate_next,
        "selected_day_workouts": selected_day_workouts,
        "selected_day_calorie_logs": selected_day_calorie_logs,
        "workout_calorie_logs": workout_calorie_logs,
        "activity_calorie_logs": activity_calorie_logs,
        "workout_submission_token": uuid4(),
        "calorie_submission_token": uuid4(),
        "selected_day_total_calories": selected_day_total_calories,
        "total_completed_workouts": total_completed_workouts,
        "week_total_calories": week_total_calories,
        "week_workouts_count": week_workouts_count,
        "is_empty_week": week_workouts_count == 0 and week_total_calories == 0,
        "week_period_start": start_of_week,
        "week_period_end": end_of_week,
        "workout_statuses": Workout.Status.choices,
        "user_workouts_for_select": completed_on_selected_day,
    }
    return render(request, "workout/dashboard.html", context)
