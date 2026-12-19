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
    path("trading-bay/", views.trading_bay, name="trading_bay"),
    path("trading-bay/admin/", views.trading_bay_admin, name="trading_bay_admin"),
    path(
        "trading-bay/admin/edit/<str:kind>/<int:item_pk>/",
        views.trading_bay_admin_edit,
        name="trading_bay_admin_edit",
    ),
    path("projects/", views.projects_about, name="about_projects"),
    path("projects/<str:project_code>/", views.project_detail, name="project_detail"),
]
