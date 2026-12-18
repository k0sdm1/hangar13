import datetime
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.context_processors import winter_event
from apps.accounts.models import GroupMetadata
from services.account.display_name import change_status, cooldown_days


class LanguageSwitchTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="langtester",
            email="langtester@example.com",
            password="test-pass-123",
        )

    def test_user_page_lists_all_configured_languages(self):
        # The language settings live on the user page, not the dropdown
        self.client.login(username="langtester", password="test-pass-123")
        response = self.client.get(reverse("my_user_page"))
        for _, title in settings.LANGUAGES:
            self.assertContains(response, title)
        # The radio options and their SVG flags must be rendered
        self.assertContains(response, 'name="language"')
        self.assertContains(response, "data:image/svg+xml")
        response = self.client.get("/community/")
        self.assertNotContains(response, 'id="langSelectTrigger"')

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


class UserPageTests(TestCase):
    """The user page at /user/ (and /user/<username>/) carries the user's
    profile and every setting a user can configure."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="hangaruser",
            email="hangaruser@example.com",
            password="test-pass-123",
        )

    def test_my_page_requires_login(self):
        response = self.client.get(reverse("my_user_page"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_my_page_renders_profile_and_settings(self):
        self.client.login(username="hangaruser", password="test-pass-123")
        response = self.client.get(reverse("my_user_page"))
        self.assertContains(response, "hangaruser")
        self.assertContains(response, "hangaruser@example.com")
        # Settings are only offered to the owner
        self.assertContains(response, 'id="winterToggle"')
        self.assertContains(response, 'name="language"')

    def test_other_user_page_hides_email_and_settings(self):
        get_user_model().objects.create_user(
            username="otheruser",
            email="otheruser@example.com",
            password="test-pass-123",
        )
        self.client.login(username="hangaruser", password="test-pass-123")
        response = self.client.get(reverse("other_user_page", args=["otheruser"]))
        self.assertContains(response, "otheruser")
        self.assertNotContains(response, "otheruser@example.com")
        self.assertNotContains(response, 'id="winterToggle"')
        self.assertNotContains(response, 'name="language"')

    def test_other_user_page_unknown_user_is_404(self):
        response = self.client.get(reverse("other_user_page", args=["ghost"]))
        self.assertEqual(response.status_code, 404)


class DisplayNameTests(TestCase):
    """The visible (display) name is changed from the user page. The
    cooldown between changes depends on the user's group priority:
    the higher the rank, the shorter the wait."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="namechanger",
            email="namechanger@example.com",
            password="test-pass-123",
        )

    def test_display_name_defaults_to_username(self):
        self.assertEqual(self.user.display_name, "namechanger")
        self.assertIsNone(self.user.display_name_changed_at)

    def test_user_page_offers_display_name_form_to_owner(self):
        self.client.login(username="namechanger", password="test-pass-123")
        response = self.client.get(reverse("my_user_page"))
        self.assertContains(response, 'name="display_name"')
        get_user_model().objects.create_user(
            username="onlooker",
            email="onlooker@example.com",
            password="test-pass-123",
        )
        response = self.client.get(reverse("other_user_page", args=["onlooker"]))
        self.assertNotContains(response, 'name="display_name"')

    def test_change_display_name_persists(self):
        self.client.login(username="namechanger", password="test-pass-123")
        response = self.client.post(
            reverse("change_display_name"), {"display_name": "Hangar Captain"}
        )
        self.assertRedirects(response, reverse("my_user_page"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Hangar Captain")
        self.assertIsNotNone(self.user.display_name_changed_at)
        response = self.client.get(reverse("my_user_page"))
        self.assertContains(response, "Hangar Captain")

    def test_unrelated_save_keeps_display_name(self):
        # Regression: save() used to reset display_name to username on
        # every save (e.g. when the language was changed).
        self.user.display_name = "Kept Name"
        self.user.save()
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Kept Name")

    def test_second_change_blocked_by_cooldown(self):
        self.client.login(username="namechanger", password="test-pass-123")
        self.client.post(reverse("change_display_name"), {"display_name": "First"})
        self.client.post(reverse("change_display_name"), {"display_name": "Second"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "First")

    def test_change_allowed_after_cooldown_expires(self):
        self.user.display_name = "First"
        self.user.display_name_changed_at = timezone.now() - datetime.timedelta(days=31)
        self.user.save()
        self.client.login(username="namechanger", password="test-pass-123")
        self.client.post(reverse("change_display_name"), {"display_name": "Second"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Second")

    def test_empty_and_duplicate_names_rejected(self):
        other = get_user_model().objects.create_user(
            username="nametaker",
            email="nametaker@example.com",
            password="test-pass-123",
        )
        self.client.login(username="namechanger", password="test-pass-123")
        self.client.post(reverse("change_display_name"), {"display_name": "   "})
        self.client.post(
            reverse("change_display_name"), {"display_name": other.display_name}
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "namechanger")
        self.assertIsNone(self.user.display_name_changed_at)

    def test_higher_rank_shortens_cooldown(self):
        group = Group.objects.create(name="Operator")
        GroupMetadata.objects.create(group=group, is_special=True, priority=3)
        self.user.groups.add(group)
        self.user.display_name = "First"
        self.user.display_name_changed_at = timezone.now() - datetime.timedelta(days=4)
        self.user.save()
        allowed, next_allowed, days = change_status(self.user)
        # Commoner (priority 0) waits 30 days, Operator (priority 3) waits 3
        self.assertEqual(days, 3)
        self.assertTrue(allowed)
        self.assertEqual(cooldown_days(0), 30)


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

    def test_user_page_offers_personal_toggle(self):
        get_user_model().objects.create_user(
            username="wintertester",
            email="wintertester@example.com",
            password="test-pass-123",
        )
        self.client.login(username="wintertester", password="test-pass-123")
        # The toggle lives on the user page now, not the dropdown
        response = self.client.get(reverse("my_user_page"))
        self.assertContains(response, 'id="winterToggle"')
        response = self.client.get("/community/")
        self.assertNotContains(response, 'id="winterToggle"')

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
