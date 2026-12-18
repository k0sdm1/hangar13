from datetime import timedelta

from django.conf import settings
from django.utils import timezone


# Fallback when DISPLAY_NAME_COOLDOWN_DAYS is absent from settings:
# days a user must wait between visible name changes, keyed by group
# priority. The higher the priority, the shorter the cooldown.
DEFAULT_DISPLAY_NAME_COOLDOWN_DAYS = {
    0: 30,  # Commoner: once a month
    1: 14,
    2: 7,
    3: 3,
    4: 1,  # top ranks: once a day
}


def cooldown_days(priority):
    """Days a user with the given group priority must wait between
    visible name changes. Priorities above the configured table use the
    entry with the highest configured priority."""
    table = getattr(
        settings,
        "DISPLAY_NAME_COOLDOWN_DAYS",
        DEFAULT_DISPLAY_NAME_COOLDOWN_DAYS,
    )
    at_or_below = [p for p in table if p <= priority]
    key = max(at_or_below) if at_or_below else min(table)
    return table[key]


def user_priority(user):
    """Priority of the user's top group (0 when it carries no metadata)."""
    group = user.get_group
    metadata = getattr(group, "metadata", None) if group is not None else None
    return metadata.priority if metadata is not None else 0


def change_status(user):
    """Return (allowed, next_allowed, days) for a visible name change.

    `next_allowed` is None when the user never changed their name,
    otherwise the earliest moment another change is permitted."""
    days = cooldown_days(user_priority(user))
    changed_at = user.display_name_changed_at
    if changed_at is None:
        return True, None, days
    next_allowed = changed_at + timedelta(days=days)
    return timezone.now() >= next_allowed, next_allowed, days
