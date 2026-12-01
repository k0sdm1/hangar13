from django.urls import path

from apps.community.views import views


app_name = "community"

urlpatterns = [
    path("", views.index, name="index"),
]
