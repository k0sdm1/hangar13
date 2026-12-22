from django.db.models import Avg, Count
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.community.models import ProposedTrack, ProposedTrackRate

MIN_RATE = 0
MAX_RATE = 5


class MusicViewSet(viewsets.ViewSet):
    """API behind the music voting board. The board page itself is server
    rendered (community:music_votes); this is its one writing piece: the
    authenticated visitor casts or revises their 0–5 mark on a proposed
    track. One endpoint, one job — the rating the board's star control
    POSTs on every click."""

    @action(detail=False, methods=["post"], url_path="vote")
    def vote(self, request):
        """
        Cast or revise the authenticated user's vote on a proposed track.

        The payload is {"trackId": <id>, "rate": <0-5>}. The vote is a
        get-or-create on the (user, track) pair: the first call inserts
        the ProposedTrackRate, any later call updates the same row's
        rate — so a user votes exactly once but may revote freely, and
        the last value is what stands. The response carries the fresh
        aggregate (average to one decimal and the vote count) so the
        board can repaint the stars and the overall rating live.

        Gates: anonymous visitors get 403 (a vote belongs to an account),
        a proposer may not rate their own proposal (403 — it would not
        be fair), a malformed trackId a 400/404 and a rate outside 0–5 a
        400. Decided proposals (approved or rejected on the review page)
        no longer collect marks — a vote on one is a 400.
        """
        if not request.user.is_authenticated:
            return Response(
                {"errors": True, "message": "Authentication required to vote."},
                status=status.HTTP_403_FORBIDDEN,
            )

        payload = request.data if isinstance(request.data, dict) else {}
        track_id = payload.get("trackId")
        if track_id is None:
            return Response(
                {"errors": True, "message": "No trackId in the payload"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            track = ProposedTrack.objects.get(pk=int(track_id))
        except (ProposedTrack.DoesNotExist, ValueError, TypeError):
            return Response(
                {
                    "errors": True,
                    "message": f"Track with id={track_id} does not exist.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        rate = payload.get("rate")
        try:
            rate = int(rate)
        except (ValueError, TypeError):
            return Response(
                {"errors": True, "message": "No rate in the payload"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if rate < MIN_RATE or rate > MAX_RATE:
            return Response(
                {
                    "errors": True,
                    "message": f"Rate must be between {MIN_RATE} and {MAX_RATE}.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if track.user_id == request.user.pk:
            return Response(
                {
                    "errors": True,
                    "message": "You cannot rate your own proposal.",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        if track.status != ProposedTrack.Status.PENDING:
            return Response(
                {
                    "errors": True,
                    "message": "This proposal has already been decided.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # get_or_create keeps the unique (user, track) constraint
        # race-free; a later vote revises the same row instead of adding
        # a second one.
        rate_obj, created = ProposedTrackRate.objects.get_or_create(
            user=request.user,
            track=track,
            defaults={"rate": rate},
        )
        if not created:
            rate_obj.rate = rate
            rate_obj.save()

        aggregate = ProposedTrackRate.objects.filter(track=track).aggregate(
            average=Avg("rate"),
            votes=Count("id"),
        )
        return Response(
            {
                "errors": False,
                "message": "Vote saved",
                "data": {
                    "trackId": track.pk,
                    "rate": rate,
                    "average": round(aggregate["average"], 1),
                    "votes": aggregate["votes"],
                },
            },
            status=status.HTTP_200_OK,
        )
