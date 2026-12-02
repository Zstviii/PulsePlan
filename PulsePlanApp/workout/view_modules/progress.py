from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_safe
from ..models import Workout
from ..services.progress import progress_summary


@login_required
@require_safe
def history_view(request):
    status = request.GET.get('status', '')
    if status not in dict(Workout.Status.choices):
        status = ''
    workouts = Workout.objects.filter(user=request.user, scheduled_at__date__lte=timezone.localdate())
    if status:
        workouts = workouts.filter(status=status)
    workouts = workouts.order_by('-scheduled_at', '-pk').prefetch_related('exercises__results', 'calorie_entries')
    page = Paginator(workouts, 12).get_page(request.GET.get('page'))
    return render(request, 'workout/history.html', {'page_obj': page, 'status': status, 'statuses': Workout.Status.choices})


@login_required
@require_safe
def progress_view(request):
    days = {'30': 30, '90': 90, '365': 365}.get(request.GET.get('days'), 30)
    context = progress_summary(request.user, days, request.GET.get('exercise', ''))
    return render(request, 'workout/progress.html', context)
