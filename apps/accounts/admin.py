from django.contrib import admin
from apps.accounts.models import GroupMetadata, CustomUser


admin.site.register(GroupMetadata)


class GroupMetadataAdmin(admin.ModelAdmin):
    pass


admin.site.register(CustomUser)


class CustomUserAdmin(admin.ModelAdmin):
    pass
