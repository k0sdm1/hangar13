from asgiref.sync import sync_to_async
from django.utils import translation
from django.conf import settings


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
    request.user_role, so the user_role context processor never touches
    the database during template rendering. Template rendering happens
    inside the view's event loop for async views, where sync ORM access
    raises SynchronousOnlyOperation.
    """

    # Async-only middleware: Django adapts the handler chain for async
    # callables on both the WSGI and ASGI paths.
    sync_capable = False
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response

    async def __call__(self, request):
        request.user_role = await sync_to_async(self._resolve_user_role)(request)
        response = await self.get_response(request)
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
