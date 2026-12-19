from apps.community.models import SERVER_REVIEW_PRIORITY, Essay


class PendingEssaysMiddleware:
    """Count the essays waiting for a warden's verdict once per request and
    stash the result on request.pending_essays_count, so the reviewer
    notification in the header template never touches the database during
    rendering.

    Only reviewers — users in a group with metadata priority at or above
    SERVER_REVIEW_PRIORITY — trigger the count query; everyone else gets 0.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.pending_essays_count = self._resolve_pending_count(request)
        response = self.get_response(request)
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
