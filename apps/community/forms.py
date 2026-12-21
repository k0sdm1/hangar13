import re

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.community.models import (
    Essay,
    EssayReview,
    TradingBayFluidItem,
    TradingBaySolidItem,
)

# The gate accepts only real Minecraft nicknames: 3-16 symbols,
# letters, digits and underscore.
MINECRAFT_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")

MIN_ESSAY_WORDS = 300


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
