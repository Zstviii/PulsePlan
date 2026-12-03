from decimal import Decimal
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone


class Workout(models.Model):
    """Тренировочная сессия пользователя в календаре."""

    class Status(models.TextChoices):
        PLANNED = "planned", "Запланирована"
        COMPLETED = "completed", "Выполнена"
        SKIPPED = "skipped", "Пропущена"

    ALLOWED_STATUS_TRANSITIONS = {
        Status.PLANNED: {Status.COMPLETED, Status.SKIPPED},
        Status.COMPLETED: {Status.PLANNED, Status.SKIPPED},
        Status.SKIPPED: {Status.PLANNED},
    }

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workouts",
        verbose_name="Пользователь",
    )
    title = models.CharField("Название тренировки", max_length=120)
    scheduled_at = models.DateTimeField("Дата и время", default=timezone.now, db_index=True)
    status = models.CharField(
        "Статус выполнения",
        max_length=16,
        choices=Status.choices,
        default=Status.PLANNED,
    )
    notes = models.TextField("Заметки для новичка", blank=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        verbose_name = "Тренировка"
        verbose_name_plural = "Тренировки"
        ordering = ["scheduled_at"]
        constraints = [models.CheckConstraint(condition=models.Q(status__in=["planned", "completed", "skipped"]), name="workout_status_valid")]

    def __str__(self) -> str:
        local_dt = timezone.localtime(self.scheduled_at)
        return f"{self.title} ({local_dt:%d.%m.%Y %H:%M})"

    @classmethod
    def can_transition(cls, current_status: str, new_status: str) -> bool:
        return (
            current_status == new_status
            or new_status in cls.ALLOWED_STATUS_TRANSITIONS.get(current_status, set())
        )

    def save(self, *args, **kwargs):
        self.full_clean()
        if not self.pk:
            return super().save(*args, **kwargs)

        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=database):
            current = type(self).objects.using(database).filter(pk=self.pk).values("status", "user_id").first()
            current_status = current["status"] if current else None
            if current and current["user_id"] != self.user_id:
                raise ValidationError({"user": "Нельзя изменить владельца тренировки."})
            if current_status is not None and not self.can_transition(current_status, self.status):
                raise ValidationError(
                    {"status": f"Недопустимый переход статуса: {current_status} → {self.status}."}
                )
            super().save(*args, **kwargs)
            update_fields = kwargs.get("update_fields")
            if (update_fields is None or "status" in update_fields) and self.status != self.Status.COMPLETED:
                self.calorie_entries.using(database).all().delete()
                ExerciseResult.objects.using(database).filter(exercise__workout=self).delete()

    @property
    def total_calories(self) -> int:
        """Суммарный расход калорий, привязанных к данной тренировке."""
        if self.status != self.Status.COMPLETED:
            return 0
        return sum(entry.calories_burned for entry in self.calorie_entries.all())


class Exercise(models.Model):
    """Упражнение внутри конкретной тренировки."""

    workout = models.ForeignKey(
        Workout,
        on_delete=models.CASCADE,
        related_name="exercises",
        verbose_name="Тренировка",
    )
    name = models.CharField("Название упражнения", max_length=120)
    sets = models.PositiveSmallIntegerField(
        "Подходы",
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
    )
    reps = models.PositiveSmallIntegerField(
        "Повторения",
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(1000)],
    )
    weight_kg = models.DecimalField(
        "Вес (кг)",
        max_digits=5,
        decimal_places=1,
        default=Decimal("0.0"),
        validators=[MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("999.9"))],
        help_text="Укажите 0, если упражнение выполняется с собственным весом",
    )
    order = models.PositiveSmallIntegerField("Порядок", default=1)

    class Meta:
        verbose_name = "Упражнение"
        verbose_name_plural = "Упражнения"
        ordering = ["order", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(sets__range=(1, 100)), name="exercise_sets_range"),
            models.CheckConstraint(condition=models.Q(reps__range=(1, 1000)), name="exercise_reps_range"),
            models.CheckConstraint(condition=models.Q(weight_kg__range=(Decimal("0.0"), Decimal("999.9"))), name="exercise_weight_range"),
        ]

    def __str__(self) -> str:
        weight_label = f"{self.weight_kg} кг" if self.weight_kg > 0 else "свой вес"
        return f"{self.name}: {self.sets}×{self.reps} ({weight_label})"

    def clean(self):
        super().clean()
        if self.pk and isinstance(self.sets, int) and self.results.filter(set_number__gt=self.sets).exists():
            raise ValidationError({"sets": "Нельзя уменьшить число подходов ниже уже записанного результата."})

    def save(self, *args, **kwargs):
        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=database):
            self.full_clean()
            super().save(*args, **kwargs)


class DailyCalories(models.Model):
    """Запись о потраченных калориях (по тренировке или общей активности за день)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="calorie_logs",
        null=True, blank=True,
        verbose_name="Пользователь",
    )
    workout = models.ForeignKey(
        Workout,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="calorie_entries",
        verbose_name="Связанная тренировка",
    )
    activity_date = models.DateField("Дата самостоятельной активности", null=True, blank=True, db_index=True)
    calories_burned = models.PositiveIntegerField(
        "Потрачено ккал",
        validators=[MinValueValidator(1), MaxValueValidator(20000)],
    )
    activity_note = models.CharField(
        "Описание активности",
        max_length=150,
        blank=True,
        help_text="Например: Силовая сессия, ходьба 8 000 шагов, утренняя разминка",
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        verbose_name = "Запись калорий"
        verbose_name_plural = "Записи калорий"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["workout"],
                condition=models.Q(workout__isnull=False),
                name="unique_calories_entry_per_workout",
            ),
            models.CheckConstraint(condition=(models.Q(user__isnull=False, workout__isnull=True) | models.Q(user__isnull=True, workout__isnull=False)), name="calorie_exactly_one_owner"),
            models.CheckConstraint(condition=models.Q(calories_burned__range=(1, 20000)), name="calorie_amount_range"),
            models.CheckConstraint(condition=(models.Q(workout__isnull=True, activity_date__isnull=False) | models.Q(workout__isnull=False, activity_date__isnull=True)), name="calorie_activity_date_only"),
        ]

    @classmethod
    def for_user(cls, user):
        return (cls.objects.filter(models.Q(user=user) | models.Q(workout__user=user))
                .annotate(effective_date=Coalesce(TruncDate("workout__scheduled_at"), "activity_date"))
                .order_by("-effective_date", "-created_at"))

    @property
    def date(self):
        """Дата записи: источник истины для тренировки — Workout.scheduled_at."""
        if self.workout_id:
            return timezone.localtime(self.workout.scheduled_at).date()
        return self.activity_date

    @date.setter
    def date(self, value):
        # Совместимость с существующим кодом создания самостоятельной активности.
        self.activity_date = value if not self.workout_id else None

    def clean(self):
        super().clean()
        if self.workout_id and self.user_id:
            raise ValidationError(
                {"workout": "Для калорий тренировки владелец определяется через тренировку."}
            )
        if self.workout_id and self.workout.status != Workout.Status.COMPLETED:
            raise ValidationError(
                {"workout": "Калории можно привязать только к завершённой тренировке."}
            )
        if self.date and self.date > timezone.localdate() and (not self.workout_id or not self.pk):
            raise ValidationError({"activity_date": "Нельзя добавить запись калорий за будущую дату."})

    def save(self, *args, **kwargs):
        if not self.workout_id:
            if self.activity_date is None:
                self.activity_date = timezone.localdate()
            self.full_clean()
            return super().save(*args, **kwargs)
        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=database):
            self.workout = Workout.objects.using(database).get(pk=self.workout_id)
            self.activity_date = None
            self.full_clean()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "activity_date"}
            super().save(*args, **kwargs)

    def __str__(self) -> str:
        source = self.workout.title if self.workout else (self.activity_note or "Дневная активность")
        return f"{self.date:%d.%m.%Y}: {self.calories_burned} ккал ({source})"


class CreateSubmission(models.Model):
    """Identifies a processed create POST for a user and action."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    action = models.CharField(max_length=16)
    key = models.CharField(max_length=64)
    redirect_date = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "action", "key"], name="unique_create_submission",
            )
        ]


class LoginAttemptBucket(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    count = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)


class WorkoutTemplate(models.Model):
    """Переиспользуемый шаблон тренировки пользователя."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workout_templates",
        verbose_name="Пользователь",
    )
    name = models.CharField("Название шаблона", max_length=120)
    notes = models.TextField("Заметки", blank=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Изменено", auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        verbose_name = "Шаблон тренировки"
        verbose_name_plural = "Шаблоны тренировок"

    def __str__(self):
        return self.name


class TemplateUseSubmission(models.Model):
    """Idempotency key for creating a workout from a template."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="template_use_submissions",
    )
    token = models.UUIDField(default=uuid.uuid4)
    workout = models.ForeignKey(
        Workout,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="template_use_submissions",
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "token"], name="unique_template_use_submission"
            )
        ]


class TemplateExercise(models.Model):
    """Упражнение внутри шаблона."""

    template = models.ForeignKey(
        WorkoutTemplate,
        on_delete=models.CASCADE,
        related_name="exercises",
        verbose_name="Шаблон",
    )
    name = models.CharField("Название упражнения", max_length=120)
    sets = models.PositiveSmallIntegerField("Подходы", default=3, validators=[MinValueValidator(1), MaxValueValidator(100)])
    reps = models.PositiveSmallIntegerField("Повторения", default=10, validators=[MinValueValidator(1), MaxValueValidator(1000)])
    weight_kg = models.DecimalField(
        "Вес (кг)", max_digits=5, decimal_places=1, default=Decimal("0.0"),
        validators=[MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("999.9"))],
    )
    order = models.PositiveSmallIntegerField("Порядок", default=1)

    class Meta:
        ordering = ["order", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(sets__range=(1, 100)), name="template_exercise_sets_range"),
            models.CheckConstraint(condition=models.Q(reps__range=(1, 1000)), name="template_exercise_reps_range"),
            models.CheckConstraint(condition=models.Q(weight_kg__range=(Decimal("0.0"), Decimal("999.9"))), name="template_exercise_weight_range"),
        ]
        verbose_name = "Упражнение шаблона"
        verbose_name_plural = "Упражнения шаблона"


class ExerciseResult(models.Model):
    """Фактически выполненный подход для истории прогресса."""

    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name="results")
    set_number = models.PositiveSmallIntegerField("Номер подхода", validators=[MinValueValidator(1), MaxValueValidator(100)])
    reps = models.PositiveSmallIntegerField("Повторения", validators=[MinValueValidator(1), MaxValueValidator(1000)])
    weight_kg = models.DecimalField(
        "Фактический вес (кг)", max_digits=5, decimal_places=1, default=Decimal("0.0"),
        validators=[MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("999.9"))],
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        ordering = ["-exercise__workout__scheduled_at", "set_number", "id"]
        verbose_name = "Результат подхода"
        verbose_name_plural = "Результаты подходов"
        constraints = [
            models.UniqueConstraint(fields=["exercise", "set_number"], name="unique_exercise_result_set"),
            models.CheckConstraint(condition=models.Q(set_number__range=(1, 100)), name="result_set_range"),
            models.CheckConstraint(condition=models.Q(reps__range=(1, 1000)), name="result_reps_range"),
            models.CheckConstraint(condition=models.Q(weight_kg__range=(Decimal("0.0"), Decimal("999.9"))), name="result_weight_range"),
        ]

    @property
    def exercise_name(self):
        return self.exercise.name

    @property
    def performed_at(self):
        return self.exercise.workout.scheduled_at

    @property
    def workout(self):
        return self.exercise.workout

    @property
    def workout_id(self):
        return self.exercise.workout_id

    def clean(self):
        super().clean()
        if self.exercise_id:
            if self.exercise.workout.status != Workout.Status.COMPLETED:
                raise ValidationError({"exercise": "Результаты можно записывать только для выполненной тренировки."})
            if isinstance(self.set_number, int) and self.set_number > self.exercise.sets:
                raise ValidationError({"set_number": f"Максимум {self.exercise.sets} подходов по плану упражнения."})

    def save(self, *args, **kwargs):
        database = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=database):
            if self.exercise_id:
                self.exercise = Exercise.objects.using(database).select_related("workout").get(pk=self.exercise_id)
            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.exercise_name}: {self.set_number}-й подход, {self.reps}×{self.weight_kg} кг"
