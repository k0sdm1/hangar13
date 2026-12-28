import datetime
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone


def _flag_uri(svg: str) -> str:
    return "data:image/svg+xml," + quote(svg, safe="")


# Flags keyed by language code. When a new language is added to
# settings.LANGUAGES, add its flag here; unknown codes fall back to FALLBACK_FLAG.
LANGUAGE_FLAGS = {
    "ru-ru": _flag_uri(
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 9 6'>"
        "<rect width='9' height='2' fill='#fff'/>"
        "<rect y='2' width='9' height='2' fill='#0039a6'/>"
        "<rect y='4' width='9' height='2' fill='#d52b1e'/>"
        "</svg>"
    ),
    "en-us": _flag_uri(
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 19 10'>"
        "<rect width='19' height='10' fill='#fff'/>"
        "<rect y='0' width='19' height='0.77' fill='#b22234'/>"
        "<rect y='1.54' width='19' height='0.77' fill='#b22234'/>"
        "<rect y='3.08' width='19' height='0.77' fill='#b22234'/>"
        "<rect y='4.62' width='19' height='0.77' fill='#b22234'/>"
        "<rect y='6.15' width='19' height='0.77' fill='#b22234'/>"
        "<rect y='7.69' width='19' height='0.77' fill='#b22234'/>"
        "<rect y='9.23' width='19' height='0.77' fill='#b22234'/>"
        "<rect width='7.6' height='5.38' fill='#3c3b6e'/>"
        "<circle cx='1.27' cy='1.08' r='0.42' fill='#fff'/>"
        "<circle cx='3.8' cy='1.08' r='0.42' fill='#fff'/>"
        "<circle cx='6.33' cy='1.08' r='0.42' fill='#fff'/>"
        "<circle cx='2.53' cy='2.69' r='0.42' fill='#fff'/>"
        "<circle cx='5.06' cy='2.69' r='0.42' fill='#fff'/>"
        "<circle cx='1.27' cy='4.31' r='0.42' fill='#fff'/>"
        "<circle cx='3.8' cy='4.31' r='0.42' fill='#fff'/>"
        "<circle cx='6.33' cy='4.31' r='0.42' fill='#fff'/>"
        "</svg>"
    ),
}

FALLBACK_FLAG = _flag_uri(
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'>"
    "<circle cx='8' cy='8' r='6.5' fill='none' stroke='#7d8b8f' stroke-width='1.6'/>"
    "<path d='M1.5 8h13M8 1.5c-2.6 2-2.6 11 0 13M8 1.5c2.6 2 2.6 11 0 13' "
    "fill='none' stroke='#7d8b8f'/>"
    "</svg>"
)


def language_menu(request):
    """Expose the configured languages to templates for the profile dropdown."""
    user = getattr(request, "user", None)
    current_code = getattr(user, "preferred_language", None) or getattr(
        request, "LANGUAGE_CODE", settings.LANGUAGE_CODE
    )
    available_languages = [
        {
            "code": code,
            "title": title,
            "is_current": code == current_code,
            "flag": LANGUAGE_FLAGS.get(code, FALLBACK_FLAG),
        }
        for code, title in settings.LANGUAGES
    ]
    return {
        "available_languages": available_languages,
        "current_language": next(
            (lang for lang in available_languages if lang["is_current"]),
            available_languages[0] if available_languages else None,
        ),
    }


def user_role(request):
    """Expose the user's top role group as a badge for the profile
    dropdown. The value is resolved and stashed on the request by
    UserRoleMiddleware, so this processor and the header templates never
    query the database during rendering.
    Groups with GroupMetadata.priority > 0 are considered higher-ranked
    and get a decorated badge; the initial Commoner (priority 0) stays
    plain."""
    user_group = getattr(request, "user_role", None)
    if user_group is None:
        return {}
    return {"user_group": user_group}


WINTER_EVENT_COOKIE = "winter_event"

COOKIE_NOTICE_COOKIE = "cookie_notice"
COOKIE_NOTICE_ACCEPTED = "accepted"


def cookie_notice(request):
    """Whether the cookie notice plate must be shown.

    The plate renders only until the visitor accepts cookies: accepting
    writes the `cookie_notice` cookie (see the accept handler in
    blank.html), and this gate keeps the plate off every page after
    that. The site only sets technical cookies (session, language,
    winter/radio toggles) — none of them for ads or tracking."""
    accepted = request.COOKIES.get(COOKIE_NOTICE_COOKIE) == COOKIE_NOTICE_ACCEPTED
    return {"cookie_notice_needed": not accepted}


def _in_winter_season(today: datetime.date) -> bool:
    """European winter celebrations: Advent through Epiphany."""
    return today.month == 12 or (today.month == 1 and today.day <= 6)


def winter_event(request):
    """Decide whether the seasonal winter decorations are active.

    Precedence: the WINTER_EVENT_OVERRIDE setting (debug/admin lever,
    itself overridable via the HANGAR_WINTER_EVENT env variable), then
    the visitor's personal `winter_event` cookie ("on"/"off", toggled
    from the profile dropdown), then the calendar season (Dec 1 - Jan 6).
    """
    override = getattr(settings, "WINTER_EVENT_OVERRIDE", None)
    if override is None:
        personal = request.COOKIES.get(WINTER_EVENT_COOKIE, "")
        if personal in ("on", "off"):
            override = personal == "on"
    if override is None:
        override = _in_winter_season(timezone.localdate())
    return {"winter_event": override}


RADIO_ENABLED_COOKIE = "radio_enabled"


def turnstile(request):
    """Whether the Cloudflare Turnstile captcha gate is active, and the
    public site key the auth templates render the widget with. Enforcement
    is on only when TURNSTILE_SECRET_KEY is configured and DEBUG is off
    (see settings); otherwise the widget stays off the page entirely."""
    return {
        "turnstile_enabled": settings.TURNSTILE_ENABLED,
        "turnstile_site_key": settings.TURNSTILE_SITE_KEY,
    }


def radio_enabled(request):
    """Whether the header radio player should render at all.

    Opt-out only: the radio is shown to everyone unless the visitor
    switched it off in the user page settings, which writes the
    `radio_enabled` cookie ("on"/"off"). A missing or unknown cookie
    keeps the radio on.
    """
    return {"radio_enabled": request.COOKIES.get(RADIO_ENABLED_COOKIE, "on") != "off"}
