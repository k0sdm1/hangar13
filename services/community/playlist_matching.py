"""Playlist matching for the music-proposal review page.

The playlist a user proposes is a free string that means nothing to
the radio database. This module tries to connect that string with the
real RadioPlaylist rows: it ranks existing playlists by how closely
their names resemble the proposal, so the admin sees the likely
matches and decides what to do. It only reads and compares — it never
creates, updates or deletes anything; every database change on the
review page is an explicit admin action.
"""

from difflib import SequenceMatcher

# A candidate below this similarity is noise, not a match.
MIN_SCORE = 0.5

# The review page shows only the handful of strongest candidates.
MAX_CANDIDATES = 5


def normalize_name(value):
    """Compare two playlist names on equal footing: casefolded, with
    punctuation replaced by spaces and runs of whitespace collapsed.
    `str.isalnum` keeps both latin and cyrillic letters, so the
    comparison works for either script."""
    chars = "".join(
        ch if ch.isalnum() or ch.isspace() else " " for ch in value.casefold()
    )
    return " ".join(chars.split())


def score_names(a, b):
    """Similarity of two already-normalized names in [0, 1]: 1.0 for
    an exact match, the containment bonus otherwise, and the raw
    SequenceMatcher ratio for everything else. Empty names never
    match — a blank proposal tag is simply no tag at all."""
    if not a or not b:
        return 0.0, None
    if a == b:
        return 1.0, "exact"
    if a in b or b in a:
        # Containment is a strong signal (the tagged name is the real
        # one with a suffix, or vice versa); the ratio only orders two
        # containment hits against each other.
        ratio = SequenceMatcher(None, a, b).ratio()
        return max(ratio, min(len(a), len(b)) / max(len(a), len(b))), "contains"
    return SequenceMatcher(None, a, b).ratio(), "similar"


def find_matching_playlists(name, playlists, limit=MAX_CANDIDATES):
    """Rank `playlists` (any iterable of RadioPlaylist) by how well
    their names match the proposed `name` string.

    Returns a list of `(playlist, score, kind)` tuples, strongest
    first, cut at `limit` and dropping everything under MIN_SCORE —
    an empty list simply means "nothing matched, the admin decides".
    `kind` is one of "exact" / "contains" / "similar" and exists for
    the review page to explain a suggestion to the admin."""
    wanted = normalize_name(name or "")
    if not wanted:
        return []

    candidates = []
    for playlist in playlists:
        score, kind = score_names(wanted, normalize_name(playlist.name or ""))
        if kind is not None and score >= MIN_SCORE:
            candidates.append((playlist, round(score, 2), kind))

    candidates.sort(key=lambda item: (-item[1], item[0].name))
    return candidates[:limit]
