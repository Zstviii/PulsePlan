"""Progress aggregates, restricted to completed workouts of the current owner."""
from datetime import timedelta
from django.db.models import Max, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from ..models import DailyCalories, ExerciseResult, Workout


def progress_summary(user, days, requested_name):
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    workouts = Workout.objects.filter(user=user, scheduled_at__date__range=(start, today))
    completed = workouts.filter(status=Workout.Status.COMPLETED)
    results = ExerciseResult.objects.filter(
        exercise__workout__user=user, exercise__workout__status=Workout.Status.COMPLETED,
        exercise__workout__scheduled_at__date__range=(start, today),
    )
    names = list(results.order_by('exercise__name').values_list('exercise__name', flat=True).distinct())
    selected = requested_name if requested_name in names else (names[0] if names else '')
    series = list(results.filter(exercise__name=selected).annotate(day=TruncDate('exercise__workout__scheduled_at'))
                  .values('day').annotate(weight=Max('weight_kg'), reps=Sum('reps')).order_by('day')) if selected else []
    peak = max((float(row['weight']) for row in series), default=0) or 1
    # Coordinates are generated from numbers only, within a fixed SVG viewbox.
    for row in series:
        row['x'] = round(24 + (row['day'] - start).days * 592 / max(days - 1, 1), 2)
        row['y'] = round(176 - float(row['weight']) * 148 / peak, 2)
    calories = DailyCalories.for_user(user).filter(effective_date__range=(start, today)).aggregate(total=Sum('calories_burned'))['total'] or 0
    completed_count = completed.count()
    total = workouts.count()
    return {
        'days': days, 'start': start, 'today': today, 'names': names, 'selected': selected,
        'series': series, 'chart_peak': peak, 'chart_middle': peak / 2, 'chart_points': ' '.join(f"{row['x']},{row['y']}" for row in series),
        'completed_count': completed_count, 'calories': calories, 'sets_count': results.count(),
        'completion_rate': round(completed_count * 100 / total) if total else 0,
        'total_workouts': total,
    }
