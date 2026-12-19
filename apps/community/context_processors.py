def pending_essays(request):
    """Expose the pending-essay count to templates for the reviewer
    notification. Like the user_role processor, this must not query the
    database itself: the value is resolved and stashed on the request by
    PendingEssaysMiddleware before rendering starts."""
    return {"pending_essays_count": getattr(request, "pending_essays_count", 0)}
