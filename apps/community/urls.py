from django.urls import path

from apps.community.views import views


app_name = "community"

urlpatterns = [
    path("rules/", views.rules, name="rules"),
    path("members/", views.members, name="members"),
    path("", views.index, name="index"),
    path("server/", views.server, name="server"),
    path("server/entrance/", views.server_entrance, name="server_entrance"),
    path("server/review/", views.server_review, name="server_review"),
    path(
        "server/review/<int:essay_pk>/",
        views.server_review_essay,
        name="server_review_essay",
    ),
    path("review-badge/", views.review_badge, name="review_badge"),
    path(
        "pending-votes-badge/",
        views.pending_votes_badge,
        name="pending_votes_badge",
    ),
    path("trading-bay/", views.trading_bay, name="trading_bay"),
    path("trading-bay/admin/", views.trading_bay_admin, name="trading_bay_admin"),
    path(
        "trading-bay/admin/edit/<str:kind>/<int:item_pk>/",
        views.trading_bay_admin_edit,
        name="trading_bay_admin_edit",
    ),
    path("trading-bay/votes/", views.trading_bay_votes, name="trading_bay_votes"),
    path("trading-bay/propose/", views.trading_bay_propose, name="trading_bay_propose"),
    path(
        "trading-bay/votes/<int:item_pk>/rate/",
        views.trading_bay_rate,
        name="trading_bay_rate",
    ),
    path("projects/", views.projects_about, name="about_projects"),
    path("projects/<str:project_code>/", views.project_detail, name="project_detail"),
    path("music-votes/", views.music_votes, name="music_votes"),
    path("music-votes/propose/", views.music_propose, name="music_propose"),
    path(
        "music-votes/<int:track_pk>/review/",
        views.music_track_review,
        name="music_track_review",
    ),
]
