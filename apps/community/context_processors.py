def pending_essays(request):
    """Expose the pending-essay count to templates for the reviewer
    notification. Like the user_role processor, this must not query the
    database itself: the value is resolved and stashed on the request by
    PendingEssaysMiddleware before rendering starts."""
    return {"pending_essays_count": getattr(request, "pending_essays_count", 0)}


def pending_votes(request):
    """Expose the per-category pending-vote counts to templates for the
    header vote badges. Like the pending_essays processor, this must not
    query the database itself: the value is resolved and stashed on the
    request by PendingVotesMiddleware before rendering starts."""
    return {
        "pending_votes": getattr(request, "pending_votes", None)
        or {"tracks": 0, "tradable": 0, "total": 0}
    }
