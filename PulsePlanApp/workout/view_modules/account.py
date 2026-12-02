from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from ..forms import RecoveryEmailForm, SafeDataDeleteForm
from ..models import CreateSubmission, DailyCalories, Exercise, ExerciseResult, TemplateUseSubmission, Workout, WorkoutTemplate
from .common import _flash_form_errors


@login_required
def settings_view(request, recovery_form=None):
    user = request.user
    context = {
        "workouts_count": Workout.objects.filter(user=user).count(),
        "set_results_count": ExerciseResult.objects.filter(exercise__workout__user=user).count(),
        "exercises_count": Exercise.objects.filter(workout__user=user).count(),
        "templates_count": WorkoutTemplate.objects.filter(user=user).count(),
        "calories_count": DailyCalories.for_user(user).count(),
        "recovery_form": recovery_form if recovery_form is not None else RecoveryEmailForm(
            user, initial={"email": user.email},
        ),
    }
    return render(request, "workout/account_data.html", context)


@login_required
@require_POST
def recovery_email_view(request):
    form = RecoveryEmailForm(request.user, request.POST)
    if not form.is_valid():
        return settings_view(request, recovery_form=form)
    request.user.email = form.cleaned_data["email"]
    request.user.save(update_fields=["email"])
    messages.success(request, "Адрес для восстановления доступа сохранён.")
    return redirect("settings")


@login_required
@require_POST
def delete_user_data_view(request):
    form = SafeDataDeleteForm(user=request.user, data=request.POST)
    if not form.is_valid():
        _flash_form_errors(request, form)
        return redirect("settings")

    user = request.user
    if (
        form.cleaned_data["scope"] == SafeDataDeleteForm.SCOPE_FULL_ACCOUNT
        and (user.is_staff or user.is_superuser)
    ):
        messages.error(
            request,
            "Удаление административного аккаунта через эту форму запрещено.",
        )
        return redirect("settings")

    with transaction.atomic():
        DailyCalories.for_user(user).delete()
        Workout.objects.filter(user=user).delete()
        WorkoutTemplate.objects.filter(user=user).delete()
        TemplateUseSubmission.objects.filter(user=user).delete()
        CreateSubmission.objects.filter(user=user).delete()
        if form.cleaned_data["scope"] == SafeDataDeleteForm.SCOPE_FULL_ACCOUNT:
            user.delete()

    if form.cleaned_data["scope"] == SafeDataDeleteForm.SCOPE_FULL_ACCOUNT:
        logout(request)
        return redirect("login")

    messages.success(
        request,
        "Ваши тренировки, результаты подходов, шаблоны и записи калорий удалены.",
    )
    return redirect("settings")
