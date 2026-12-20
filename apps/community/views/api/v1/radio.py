from django.db.models import Count, Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.community.models import RadioPlaylist, RadioTrack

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


class RadioViewSet(viewsets.ViewSet):
    """Read-only API feeding the hangar radio: all tracks, all playlists
    and the tracks of a single playlist, so the header player can pick a
    playlist and play its tracks. Only enabled tracks are served — the
    radio must never play a track the admins have disabled."""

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
