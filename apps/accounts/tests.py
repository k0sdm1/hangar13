import datetime
import re
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.context_processors import radio_enabled, winter_event
from apps.accounts.models import ONLINE_WINDOW, GroupMetadata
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
        self.assertContains(response, 'id="hangarRadioToggle"')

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
        self.assertNotContains(response, 'id="hangarRadioToggle"')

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


class RadioPreferenceTests(TestCase):
    """The header radio renders for everyone unless the visitor switched
    it off in the user page settings, which writes the radio_enabled
    cookie ("on"/"off") the context processor checks."""

    def setUp(self):
        self.factory = RequestFactory()

    def _request(self, cookie=None):
        request = self.factory.get("/")
        if cookie is not None:
            request.COOKIES["radio_enabled"] = cookie
        return request

    def test_radio_shows_without_cookie(self):
        self.assertTrue(radio_enabled(self._request())["radio_enabled"])

    def test_cookie_off_hides_the_radio(self):
        self.assertFalse(radio_enabled(self._request(cookie="off"))["radio_enabled"])

    def test_cookie_on_shows_the_radio(self):
        self.assertTrue(radio_enabled(self._request(cookie="on"))["radio_enabled"])

    def test_invalid_cookie_keeps_the_radio_on(self):
        self.assertTrue(radio_enabled(self._request(cookie="maybe"))["radio_enabled"])

    def test_page_renders_the_radio_by_default(self):
        response = self.client.get("/community/")
        self.assertContains(response, 'id="hangarRadio"')
        self.assertContains(response, 'id="hangarRadioHost"')

    def test_page_hides_the_radio_when_switched_off(self):
        self.client.cookies["radio_enabled"] = "off"
        response = self.client.get("/community/")
        self.assertNotContains(response, 'id="hangarRadio"')
        self.assertNotContains(response, 'id="hangarRadioHost"')

    def test_nav_list_keeps_the_profile_on_the_right_without_radio(self):
        # The radio plate normally carries the auto margin that pushes the
        # profile cluster to the right edge; without it the nav list gets a
        # modifier so the profile li takes over (assert on the rendered
        # class — the bare selector also lives in the stylesheet)
        markup = 'class="nav-list nav-list--no-radio"'
        response = self.client.get("/community/")
        self.assertNotContains(response, markup)
        self.client.cookies["radio_enabled"] = "off"
        response = self.client.get("/community/")
        self.assertContains(response, markup)

    def test_user_page_offers_the_radio_toggle(self):
        get_user_model().objects.create_user(
            username="radiotester",
            email="radiotester@example.com",
            password="test-pass-123",
        )
        self.client.login(username="radiotester", password="test-pass-123")
        # The toggle lives on the user page, next to the other settings
        response = self.client.get(reverse("my_user_page"))
        self.assertContains(response, 'id="hangarRadioToggle"')
        # ...and the switch reflects the current preference
        self.client.cookies["radio_enabled"] = "off"
        response = self.client.get(reverse("my_user_page"))
        self.assertContains(response, 'id="hangarRadioToggle"')
        self.assertNotContains(response, 'id="hangarRadio"')
        response = self.client.get("/community/")
        self.assertNotContains(response, 'id="hangarRadioToggle"')


class PasswordResetTests(TestCase):
    """Password recovery by email: request a one-time link, set a new
    password. Mail is captured by the locmem backend Django swaps in for
    tests, so mail.outbox holds the reset emails."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="resetuser",
            email="resetuser@example.com",
            password="test-pass-123",
        )

    def _link_from_outbox(self):
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        match = re.search(r"https?://\S+/user/reset/\S+", body)
        self.assertIsNotNone(match, "reset link missing from the email body")
        return match.group(0)

    def _request_link(self, email=None):
        self.client.post(reverse("password_reset"), {"email": email or self.user.email})
        return self._link_from_outbox()

    def test_reset_form_renders(self):
        response = self.client.get(reverse("password_reset"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="email"')

    def test_request_sends_link_to_the_address(self):
        response = self.client.post(
            reverse("password_reset"), {"email": self.user.email}
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self._link_from_outbox()

    def test_unknown_email_does_not_reveal_the_account(self):
        response = self.client.post(
            reverse("password_reset"), {"email": "ghost@example.com"}
        )
        # Same redirect as for a known address; no mail is sent
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(mail.outbox, [])

    def test_full_reset_flow(self):
        link = self._request_link()
        # The first GET moves the token into the session and redirects to
        # the token-less URL, so the token never leaks via Referer.
        response = self.client.get(link, follow=False)
        self.assertEqual(response.status_code, 302)
        confirm_url = response.url

        response = self.client.get(confirm_url)
        self.assertContains(response, 'name="new_password1"')
        # Both password fields get the registration-page visibility toggle
        self.assertEqual(response.content.count(b'class="password-toggle"'), 2)

        response = self.client.post(
            confirm_url,
            {
                "new_password1": "brand-new-pass-456",
                "new_password2": "brand-new-pass-456",
            },
        )
        self.assertRedirects(response, reverse("password_reset_complete"))

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("brand-new-pass-456"))
        self.assertFalse(
            self.client.login(username="resetuser", password="test-pass-123")
        )
        self.assertTrue(
            self.client.login(username="resetuser", password="brand-new-pass-456")
        )

    def test_invalid_token_shows_the_error_page(self):
        response = self.client.get(
            reverse("password_reset_confirm", args=["not-a-uid", "not-a-token"])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="new_password1"')
        self.assertContains(response, "invalid or has already been used")

    def test_link_is_single_use(self):
        link = self._request_link()
        response = self.client.get(link, follow=False)
        confirm_url = response.url
        self.client.post(
            confirm_url,
            {
                "new_password1": "brand-new-pass-456",
                "new_password2": "brand-new-pass-456",
            },
        )
        # Reusing the same link must land on the "invalid" page
        response = self.client.get(link, follow=False)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="new_password1"')

    def test_email_is_sent_in_the_users_own_language(self):
        get_user_model().objects.create_user(
            username="resetuser_ru",
            email="resetuser_ru@example.com",
            password="test-pass-123",
            language="ru-ru",
        )
        self._request_link(email="resetuser_ru@example.com")
        self.assertIn("Здравствуйте из Hangar 13.", mail.outbox[0].body)


class PresenceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="presencer",
            email="presencer@example.com",
            password="test-pass-123",
        )

    def test_is_online_follows_the_window(self):
        # Never seen before -> offline
        self.assertFalse(self.user.is_online)
        self.user.last_seen = timezone.now() - datetime.timedelta(minutes=1)
        self.assertTrue(self.user.is_online)
        self.user.last_seen = (
            timezone.now() - ONLINE_WINDOW - datetime.timedelta(seconds=1)
        )
        self.assertFalse(self.user.is_online)

    def test_request_stamps_last_seen(self):
        self.client.login(username="presencer", password="test-pass-123")
        self.client.get(reverse("my_user_page"))
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_seen)

    def test_last_seen_write_is_throttled(self):
        self.client.login(username="presencer", password="test-pass-123")
        stale = timezone.now() - datetime.timedelta(minutes=1)
        self.user.last_seen = stale
        self.user.save(update_fields=["last_seen"])
        self.client.get(reverse("my_user_page"))
        self.user.refresh_from_db()
        # Inside the window the timestamp must not be rewritten
        self.assertEqual(self.user.last_seen, stale)

    def test_online_endpoint_lists_active_users(self):
        self.user.last_seen = timezone.now()
        self.user.save(update_fields=["last_seen"])
        get_user_model().objects.create_user(
            username="slumberer",
            email="slumberer@example.com",
            password="test-pass-123",
        )
        response = self.client.get(reverse("api-user-online"))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["errors"])
        self.assertIn("presencer", payload["data"]["online"])
        self.assertNotIn("slumberer", payload["data"]["online"])

    def test_members_page_marks_online_members(self):
        self.user.last_seen = timezone.now()
        self.user.save(update_fields=["last_seen"])
        response = self.client.get(reverse("community:members"))
        self.assertContains(response, "member-presence is-online")
        self.assertContains(response, 'data-username="presencer"')

    def test_user_page_shows_presence(self):
        self.user.last_seen = timezone.now()
        self.user.save(update_fields=["last_seen"])
        response = self.client.get(reverse("other_user_page", args=["presencer"]))
        self.assertContains(response, "user-presence is-online")
