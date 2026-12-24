from django.contrib import admin

from apps.community.models import (
    Essay,
    FavoritedTrack,
    Project,
    ProposedTrack,
    ProposedTradingBayItem,
    ProposedTrackRate,
    ProposedTradingBayItemRate,
    TradingBaySolidItem,
    TradingBayFluidItem,
    RadioPlaylist,
    RadioTrack,
    EssayReview,
)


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


@admin.register(TradingBaySolidItem)
class TradingBaySolidItemAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "mod_id",
        "item_name",
        "metadata",
        "buy_price",
        "sell_price",
        "is_enabled",
    )
    list_filter = ("mod_id", "is_enabled")
    search_fields = ("name", "mod_id", "item_name")
    ordering = ("mod_id", "item_name", "metadata")
    list_per_page = 50

    def get_queryset(self, request):
        # The default manager hides disabled items; the management
        # screen must still list them so they can be re-enabled.
        return TradingBaySolidItem.all_objects.all()


@admin.register(TradingBayFluidItem)
class TradingBayFluidItemAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "fluid_name",
        "buy_price",
        "sell_price",
        "is_enabled",
    )
    list_filter = ("is_enabled",)
    search_fields = ("name", "fluid_name")
    ordering = ("name",)
    list_per_page = 50

    def get_queryset(self, request):
        return TradingBayFluidItem.all_objects.all()


@admin.register(RadioPlaylist)
class RadioPlaylistAdmin(admin.ModelAdmin):
    pass


@admin.register(RadioTrack)
class RadioTrackAdmin(admin.ModelAdmin):
    pass


@admin.register(EssayReview)
class EssayReviewAdmin(admin.ModelAdmin):
    pass


@admin.register(FavoritedTrack)
class FavoritedTrackAdmin(admin.ModelAdmin):
    list_display = ("track", "user", "added_at")
    list_filter = ("track__playlist",)
    search_fields = ("track__name", "user__username")
    ordering = ("-added_at",)
    list_select_related = ("track", "user")


@admin.register(ProposedTrack)
class ProposedTrackAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "playlist", "url", "status")
    list_filter = ("status",)
    search_fields = ("name", "user__username", "playlist")
    list_select_related = ("user",)


@admin.register(ProposedTrackRate)
class ProposedTrackRateAdmin(admin.ModelAdmin):
    list_display = ("track", "user", "rate")
    list_filter = ("rate",)
    search_fields = ("track__name", "user__username")
    list_select_related = ("track", "user")


@admin.register(ProposedTradingBayItemRate)
class ProposedTradingBayItemRateAdmin(admin.ModelAdmin):
    pass


@admin.register(ProposedTradingBayItem)
class ProposedTradingBayItemAdmin(admin.ModelAdmin):
    pass
