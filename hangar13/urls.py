"""
URL configuration for hangar13 project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic.base import RedirectView, TemplateView
from rest_framework.routers import DefaultRouter

from apps.accounts.views.api import v1 as account_api_views
from apps.community.views.api import v1 as community_api_views
from community.views.views import page_503


router = DefaultRouter()
router.register("user", account_api_views.UserViewSet, basename="api-user")
router.register(
    "community", community_api_views.CommunityViewSet, basename="api-community"
)
router.register("radio", community_api_views.RadioViewSet, basename="api-radio")
router.register("music", community_api_views.MusicViewSet, basename="api-music")

urlpatterns = [
    # Served through Django (not the web server) so it works on every
    # deployment; the template engine passes the plain text through.
    path(
        "robots.txt",
        TemplateView.as_view(template_name="robots.txt", content_type="text/plain"),
        name="robots_txt",
    ),
    path("api/v1/", include(router.urls), name="hangar_api"),
    path("grappelli/", include("grappelli.urls")),
    path("admin/", admin.site.urls),
    path("user/", include("accounts.urls")),
    path("community/", include("community.urls")),
    path("502", TemplateView.as_view(template_name="502.html"), name="error502"),
    path("503", page_503, name="error503"),
    path(
        "",
        RedirectView.as_view(url="community/", permanent=False),
        name="redirect_to_community",
    ),
]

handler400 = "community.views.views.page_400"
handler403 = "community.views.views.page_403"
handler404 = "community.views.views.page_404"
handler500 = "community.views.views.page_500"

if settings.DEBUG_TOOLBAR:
    import debug_toolbar

    urlpatterns = [
        path("__debug__/", include(debug_toolbar.urls)),
    ] + urlpatterns
