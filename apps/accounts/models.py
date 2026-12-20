from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, Group
from django.db import models
from django.utils import timezone

# A user counts as online while their last_seen timestamp is inside this
# window; LastSeenMiddleware also throttles its writes to one per window.
ONLINE_WINDOW = timedelta(minutes=3)


class GroupMetadata(models.Model):
    """
    Метаданные для модели группы. Добавляет дополнительные поля.
    """

    group = models.OneToOneField(
        Group,
        on_delete=models.CASCADE,
        related_name="metadata",
        unique=True,
    )

    is_special = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    priority = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"Meta for {self.group.name}"


class CustomUser(AbstractUser):
    """
    Модель пользователя.
    """

    def get_default_role(self):
        commoner = Group.objects.get_or_create(name="Commoner")[0]
        GroupMetadata.objects.get_or_create(
            group=commoner,
            is_special=True,
            description="Standard habitat of the Hangar-13",
        )[0]
        return commoner

    username = models.CharField(
        max_length=24, unique=True, verbose_name="Имя пользователя"
    )
    email = models.EmailField(unique=True, verbose_name="Email")
    language = models.CharField(
        max_length=10,
        choices=settings.LANGUAGES,
        default=settings.LANGUAGE_CODE,
        verbose_name="Язык пользователя",
    )
    preferred_language = models.CharField(
        max_length=10,
        choices=settings.LANGUAGES,
        default=settings.LANGUAGE_CODE,
        verbose_name="Предпочитаемый ползвателем язык",
    )
    registrered_at = models.DateTimeField(
        auto_now_add=True, verbose_name="Дата и время регистрации"
    )

    display_name = models.CharField(
        max_length=24,
        unique=True,
        verbose_name="Видимое имя пользователя",
        default="",
    )
    display_name_changed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Дата и время последней смены видимого имени",
    )
    last_seen = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Дата и время последней активности",
    )

    @property
    def get_group(self):  # sync var
        return self.groups.all().order_by("-metadata__priority").first()

    @property
    def is_online(self):
        """True while the user was active within the presence window."""
        if self.last_seen is None:
            return False
        return timezone.now() - self.last_seen <= ONLINE_WINDOW

    def __str__(self):
        return f"{self.username}"

    def save(self, *args, **kwargs):

        self.preferred_language = self.language
        if not self.display_name:
            # Initialize once; afterwards the visible name belongs to the
            # user and must survive unrelated saves (language changes etc.).
            self.display_name = self.username

        super().save(*args, **kwargs)

        # Добавляем в группу Commoner если пользователь новый
        if not self.groups.filter(name="Commoner").exists():
            self.groups.add(self.get_default_role())
