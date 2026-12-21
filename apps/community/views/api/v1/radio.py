from django.db.models import Count, Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.community.models import FavoritedTrack, RadioPlaylist, RadioTrack

SORT_MIXED = "mixed"


def _track_dict(track):
    """The radio API representation of a track: the YouTube video id the
    player loads, the title for the readout and the playlist the track
    belongs to (null when it is not part of one)."""
    return {
        "id": track.pk,
        "videoId": track.url,
        "name": track.name,
        "playlistId": track.playlist_id,
    }


def _ordered(queryset, request):
    """?sort=mixed outputs the tracks in random order (a fresh shuffle on
    every request); anything else keeps the deterministic order the
    queryset was built with."""
    if request.query_params.get("sort") == SORT_MIXED:
        return queryset.order_by("?")
    return queryset


def _favorites_auth_required():
    """The project error envelope for anonymous access to the favorites
    endpoints — they belong to an account, so there is nothing to
    serve without one."""
    return Response(
        {
            "errors": True,
            "message": "Authentication required for favorites.",
        },
        status=status.HTTP_403_FORBIDDEN,
    )


class RadioViewSet(viewsets.ViewSet):
    """API feeding the hangar radio: all tracks, all playlists and the
    tracks of a single playlist, so the header player can pick a playlist
    and play its tracks. Only enabled tracks are served — the radio must
    never play a track the admins have disabled. The favorites endpoints
    are the one writing piece: the authenticated visitor stars/unstars a
    track from the tracklist panel."""

    @action(detail=False, methods=["GET"], url_path="tracks")
    def get_tracks(self, request):
        """
        Returns all enabled tracks, sorted by name.
        ?sort=mixed outputs them in random order.
        """
        tracks = _ordered(
            RadioTrack.objects.filter(is_enabled=True).order_by("name", "pk"),
            request,
        )
        return Response(
            {
                "errors": False,
                "message": "Got tracks",
                "data": {"tracks": [_track_dict(track) for track in tracks]},
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["GET"], url_path="playlists")
    def get_playlists(self, request):
        """
        Returns all playlists with the number of enabled tracks each one
        holds, sorted by name.
        """
        playlists = RadioPlaylist.objects.annotate(
            enabled_tracks=Count("tracks", filter=Q(tracks__is_enabled=True)),
        ).order_by("name", "pk")
        return Response(
            {
                "errors": False,
                "message": "Got playlists",
                "data": {
                    "playlists": [
                        {
                            "id": playlist.pk,
                            "name": playlist.name,
                            "trackCount": playlist.enabled_tracks,
                        }
                        for playlist in playlists
                    ],
                },
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["GET"], url_path=r"playlists/(?P<pk>[^/]+)/tracks")
    def get_playlist_tracks(self, request, pk):
        """
        Returns the enabled tracks of the playlist with the given id,
        sorted by name. ?sort=mixed outputs them in random order.
        """
        try:
            playlist = RadioPlaylist.objects.get(pk=pk)
        except (RadioPlaylist.DoesNotExist, ValueError):
            return Response(
                {
                    "errors": True,
                    "message": f"Playlist with id={pk} does not exist.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        tracks = _ordered(
            RadioTrack.objects.filter(
                is_enabled=True, playlist_id=playlist.pk
            ).order_by("name", "pk"),
            request,
        )
        return Response(
            {
                "errors": False,
                "message": "Got playlist tracks",
                "data": {"tracks": [_track_dict(track) for track in tracks]},
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get", "post"], url_path="favorites")
    def favorites(self, request):
        """
        The account's favorite tracks — one endpoint, two faces.

        GET returns the authenticated user's favorited tracks in the
        order they were added: only the enabled ones, like every other
        radio source (a disabled track stays a favorite, it just never
        plays until the admins re-enable it). ?sort=mixed outputs them
        in random order.

        POST toggles: adds the track from the payload
        {"trackId": <track id>} to the user's favorites or removes it
        when it is already there — the star in the tracklist panel is
        a single toggle. The response carries the resulting state.

        Anonymous visitors get 403 either way: favorites belong to an
        account, there is nothing anonymous to serve.
        """
        if not request.user.is_authenticated:
            return _favorites_auth_required()
        if request.method == "POST":
            return self._toggle_favorite(request)
        favorites = _ordered(
            FavoritedTrack.objects.filter(
                user=request.user,
                track__is_enabled=True,
            )
            .select_related("track")
            .order_by("added_at", "pk"),
            request,
        )
        return Response(
            {
                "errors": False,
                "message": "Got favorites",
                "data": {
                    "tracks": [_track_dict(favorite.track) for favorite in favorites]
                },
            },
            status=status.HTTP_200_OK,
        )

    def _toggle_favorite(self, request):
        """The POST face of the favorites endpoint: star or unstar the
        track from the payload for the authenticated user. A payload
        without trackId is a 400, an unknown track id a 404."""
        track_id = (
            request.data.get("trackId") if isinstance(request.data, dict) else None
        )
        if track_id is None:
            return Response(
                {"errors": True, "message": "No trackId in the payload"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            track = RadioTrack.objects.get(pk=int(track_id))
        except (RadioTrack.DoesNotExist, ValueError, TypeError):
            return Response(
                {
                    "errors": True,
                    "message": f"Track with id={track_id} does not exist.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        favorite = FavoritedTrack.objects.filter(user=request.user, track=track).first()
        if favorite is not None:
            favorite.delete()
            favorited = False
        else:
            # get_or_create keeps the unique constraint race-free
            FavoritedTrack.objects.get_or_create(user=request.user, track=track)
            favorited = True
        return Response(
            {
                "errors": False,
                "message": "Favorite added" if favorited else "Favorite removed",
                "data": {"trackId": track.pk, "favorited": favorited},
            },
            status=status.HTTP_200_OK,
        )
