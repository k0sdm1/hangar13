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


class Project(models.Model):
    """Проект, о котором рассказывается на сайте. Детальная страница —
    собственный HTML-шаблон, путь к которому хранится в базе: view
    project_detail находит проект по коду и рендерит указанный здесь
    шаблон, поэтому новый проект — это строка в базе плюс файл шаблона,
    без изменений в URLs."""

    code = models.SlugField(
        unique=True,
        max_length=50,
        verbose_name="Код проекта",
        help_text="Идентификатор в адресе /community/projects/<code>/ и в меню.",
    )
    title = models.CharField(
        max_length=100,
        verbose_name="Название проекта",
    )
    summary = models.TextField(
        blank=True,
        verbose_name="Краткое описание",
        help_text="Пара предложений для страницы «About projects».",
    )
    template = models.CharField(
        max_length=200,
        verbose_name="Шаблон детальной страницы",
        help_text="Путь к HTML-шаблону, например community/projects/hangar13.html.",
    )

    class Meta:
        verbose_name = "Проект"
        verbose_name_plural = "Проекты"

    def __str__(self):
        return self.title
