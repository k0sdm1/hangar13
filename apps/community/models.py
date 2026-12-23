# Create your models here.
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext as _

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


class EssayReview(models.Model):
    """
    Отзыв смотрителя на эссе кандидата: текстовый комментарий и оценка
    по шкале от 0 до 5 звёзд. Одна запись на эссе (OneToOne): отзыв
    создаётся вместе с вердиктом на детальной странице проверки, а
    в будущем текст отзыва может писать не только человек, но и
    автоматический ревьюер. Саму модель эссе отзыв не затрагивает.
    """

    essay = models.OneToOneField(
        Essay,
        on_delete=models.CASCADE,
        verbose_name="Эссе",
        related_name="review",
    )
    text = models.TextField(
        verbose_name="Текст отзыва",
        help_text="Комментарий смотрителя: что убедило и что ещё ослабляет эссе.",
    )
    mark = models.PositiveSmallIntegerField(
        verbose_name="Оценка",
        validators=[MinValueValidator(0), MaxValueValidator(5)],
        help_text="От 0 до 5 звёзд.",
    )
    reviewed_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Дата проверки",
    )

    def __str__(self):
        return f"Review of essay #{self.essay_id} (mark {self.mark})"

    @property
    def stars(self):
        """Звёздное представление оценки: закрашенные и пустые звёзды."""
        return "★" * self.mark + "☆" * (5 - self.mark)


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


class TradingBayItemManager(models.Manager):
    """Default manager for trading bay items: serves only the entries
    the hangar admins have enabled. A disabled item stays in the
    database (so it can be re-enabled later) but never appears in a
    queryset — the pricelist API, the console and the public page all
    read through it. Management screens that must also see the disabled
    ones use all_objects."""

    def get_queryset(self):
        return super().get_queryset().filter(is_enabled=True)


class TradingBayItem(models.Model):
    """
    Предмет торговли в Trading Bay.
    """

    name = models.CharField(
        verbose_name="Имя объекта",
    )
    buy_price = models.FloatField(
        verbose_name="Цена покупки", validators=[MinValueValidator(0.0)]
    )
    sell_price = models.FloatField(
        verbose_name="Цена продажи", validators=[MinValueValidator(0.0)]
    )
    is_enabled = models.BooleanField(
        verbose_name="Включён",
        default=True,
    )

    # ruff DJ012: a plain models.Manager() counts as a field and must
    # precede custom manager declarations.
    all_objects = models.Manager()
    objects = TradingBayItemManager()

    class Meta:
        abstract = True

    def __str__(self):
        return f"{self.name} [+{self.sell_price}/-{self.buy_price}]"


class TradingBaySolidItem(TradingBayItem):
    """
    Модель предмета торговли для  Trading Bay.
    """

    mod_id = models.CharField(
        verbose_name=_("ID мода из которого идет предмет"),
    )
    item_name = models.CharField(
        verbose_name=_("Имя (код) предмета"),
    )
    metadata = models.IntegerField(
        verbose_name=_("meta (damage) предмета"),
        default=0,
        validators=[MinValueValidator(0)],
    )

    def to_dict(self):
        """
        Для API.
        """
        return {
            "modId": self.mod_id,
            "itemName": self.item_name,
            "metadata": self.metadata,
            "buyPrice": self.buy_price,
            "sellPrice": self.sell_price,
        }


class TradingBayFluidItem(TradingBayItem):
    """
    Модель жидкости торговли для  Trading Bay.
    """

    fluid_name = models.CharField(
        verbose_name=_("Техническое название жидкости"),
    )

    def to_dict(self):
        """
        Для API.
        """
        return {
            "fluidName": self.fluid_name,
            "buyPrice": self.buy_price,
            "sellPrice": self.sell_price,
        }


class ProposedTradingBayItem(models.Model):
    """
    Предложение нового товара в Trading Bay: предложивший своими
    словами описывает, что он хочет покупать или продавать, при желании
    добавляет технический идентификатор («id:meta»), и указывает
    цены покупки и продажи — нулевая цена означает, что товар по
    ней не покупается или не продаётся. Техническое представление
    товара (твёрдый или жидкость) определяется уже при создании
    настоящего TradingBaySolidItem или TradingBayFluidItem из
    одобренного предложения админом ангара; решение никогда не
    удаляет строку — история предложений остаётся в базе.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "В ожидании"
        APPROVED = "approved", "Одобрено"
        REJECTED = "rejected", "Отклонено"

    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        verbose_name="Предложивший",
        related_name="proposed_trading_bay_items",
    )
    name = models.CharField(
        verbose_name="Название объекта",
        help_text="Что предложивший хочет покупать или продавать — своими словами.",
    )
    item_ref = models.CharField(
        blank=True,
        verbose_name="Технический идентификатор",
        help_text="Необязательный «id:meta» — идентификатор объекта с метаданными.",
    )
    buy_price = models.FloatField(
        verbose_name="Цена покупки",
        validators=[MinValueValidator(0.0)],
        help_text="Ноль означает, что объект не покупается.",
    )
    sell_price = models.FloatField(
        verbose_name="Цена продажи",
        validators=[MinValueValidator(0.0)],
        help_text="Ноль означает, что объект не продаётся.",
    )
    status = models.CharField(
        choices=Status.choices,
        verbose_name="Статус предложения",
        default=Status.PENDING,
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Дата предложения",
    )

    class Meta:
        verbose_name = "Предложенный товар Trading Bay"
        verbose_name_plural = "Предложенные товары Trading Bay"

    def __str__(self):
        return f"Предложен объект '{self.name}' от {self.user} ({self.status})"


class ProposedTradingBayItemRate(models.Model):
    """
    Оценка предложенного товара участником сообщества: от 0 до 5.
    Одна оценка на пару пользователь-предложение; механизм
    голосования — отдельная задача, здесь только сама запись
    оценки пользователя.
    """

    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        verbose_name="Оценивший",
        related_name="proposed_trading_bay_item_rates",
    )
    item = models.ForeignKey(
        ProposedTradingBayItem,
        on_delete=models.CASCADE,
        verbose_name="Предложенный товар",
        related_name="rates",
    )
    rate = models.PositiveSmallIntegerField(
        verbose_name="Оценка",
        validators=[MinValueValidator(0), MaxValueValidator(5)],
        help_text="От 0 до 5.",
    )

    class Meta:
        verbose_name = "Оценка предложенного товара"
        verbose_name_plural = "Оценки предложенных товаров"
        constraints = [
            models.UniqueConstraint(
                fields=("user", "item"),
                name="unique_proposed_item_rate_per_user",
            ),
        ]

    def __str__(self):
        return f"Оценка {self.rate} для '{self.item.name}' от {self.user}"


class RadioPlaylist(models.Model):
    """
    Модель плейлиста радио ангара.
    """

    name = models.CharField(
        verbose_name="Название плелиста",
    )

    class Meta:
        verbose_name = "Плейлист"
        verbose_name_plural = "Плейлисты"

    def __str__(self):
        return f"Плейлист #{self.pk}: {self.name}"

    @property
    def get_enabled_tracks(self):
        """
        Получить все активные треки этого плейлиста.
        """
        return RadioTrack.objects.filter(
            is_enabled=True,
            playlist_id=self.pk,
        )


class RadioTrack(models.Model):
    """
    Модель трека радио ангара.
    """

    playlist = models.ForeignKey(
        RadioPlaylist,
        on_delete=models.SET_NULL,
        verbose_name="Плейлист",
        related_name="tracks",
        null=True,
    )
    name = models.CharField(
        verbose_name="Название трека",
    )
    url = models.CharField(
        verbose_name="Адрес доступа",
        help_text="Если это youtube видео, должен быть только id видео, тот что после watch.",
    )
    is_enabled = models.BooleanField(
        verbose_name="Активен",
        default=True,
    )

    class Meta:
        verbose_name = "Трек"
        verbose_name_plural = "Треки"

    def __str__(self):
        if self.playlist:
            return f"Трек '{self.name}' из плейлиста '{self.playlist}'"
        return f"Трек '{self.name}'"


class FavoritedTrack(models.Model):
    """
    Трек, добавленный пользователем в избранное радио. Одна запись на
    пару пользователь-трек: звезда в плеере добавляет трек в избранное
    и снимает его оттуда же повторным нажатием.
    """

    track = models.ForeignKey(
        RadioTrack,
        on_delete=models.CASCADE,
        verbose_name="Трек",
        related_name="favorited_by",
    )
    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        verbose_name="Пользователь",
        related_name="favorited_tracks",
    )
    added_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Дата добавления",
    )

    class Meta:
        verbose_name = "Избранный трек"
        verbose_name_plural = "Избранные треки"
        constraints = [
            models.UniqueConstraint(
                fields=("user", "track"),
                name="unique_favorited_track_per_user",
            ),
        ]

    def __str__(self):
        return f"Избранное: '{self.track.name}' от {self.user}"


class ProposedTrack(models.Model):
    """
    Предложение собственного трека на радио ангара: пользователь
    указывает название, YouTube-видео и плейлист. В url хранится
    только id видео — код после /watch?v=; уникальность не даёт
    предложить одно и то же видео дважды. Голосование сообщества за
    предложения — отдельная задача, сама оценка живёт в
    ProposedTrackRate.

    Жизненный цикл: по умолчанию В ожидании; админ ангара на
    детальной странице проверки либо создаёт из предложения настоящий
    RadioTrack (тогда статус становится Одобрено), либо полностью
    отклоняет предложение (Отклонено). Решение никогда не удаляет
    строку — история предложений остаётся в базе.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "В ожидании"
        APPROVED = "approved", "Одобрено"
        REJECTED = "rejected", "Отклонено"

    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        verbose_name="Предложивший",
        related_name="proposed_tracks",
    )
    name = models.CharField(
        verbose_name="Название трека",
    )
    url = models.CharField(
        unique=True,
        verbose_name="YouTube id видео",
        help_text=(
            "Код видео после /watch?v= — или полная ссылка, "
            "id будет вычленён при сохранении."
        ),
    )
    playlist = models.CharField(
        verbose_name="Плейлист",
    )
    status = models.CharField(
        choices=Status.choices,
        verbose_name="Статус предложения",
        default=Status.PENDING,
    )

    class Meta:
        verbose_name = "Предложенный трек"
        verbose_name_plural = "Предложенные треки"

    def __str__(self):
        return f"Предложен трек '{self.name}' от {self.user}"


class ProposedTrackRate(models.Model):
    """
    Оценка предложенного трека участником сообщества: от 0 до 5.
    Механизм голосования — отдельная задача; здесь только сама запись
    оценки пользователя на предложенный трек.
    """

    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        verbose_name="Оценивший",
        related_name="proposed_track_rates",
    )
    track = models.ForeignKey(
        ProposedTrack,
        on_delete=models.CASCADE,
        verbose_name="Предложенный трек",
        related_name="rates",
    )
    rate = models.PositiveSmallIntegerField(
        verbose_name="Оценка",
        validators=[MinValueValidator(0), MaxValueValidator(5)],
        help_text="От 0 до 5.",
    )

    class Meta:
        verbose_name = "Оценка предложенного трека"
        verbose_name_plural = "Оценки предложенных треков"
        constraints = [
            models.UniqueConstraint(
                fields=("user", "track"),
                name="unique_rate_per_user_track",
            ),
        ]

    def __str__(self):
        return f"Оценка {self.rate} для '{self.track.name}' от {self.user}"
