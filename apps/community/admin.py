from django.contrib import admin

from apps.community.models import Essay, Project


@admin.register(Essay)
class EssayAdmin(admin.ModelAdmin):
    list_display = ("user", "minecraft_username", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("user__username", "minecraft_username", "text")
    readonly_fields = ("created_at",)
    list_select_related = ("user",)


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("title", "code", "template")
    search_fields = ("title", "code")
    ordering = ("pk",)
