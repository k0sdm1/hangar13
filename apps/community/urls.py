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
]
