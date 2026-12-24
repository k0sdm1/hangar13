from django.contrib.auth.models import Group
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.community.models import SERVER_PLAYER_GROUP, Essay


@receiver(post_save, sender=Essay)
def grant_server_player_role_on_approval(sender, instance, created, **kwargs):
    """Approving an essay is what lets the candidate into the server:
    it grants the special Server Player group, which is how the user
    sees the result of the review."""
    if created or instance.user is None:
        return
    if instance.status != Essay.Status.APPROVED:
        return

    group, _ = Group.objects.get_or_create(name=SERVER_PLAYER_GROUP)
    # GroupMetadata decorates the rank badge; priority 5 puts the server
    # player above every rank defined in DISPLAY_NAME_COOLDOWN_DAYS.
    from apps.accounts.models import GroupMetadata

    GroupMetadata.objects.get_or_create(
        group=group,
        defaults={
            "is_special": True,
            "priority": 5,
            "description": "Accepted member of the GTNH server.",
        },
    )
    if not instance.user.groups.filter(pk=group.pk).exists():
        instance.user.groups.add(group)

    try:
        # add to the whitelist
        from services.account.add_user_to_whitelist import try_to_add_to_whitelist

        try_to_add_to_whitelist(instance.user.pk)
    except Exception as e:
        print(str(e))
