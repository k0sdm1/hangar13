def get_pending_votes_for_user(user_id):
    """Count the open proposals this visitor has not rated yet, per
    vote category, for the header vote badges. "Pending" means the
    proposal is still open for votes (Status.PENDING) and was not
    proposed by the visitor themselves. A new category = one more
    query here plus one more key in the returned dict (and a matching
    data-vote-slot anchor in the vote dropdown).

    Anonymous visitors (user_id None/0) get zeros — there is nothing
    to vote for a guest, and querying with a null id would silently
    count everyone's proposals instead."""
    from apps.community.models import (
        ProposedTrack,
        ProposedTradingBayItem,
    )

    if not user_id:
        return {"tracks": 0, "tradable": 0, "total": 0}

    pending_tracks = (
        ProposedTrack.objects.exclude(
            user_id=user_id,
        )
        .exclude(
            rates__user_id=user_id,
        )
        .filter(
            status=ProposedTrack.Status.PENDING,
        )
        .count()
    )

    pending_tradable = (
        ProposedTradingBayItem.objects.exclude(
            user_id=user_id,
        )
        .exclude(
            rates__user_id=user_id,
        )
        .filter(
            status=ProposedTradingBayItem.Status.PENDING,
        )
        .count()
    )

    return {
        "tracks": pending_tracks,
        "tradable": pending_tradable,
        "total": pending_tracks + pending_tradable,
    }
