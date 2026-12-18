from django.urls import path

from apps.accounts.views import views


urlpatterns = [
    path("register/", views.register_page, name="register"),
    path("login/", views.login_page, name="login"),
    path("logout/", views.logout_page, name="logout"),
    # Before the <str:username> catch-all, otherwise "language/" is swallowed by it
    path("language/", views.change_language, name="change_language"),
    path("display-name/", views.change_display_name, name="change_display_name"),
    path("<str:username>/", views.user, name="other_user_page"),
    path("", views.me, name="my_user_page"),
]
