from django.utils import timezone, translation
from django.conf import settings

from apps.accounts.models import ONLINE_WINDOW


class LanguagePreferenceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # If user is authenticated, set their preferred language
        if request.user and request.user.is_authenticated:
            user_lang = getattr(request.user, "preferred_language", None)
            if user_lang and user_lang in dict(settings.LANGUAGES):
                translation.activate(user_lang)
                request.LANGUAGE_CODE = user_lang

        response = self.get_response(request)
        return response


class UserRoleMiddleware:
    """Resolve the user's top role group once per request and stash it on
    request.user_role, so the user_role context processor and the header
    template never query the database during rendering.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.user_role = self._resolve_user_role(request)
        response = self.get_response(request)
        return response

    @staticmethod
    def _resolve_user_role(request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return None
        group = user.get_group
        if group is None:
            return None
        metadata = getattr(group, "metadata", None)
        return {
            "name": group.name,
            "is_decorated": metadata is not None and metadata.priority > 0,
            "priority": metadata.priority,
        }


class LastSeenMiddleware:
    """Stamp authenticated users with the time they were last seen, so the
    roster and user pages can tell others the user is online. The write is
    throttled to once per ONLINE_WINDOW, keeping it off the hot path of
    every request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            now = timezone.now()
            if user.last_seen is None or now - user.last_seen > ONLINE_WINDOW:
                user.last_seen = now
                user.save(update_fields=["last_seen"])
        return self.get_response(request)
