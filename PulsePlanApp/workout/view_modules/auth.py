from datetime import timedelta
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from ..forms import RegistrationForm


def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    form = RegistrationForm(request.POST if request.method == 'POST' else None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "Добро пожаловать в PulsePlan! Ваш профиль создан.")
        return redirect("dashboard")

    return render(request, "workout/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    form = AuthenticationForm(request, data=request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        next_url = request.POST.get("next")
        if url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure()):
            return redirect(next_url)
        return redirect("dashboard")

    return render(request, "workout/login.html", {"form": form, "next": request.POST.get("next", request.GET.get("next", ""))})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("login")


def welcome_view(request):
    if request.user.is_authenticated:
        query = request.GET.urlencode()
        return redirect(f"{reverse('dashboard')}?{query}" if query else "dashboard")
    today = timezone.localdate()
    monday = today - timedelta(days=today.weekday())
    week = [monday + timedelta(days=i) for i in range(7)]
    weekdays = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
    return render(request, "workout/welcome.html", {
        "demo_week_start": week[0], "demo_week_end": week[-1],
        "demo_days": [{"date": day, "label": weekdays[i], "has_workout": i in (1, 3, 5)} for i, day in enumerate(week)],
    })
