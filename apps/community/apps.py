from django.apps import AppConfig


class CommunityConfig(AppConfig):
    name = "apps.community"

    def ready(self):
        from apps.community import signals  # noqa: F401
