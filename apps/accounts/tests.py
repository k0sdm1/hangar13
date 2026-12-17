import datetime
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.accounts.context_processors import winter_event


class LanguageSwitchTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="langtester",
            email="langtester@example.com",
            password="test-pass-123",
        )

    def test_dropdown_lists_all_configured_languages(self):
        self.client.login(username="langtester", password="test-pass-123")
        response = self.client.get("/community/")
        for _, title in settings.LANGUAGES:
            self.assertContains(response, title)
        # The selector box and its SVG flags must be rendered
        self.assertContains(response, 'id="langSelectTrigger"')
        self.assertContains(response, 'id="langMenu"')
        self.assertContains(response, "data:image/svg+xml")

    def test_post_changes_language_and_redirects(self):
        self.client.login(username="langtester", password="test-pass-123")
        response = self.client.post(
            reverse("change_language"),
            {"language": "ru-ru", "next": "/community/"},
        )
        self.assertRedirects(response, "/community/")
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, "ru-ru")
        self.assertEqual(self.user.preferred_language, "ru-ru")

    def test_saved_language_wins_over_browser_preference(self):
        self.client.login(username="langtester", password="test-pass-123")
        self.client.post(
            reverse("change_language"),
            {"language": "ru-ru", "next": "/community/"},
        )
        response = self.client.get("/community/", HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual(response.wsgi_request.LANGUAGE_CODE, "ru-ru")

    def test_invalid_language_is_ignored(self):
        self.client.login(username="langtester", password="test-pass-123")
        self.client.post(
            reverse("change_language"),
            {"language": "xx-xx", "next": "/community/"},
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, settings.LANGUAGE_CODE)

    def test_language_view_requires_login(self):
        response = self.client.get(reverse("change_language"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)


class WinterEventTests(TestCase):
    """The winter decorations are a seasonal event: active automatically
    from Dec 1 to Jan 6, overridable via settings/env (debug) and via the
    visitor's personal winter_event cookie."""

    def setUp(self):
        self.factory = RequestFactory()

    def _request(self, cookie=None):
        request = self.factory.get("/")
        if cookie is not None:
            request.COOKIES["winter_event"] = cookie
        return request

    def _freeze_date(self, day):
        return mock.patch(
            "apps.accounts.context_processors.timezone.localdate",
            return_value=day,
        )

    @override_settings(WINTER_EVENT_OVERRIDE=None)
    def test_season_boundaries(self):
        cases = {
            datetime.date(2026, 11, 30): False,  # day before the season
            datetime.date(2026, 12, 1): True,  # season opens
            datetime.date(2026, 12, 25): True,
            datetime.date(2026, 12, 31): True,
            datetime.date(2027, 1, 6): True,  # Epiphany, last day
            datetime.date(2027, 1, 7): False,  # day after the season
        }
        for day, expected in cases.items():
            with self._freeze_date(day):
                result = winter_event(self._request())["winter_event"]
            self.assertEqual(result, expected, f"unexpected result for {day}")

    @override_settings(WINTER_EVENT_OVERRIDE=True)
    def test_setting_override_forces_on(self):
        with self._freeze_date(datetime.date(2026, 7, 15)):  # summer
            result = winter_event(self._request(cookie="off"))["winter_event"]
        self.assertTrue(result)

    @override_settings(WINTER_EVENT_OVERRIDE=False)
    def test_setting_override_forces_off(self):
        with self._freeze_date(datetime.date(2026, 12, 25)):  # winter
            result = winter_event(self._request(cookie="on"))["winter_event"]
        self.assertFalse(result)

    @override_settings(WINTER_EVENT_OVERRIDE=None)
    def test_personal_cookie_overrides_the_season(self):
        with self._freeze_date(datetime.date(2026, 7, 15)):  # summer
            on = winter_event(self._request(cookie="on"))["winter_event"]
            off = winter_event(self._request(cookie="off"))["winter_event"]
        self.assertTrue(on)
        self.assertFalse(off)

    @override_settings(WINTER_EVENT_OVERRIDE=None)
    def test_invalid_cookie_falls_back_to_season(self):
        with self._freeze_date(datetime.date(2026, 12, 25)):  # winter
            result = winter_event(self._request(cookie="maybe"))["winter_event"]
        self.assertTrue(result)

    def test_page_marks_body_when_event_is_on(self):
        with override_settings(WINTER_EVENT_OVERRIDE=True):
            response = self.client.get("/community/")
        self.assertContains(response, 'class="winter-event"')

    def test_page_has_no_event_class_when_off(self):
        with override_settings(WINTER_EVENT_OVERRIDE=False):
            response = self.client.get("/community/")
        self.assertNotContains(response, 'class="winter-event"')
        self.assertNotContains(response, 'id="headerLights"')

    def test_dropdown_offers_personal_toggle(self):
        get_user_model().objects.create_user(
            username="wintertester",
            email="wintertester@example.com",
            password="test-pass-123",
        )
        self.client.login(username="wintertester", password="test-pass-123")
        response = self.client.get("/community/")
        self.assertContains(response, 'id="winterToggle"')

    def test_dust_ambience_runs_when_event_is_off(self):
        with override_settings(WINTER_EVENT_OVERRIDE=False):
            response = self.client.get("/community/")
        # The non-seasonal particle systems take over when winter is off
        self.assertContains(response, "createDust")
        self.assertContains(response, "createEmber")
        self.assertNotContains(response, "createSnow")

    def test_snow_replaces_dust_when_event_is_on(self):
        with override_settings(WINTER_EVENT_OVERRIDE=True):
            response = self.client.get("/community/")
        self.assertContains(response, "createSnow")
        self.assertNotContains(response, "createDust")
        self.assertNotContains(response, "createEmber")
