import re
from urllib.parse import parse_qs, urlsplit

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.community.models import (
    Essay,
    EssayReview,
    ProposedTrack,
    ProposedTradingBayItem,
    ProposedTradingBayItemRate,
    RadioPlaylist,
    RadioTrack,
    TradingBayFluidItem,
    TradingBaySolidItem,
)

# The gate accepts only real Minecraft nicknames: 3-16 symbols,
# letters, digits and underscore.
MINECRAFT_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")

# A YouTube video id is 11 symbols from this alphabet; the proposal
# form accepts a bare id or a full link and stores only the id.
YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

MIN_ESSAY_WORDS = 300


def extract_youtube_video_id(value):
    """Accept a bare 11-symbol video id or a full YouTube link and
    return the id; raise ValidationError for anything else. Shared by
    the proposal form and the admin's approve form so both store the
    same thing from the same kind of input."""
    value = value.strip()
    # Полные ссылки принимаются для удобства; из youtu.be и
    # youtube.com/watch?v=… вычленяется id видео.
    if "://" in value:
        parsed = urlsplit(value)
        host = parsed.netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        if host == "youtu.be":
            value = parsed.path.lstrip("/").split("/")[0]
        elif host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
            value = parse_qs(parsed.query).get("v", [""])[0]
    if not YOUTUBE_VIDEO_ID_RE.fullmatch(value):
        raise ValidationError(
            _(
                "This does not look like a YouTube video: paste a link "
                "like https://www.youtube.com/watch?v=… or the 11-symbol "
                "video id."
            )
        )
    return value


class EssayForm(forms.ModelForm):
    """
    Форма заявки на whitelist сервера: точное Minecraft имя
    пользователя и эссе на 300+ слов, почему кандидат достоин попасть
    на сервер.
    """

    minecraft_username = forms.CharField(
        label=_("Minecraft username"),
        max_length=16,
        help_text=_(
            "The exact name you will play from — this is what goes into "
            "the whitelist."
        ),
    )

    text = forms.CharField(
        label=_("Essay"),
        widget=forms.Textarea(attrs={"rows": 18}),
        help_text=_("At least 300 words. Convince the wardens that you are worthy."),
    )

    class Meta:
        model = Essay
        fields = ["minecraft_username", "text"]

    def clean_minecraft_username(self):
        username = self.cleaned_data["minecraft_username"].strip()
        if not MINECRAFT_USERNAME_RE.match(username):
            raise ValidationError(
                _(
                    "A Minecraft username is 3-16 characters long and may "
                    "contain only letters, digits and underscore."
                )
            )
        return username

    def clean_text(self):
        text = self.cleaned_data["text"].strip()
        words = len(text.split())
        if words < MIN_ESSAY_WORDS:
            raise ValidationError(
                _(
                    "The essay must contain at least %(required)s words; "
                    "yours has %(given)s. The wardens expect a full story."
                )
                % {"required": MIN_ESSAY_WORDS, "given": words}
            )
        return text


class EssayReviewForm(forms.ModelForm):
    """Форма отзыва смотрителя на детальной странице проверки: текст
    комментария и оценка от 0 до 5 звёзд. Связь с эссе проставляется
    во вью, а не в форме — форма всегда обслуживает одно конкретное
    эссе."""

    class Meta:
        model = EssayReview
        fields = ["text", "mark"]
        widgets = {
            "text": forms.Textarea(attrs={"rows": 10}),
        }

    def clean_text(self):
        text = self.cleaned_data["text"].strip()
        if not text:
            raise ValidationError(
                _("The review needs words — a verdict without feedback " "is silence.")
            )
        return text


class TradingBaySolidItemForm(forms.ModelForm):
    """Adding or editing a solid trading bay item from the hangar admin
    console. The enabled checkbox doubles as the re-enable switch: an
    unchecked entry stays in the database but drops out of the pricelist."""

    class Meta:
        model = TradingBaySolidItem
        fields = [
            "name",
            "mod_id",
            "item_name",
            "metadata",
            "buy_price",
            "sell_price",
            "is_enabled",
        ]


class TradingBayFluidItemForm(forms.ModelForm):
    """Adding or editing a fluid trading bay item from the hangar admin
    console; see TradingBaySolidItemForm for the enabled checkbox."""

    class Meta:
        model = TradingBayFluidItem
        fields = ["name", "fluid_name", "buy_price", "sell_price", "is_enabled"]


class ProposedTrackForm(forms.ModelForm):
    """Форма предложения своего трека на радио ангара: название,
    YouTube-видео и плейлист. В url принимается и полная ссылка, и
    просто id видео — хранится всегда только id. Предложивший
    проставляется во вью, а не в форме: форма всегда обслуживает
    конкретного пользователя."""

    class Meta:
        model = ProposedTrack
        fields = ["name", "url", "playlist"]
        labels = {
            "name": _("Track name"),
            "url": _("YouTube link or video id"),
            "playlist": _("Playlist"),
        }
        help_texts = {
            "url": _(
                "Paste a full YouTube link "
                "(https://www.youtube.com/watch?v=…) or just the 11-symbol "
                "video id — only the id is stored."
            ),
        }

    def clean_url(self):
        value = extract_youtube_video_id(self.cleaned_data["url"])
        if ProposedTrack.objects.filter(url=value).exists():
            raise ValidationError(_("This video is already on the airwaves."))
        return value


class ProposedTradingBayItemForm(forms.ModelForm):
    """Форма предложения следующего товара в Trading Bay: предложивший
    называет объект своими словами, при желании добавляет технический
    идентификатор «id:meta» и указывает цены покупки и продажи.
    Нулевая цена означает, что объект по ней не покупается или не
    продаётся, поэтому обе цены не могут быть нулевыми сразу — товар
    хотя бы как-то должен обращаться. Предложивший проставляется во
    вью, а не в форме: форма всегда обслуживает конкретного
    пользователя."""

    class Meta:
        model = ProposedTradingBayItem
        fields = ["name", "item_ref", "buy_price", "sell_price"]
        labels = {
            "name": _("Object name"),
            "item_ref": _("Technical identifier (optional)"),
            "buy_price": _("Buy price"),
            "sell_price": _("Sell price"),
        }
        help_texts = {
            "name": _(
                "What you want to buy or sell from the trading bay — in "
                "your own words."
            ),
            "item_ref": _(
                "Optional «id:meta» — the item's technical identifier "
                "with metadata, if you know it."
            ),
            "buy_price": _("Zero means the object is not bought."),
            "sell_price": _("Zero means the object is not sold."),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean(self):
        cleaned_data = super().clean()
        buy_price = cleaned_data.get("buy_price")
        sell_price = cleaned_data.get("sell_price")
        if buy_price is not None and sell_price is not None:
            if buy_price <= 0 and sell_price <= 0:
                raise ValidationError(
                    _(
                        "The object must be buyable or sellable — set a "
                        "non-zero buy or sell price."
                    )
                )
        return cleaned_data


class ProposedTradingBayItemRateForm(forms.ModelForm):
    """Оценка предложенного товара: от 0 до 5. Звёзды на доске
    голосования нарисованы вручную в шаблоне, поэтому форма нужна
    только для проверки самого числа; пользователь и товар
    проставляются во вью."""

    class Meta:
        model = ProposedTradingBayItemRate
        fields = ["rate"]
        labels = {"rate": _("Rating")}


class RadioTrackProposalForm(forms.ModelForm):
    """Форма одобрения предложения на детальной странице проверки:
    из ProposalTrack создаётся настоящий RadioTrack ангара. Название
    и видео подставляются из предложения (админ может их поправить),
    а плейлист — на выбор: существующий из списка (совпавшие по
    поиску — первыми), новый (имя из предложения, можно изменить) или
    вовсе без плейлиста. Имя нового плейлиста приоритетнее списка:
    если оно заполнено, трек ложится именно в него — существующий
    плейлист с таким же именем переиспользуется, иначе создаётся
    новый. Сам поиск совпадений ничего не создаёт — решение всегда
    за админом."""

    playlist = forms.ChoiceField(
        required=False,
        label=_("Playlist"),
        help_text=_(
            "Pick an existing playlist for the track — matching ones "
            "are at the top. Leave it empty to play the track on its own."
        ),
    )
    new_playlist_name = forms.CharField(
        required=False,
        label=_("New playlist name"),
        help_text=_(
            "Fill this in to put the track into a playlist created from "
            "this name — an existing playlist with the same name is "
            "reused instead. This wins over the dropdown."
        ),
    )

    class Meta:
        model = RadioTrack
        fields = ["name", "url"]
        labels = {
            "name": _("Track name"),
            "url": _("YouTube link or video id"),
        }

    def __init__(self, *args, proposal=None, matches=(), **kwargs):
        super().__init__(*args, **kwargs)
        if proposal is not None:
            self.fields["name"].initial = proposal.name
            self.fields["url"].initial = proposal.url
            self.fields["new_playlist_name"].initial = proposal.playlist

        # "[no playlist]" first, then the matcher's candidates in match
        # order, then every remaining playlist alphabetically.
        matched = [playlist for playlist, _score, _kind in matches]
        matched_ids = {playlist.pk for playlist in matched}
        choices = [("", _("[no playlist]"))]
        choices += [(str(playlist.pk), playlist.name) for playlist in matched]
        choices += [
            (str(playlist.pk), playlist.name)
            for playlist in RadioPlaylist.objects.exclude(pk__in=matched_ids).order_by(
                "name"
            )
        ]
        self.fields["playlist"].choices = choices

    def clean_url(self):
        value = extract_youtube_video_id(self.cleaned_data["url"])
        if RadioTrack.objects.filter(url=value).exists():
            raise ValidationError(_("This video is already on the airwaves."))
        return value

    def clean_new_playlist_name(self):
        return self.cleaned_data["new_playlist_name"].strip()

    def clean_playlist(self):
        value = self.cleaned_data["playlist"]
        if not value:
            return None
        playlist = RadioPlaylist.objects.filter(pk=value).first()
        if playlist is None:
            raise ValidationError(_("Pick a playlist from the list."))
        return playlist
