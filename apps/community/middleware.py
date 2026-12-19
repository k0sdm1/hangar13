from asgiref.sync import sync_to_async

from apps.community.models import SERVER_REVIEW_PRIORITY, Essay


class PendingEssaysMiddleware:
    """Count the essays waiting for a warden's verdict once per request and
    stash the result on request.pending_essays_count, so the reviewer
    notification in the header template never touches the database during
    rendering (template rendering happens inside the view's event loop for
    async views, where sync ORM access raises SynchronousOnlyOperation).

    Only reviewers — users in a group with metadata priority at or above
    SERVER_REVIEW_PRIORITY — trigger the count query; everyone else gets 0.
    """

    # Async-only middleware: Django adapts the handler chain for async
    # callables on both the WSGI and ASGI paths.
    sync_capable = False
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response

    async def __call__(self, request):
        request.pending_essays_count = await sync_to_async(self._resolve_pending_count)(
            request
        )
        response = await self.get_response(request)
        return response

    @staticmethod
    def _resolve_pending_count(request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return 0
        is_reviewer = user.groups.filter(
            metadata__priority__gte=SERVER_REVIEW_PRIORITY
        ).exists()
        if not is_reviewer:
            return 0
        return Essay.objects.filter(status=Essay.Status.CREATED).count()
