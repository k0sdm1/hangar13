# Create your models here.
from django.db import models

# Special group marking a user as an accepted server player. Granted by
# signals when an essay is approved; members must not apply again.
SERVER_PLAYER_GROUP = "Server Player"

# Minimum GroupMetadata.priority of a role allowed to review essays
# (the site admin role). Access to the review page and its menu link
# are checked against this threshold.
SERVER_REVIEW_PRIORITY = 9000


class Essay(models.Model):
    """
    Модель эссе, которое должен написать пользователь
    чтобы быть кандидатом в игроки на сервер.
    """

    class Status(models.TextChoices):
        CREATED = "created", "Создано"
        REJECTED = "rejected", "Отклонено"
        APPROVED = "approved", "Принято"

    user = models.ForeignKey(
        "accounts.CustomUser",
        verbose_name="Пользовтель",
        on_delete=models.SET_NULL,
        null=True,
        related_name="essays",
    )
    status = models.CharField(
        choices=Status.choices,
        verbose_name="Статус эссе",
        default=Status.CREATED,
    )
    text = models.TextField(
        verbose_name="Текст эссе",
        help_text="Эссе на 300+ слов, почему вы являетесь достойным кандидатом в игроки на сервер.",
    )
    minecraft_username = models.CharField(
        max_length=16,
        verbose_name="Minecraft имя пользователя",
        help_text="Точное имя пользователя, под которым кандидат будет играть на сервере.",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Дата подачи заявки",
    )

    def __str__(self):
        return f"Essay #{self.pk} from {self.user} ({self.status})"
