# Unit tests for the apps.accounts app. They cover the language switcher
# (user-page setting, saved preference beating the browser header), the
# user page (owner vs. visitor views), the visible (display) name change
# with its rank-based cooldown, the seasonal winter decorations, the
# header radio opt-out cookie, the email password-reset flow and the
# online-presence feature (last_seen stamping, online endpoint, roster
# markers).
#
# Run this suite per app: `manage.py test apps.accounts`. Both apps ship
# a top-level tests.py and the project inserts apps/ into sys.path, so
# one combined run trips a tests-module import collision — that error is
# a layout quirk, not a failing test.

import datetime
import re
from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts import turnstile
from apps.accounts.context_processors import radio_enabled, winter_event
from apps.accounts.models import ONLINE_WINDOW, GroupMetadata
from services.account.display_name import change_status, cooldown_days


class LanguageSwitchTests(TestCase):
    """Language selection lives on the user page: every configured
    language is offered there with its flag, and the saved choice beats
    the browser's Accept-Language header on every later request."""

    def setUp(self):
        """A user on the site default language, ready to switch it."""
        self.user = get_user_model().objects.create_user(
            username="langtester",
            email="langtester@example.com",
            password="test-pass-123",
        )

    def test_user_page_lists_all_configured_languages(self):
        """The picker renders one radio per configured language with an
        inline SVG flag (data: URIs, no image files), and the old header
        dropdown trigger is gone — the community page must not contain
        it anymore."""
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
        """The happy path: POSTing language=ru-ru with next=/community/
        saves the choice and bounces the user back there. Both fields
        are checked because CustomUser.save() copies language into
        preferred_language — the middleware activates the latter."""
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
        """After saving ru-ru, a request announcing English in
        Accept-Language still runs in ru-ru: LanguagePreferenceMiddleware
        activates the user's saved language over the browser header."""
        self.client.login(username="langtester", password="test-pass-123")
        self.client.post(
            reverse("change_language"),
            {"language": "ru-ru", "next": "/community/"},
        )
        response = self.client.get("/community/", HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual(response.wsgi_request.LANGUAGE_CODE, "ru-ru")

    def test_invalid_language_is_ignored(self):
        """The view only accepts codes present in settings.LANGUAGES, so
        "xx-xx" is dropped and the stored language stays at the site
        default."""
        self.client.login(username="langtester", password="test-pass-123")
        self.client.post(
            reverse("change_language"),
            {"language": "xx-xx", "next": "/community/"},
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, settings.LANGUAGE_CODE)

    def test_language_view_requires_login(self):
        """The endpoint is behind @login_required: an anonymous request
        is bounced to the login page instead of being processed."""
        response = self.client.get(reverse("change_language"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)


class UserPageTests(TestCase):
    """The user page at /user/ (and /user/<username>/) carries the user's
    profile and every setting a user can configure."""

    def setUp(self):
        """The page owner; other accounts are created per test where
        the visitor side of the page needs one."""
        self.user = get_user_model().objects.create_user(
            username="hangaruser",
            email="hangaruser@example.com",
            password="test-pass-123",
        )

    def test_my_page_requires_login(self):
        """The page is behind @login_required: an anonymous visitor is
        redirected to the login page."""
        response = self.client.get(reverse("my_user_page"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_my_page_renders_profile_and_settings(self):
        """The owner view shows private profile data (the e-mail) plus
        every settings widget the owner may toggle: winter event,
        language and the radio."""
        self.client.login(username="hangaruser", password="test-pass-123")
        response = self.client.get(reverse("my_user_page"))
        self.assertContains(response, "hangaruser")
        self.assertContains(response, "hangaruser@example.com")
        # Settings are only offered to the owner
        self.assertContains(response, 'id="winterToggle"')
        self.assertContains(response, 'name="language"')
        self.assertContains(response, 'id="hangarRadioToggle"')

    def test_other_user_page_hides_email_and_settings(self):
        """Visiting someone else's page shows their public identity but
        nothing private: no e-mail and no settings widgets, because the
        view passes is_owner=false to the template for anyone but the
        profile user."""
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
        """A username with no account raises Http404 in the view — a
        plain 404, not an empty or half-rendered page."""
        response = self.client.get(reverse("other_user_page", args=["ghost"]))
        self.assertEqual(response.status_code, 404)


class DisplayNameTests(TestCase):
    """The visible (display) name is changed from the user page. The
    cooldown between changes depends on the user's group priority:
    the higher the rank, the shorter the wait."""

    def setUp(self):
        """The name changer; other accounts are created per test where
        the uniqueness rule or the visitor side needs one."""
        self.user = get_user_model().objects.create_user(
            username="namechanger",
            email="namechanger@example.com",
            password="test-pass-123",
        )

    def test_display_name_defaults_to_username(self):
        """A fresh account gets display_name = username on its first
        save (save() initializes it once) and no change timestamp —
        changed_at stays None until the user actually changes it, and
        that timestamp is what starts the cooldown clock."""
        self.assertEqual(self.user.display_name, "namechanger")
        self.assertIsNone(self.user.display_name_changed_at)

    def test_user_page_offers_display_name_form_to_owner(self):
        """The form is owner-only: the own page contains the
        display_name input, another user's page does not."""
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
        """The happy path: a valid POST saves the new name, stamps
        display_name_changed_at (starting the cooldown) and redirects
        back to the user page, which now shows the new name."""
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
        """Regression guard: save() used to reset display_name to the
        username on every save — changing the language, say, would
        silently wipe a chosen name. Now the name is only initialized
        when empty, so unrelated saves keep it."""
        # Regression: save() used to reset display_name to username on
        # every save (e.g. when the language was changed).
        self.user.display_name = "Kept Name"
        self.user.save()
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Kept Name")

    def test_second_change_blocked_by_cooldown(self):
        """The cooldown in action: a second change immediately after
        the first is refused (a Commoner — priority 0 — waits 30 days),
        so the stored name stays "First" and the second POST changes
        nothing."""
        self.client.login(username="namechanger", password="test-pass-123")
        self.client.post(reverse("change_display_name"), {"display_name": "First"})
        self.client.post(reverse("change_display_name"), {"display_name": "Second"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "First")

    def test_change_allowed_after_cooldown_expires(self):
        """Back-dating display_name_changed_at 31 days puts the user
        past the Commoner 30-day wait, so change_status() reports the
        change as allowed and the next POST goes through."""
        self.user.display_name = "First"
        self.user.display_name_changed_at = timezone.now() - datetime.timedelta(days=31)
        self.user.save()
        self.client.login(username="namechanger", password="test-pass-123")
        self.client.post(reverse("change_display_name"), {"display_name": "Second"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Second")

    def test_empty_and_duplicate_names_rejected(self):
        """Two rejection paths in one test: a whitespace-only name is
        stripped and refused as empty, and a name already taken by
        another user (case-insensitive, excluding self) is refused as
        duplicate. Neither attempt touches the stored name or the
        cooldown timestamp — both stay at their pre-attempt values."""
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
        """The rank-based part of the cooldown: an "Operator" group
        carrying GroupMetadata.priority 3 maps to a 3-day wait via
        cooldown_days(), and change_status() reports the change as
        allowed once 4 days have passed. The Commoner baseline
        (priority 0 -> 30 days) is asserted alongside so the table's
        shape cannot silently change."""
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
        """No user needed — the event is decided per request, so the
        tests drive the context processor with bare requests."""
        self.factory = RequestFactory()

    def _request(self, cookie=None):
        """A bare GET request optionally carrying the winter_event
        cookie, which is all the context processor reads."""
        request = self.factory.get("/")
        if cookie is not None:
            request.COOKIES["winter_event"] = cookie
        return request

    def _freeze_date(self, day):
        """Patches timezone.localdate as seen by the context processor,
        so the season checks run against a fixed calendar date instead
        of the real today."""
        return mock.patch(
            "apps.accounts.context_processors.timezone.localdate",
            return_value=day,
        )

    @override_settings(WINTER_EVENT_OVERRIDE=None)
    def test_season_boundaries(self):
        """The calendar window with no overrides in play: the event is
        on from Dec 1 through Jan 6 (Epiphany, the last day) and off on
        the days around it. Each date is checked with the clock frozen
        to it, so the whole range is covered without waiting for real
        dates."""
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
        """The WINTER_EVENT_OVERRIDE setting has top precedence: forcing
        it on wins even in summer and against a personal cookie that
        says off — it is the debug/admin lever, so nothing may outrank
        it."""
        with self._freeze_date(datetime.date(2026, 7, 15)):  # summer
            result = winter_event(self._request(cookie="off"))["winter_event"]
        self.assertTrue(result)

    @override_settings(WINTER_EVENT_OVERRIDE=False)
    def test_setting_override_forces_off(self):
        """The mirror of the test above: forcing the setting off wins
        even on Dec 25 against a cookie that says on."""
        with self._freeze_date(datetime.date(2026, 12, 25)):  # winter
            result = winter_event(self._request(cookie="on"))["winter_event"]
        self.assertFalse(result)

    @override_settings(WINTER_EVENT_OVERRIDE=None)
    def test_personal_cookie_overrides_the_season(self):
        """With no setting override, the visitor's cookie sits between
        the setting and the calendar: in summer, cookie "on" turns the
        event on and "off" turns it off."""
        with self._freeze_date(datetime.date(2026, 7, 15)):  # summer
            on = winter_event(self._request(cookie="on"))["winter_event"]
            off = winter_event(self._request(cookie="off"))["winter_event"]
        self.assertTrue(on)
        self.assertFalse(off)

    @override_settings(WINTER_EVENT_OVERRIDE=None)
    def test_invalid_cookie_falls_back_to_season(self):
        """Only the literal values "on"/"off" are understood: an unknown
        cookie value is ignored and the calendar decides (Dec 25 ->
        on)."""
        with self._freeze_date(datetime.date(2026, 12, 25)):  # winter
            result = winter_event(self._request(cookie="maybe"))["winter_event"]
        self.assertTrue(result)

    def test_page_marks_body_when_event_is_on(self):
        """End-to-end through the test client: with the event forced
        on, the rendered page carries the winter-event class that
        switches the decorations on."""
        with override_settings(WINTER_EVENT_OVERRIDE=True):
            response = self.client.get("/community/")
        self.assertContains(response, 'class="winter-event"')

    def test_page_has_no_event_class_when_off(self):
        """The mirror image: forced off, the page has no winter class
        and no header lights — the seasonal markup is fully absent, not
        just hidden."""
        with override_settings(WINTER_EVENT_OVERRIDE=False):
            response = self.client.get("/community/")
        self.assertNotContains(response, 'class="winter-event"')
        self.assertNotContains(response, 'id="headerLights"')

    def test_user_page_offers_personal_toggle(self):
        """The personal on/off toggle lives on the user page only — the
        community page must not render it."""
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
        """The ambience is event-driven but live-switchable: both the
        seasonal (snow) and non-seasonal (dust/ember) generators ship in
        every page, so the user-page toggle can flip the decorations
        without a reload. The event state only decides what runs first —
        with the event off the page carries no winter-event class, so
        the dust/embers side is the one that starts."""
        with override_settings(WINTER_EVENT_OVERRIDE=False):
            response = self.client.get("/community/")
        self.assertContains(response, "createDust")
        self.assertContains(response, "createEmber")
        # The snow generator is present for the reverse switch — the
        # toggle needs it at runtime even while winter is off.
        self.assertContains(response, "createSnow")
        self.assertNotContains(response, 'class="winter-event"')

    def test_snow_replaces_dust_when_event_is_on(self):
        """With the event on, snow is the ambience that runs: the body
        carries the winter-event class, which starts the snow system on
        load. The dust/ember generators are still in the page — the
        toggle needs them to switch back — but startWinter() stops them,
        so the two ambience sets never run together."""
        with override_settings(WINTER_EVENT_OVERRIDE=True):
            response = self.client.get("/community/")
        self.assertContains(response, "createSnow")
        self.assertContains(response, 'class="winter-event"')
        self.assertContains(response, "createDust")
        self.assertContains(response, "createEmber")


class RadioPreferenceTests(TestCase):
    """The header radio renders for everyone unless the visitor switched
    it off in the user page settings, which writes the radio_enabled
    cookie ("on"/"off") the context processor checks."""

    def setUp(self):
        """No user needed — visibility is cookie-driven, decided per
        request."""
        self.factory = RequestFactory()

    def _request(self, cookie=None):
        """A bare GET request optionally carrying the radio_enabled
        cookie, which is all the context processor reads."""
        request = self.factory.get("/")
        if cookie is not None:
            request.COOKIES["radio_enabled"] = cookie
        return request

    def test_radio_shows_without_cookie(self):
        """Opt-out only: no cookie means the default, and the default
        is on."""
        self.assertTrue(radio_enabled(self._request())["radio_enabled"])

    def test_cookie_off_hides_the_radio(self):
        """The literal value "off" is the only thing that hides the
        player."""
        self.assertFalse(radio_enabled(self._request(cookie="off"))["radio_enabled"])

    def test_cookie_on_shows_the_radio(self):
        """The explicit "on" cookie keeps the player visible — same
        outcome as the default, checked separately so an accidental
        inversion of the default cannot pass unnoticed."""
        self.assertTrue(radio_enabled(self._request(cookie="on"))["radio_enabled"])

    def test_invalid_cookie_keeps_the_radio_on(self):
        """Any cookie value other than "off" falls through to the
        default-on branch — the check is an exact string comparison."""
        self.assertTrue(radio_enabled(self._request(cookie="maybe"))["radio_enabled"])

    def test_page_renders_the_radio_by_default(self):
        """End-to-end: a plain GET of the community page includes both
        the radio host (the mount point) and the player itself."""
        response = self.client.get("/community/")
        self.assertContains(response, 'id="hangarRadio"')
        self.assertContains(response, 'id="hangarRadioHost"')

    def test_page_hides_the_radio_when_switched_off(self):
        """Cookies set on the test client are sent with the request, so
        the off cookie really removes both radio elements from the
        rendered page."""
        self.client.cookies["radio_enabled"] = "off"
        response = self.client.get("/community/")
        self.assertNotContains(response, 'id="hangarRadio"')
        self.assertNotContains(response, 'id="hangarRadioHost"')

    def test_nav_list_keeps_the_profile_on_the_right_without_radio(self):
        """Layout regression guard: the radio plate normally carries the
        auto margin that pushes the profile cluster to the right edge.
        When the radio is gone the nav list needs the nav-list--no-radio
        modifier so the profile li takes the margin over. The assertion
        checks the full class attribute, because the bare selector also
        lives in the stylesheet and would match there too."""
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
        """The personal toggle lives on the user page only, next to the
        other settings. With the preference switched off the toggle
        still renders (it must show the current state and let the user
        switch back), while the header player disappears from every
        page, the user page included; the community page never renders
        the toggle."""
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


@override_settings(TURNSTILE_ENABLED=False)
class PasswordResetTests(TestCase):
    """Password recovery by email: request a one-time link, set a new
    password. Mail is captured by the locmem backend Django swaps in for
    tests, so mail.outbox holds the reset emails.

    The captcha gate is switched off for the whole class: these tests
    exercise the reset flow itself, and the gate (which would reject
    every token-less submission) has dedicated tests of its own below
    (TurnstileTests / TurnstileVerifyTests)."""

    def setUp(self):
        """The account whose password gets reset; its e-mail address
        receives the link."""
        self.user = get_user_model().objects.create_user(
            username="resetuser",
            email="resetuser@example.com",
            password="test-pass-123",
        )

    def _link_from_outbox(self):
        """Pull the reset URL out of the captured mail: exactly one
        message must have been sent, and its body must contain a
        /user/reset/<uid>/<token>/ link. Failing here with a clear
        message is better than a confusing failure later in the flow."""
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        match = re.search(r"https?://\S+/user/reset/\S+", body)
        self.assertIsNotNone(match, "reset link missing from the email body")
        return match.group(0)

    def _request_link(self, email=None):
        """POST the reset request for the given address (the fixture
        user's by default) and return the link from the mail."""
        self.client.post(reverse("password_reset"), {"email": email or self.user.email})
        return self._link_from_outbox()

    def test_reset_form_renders(self):
        """The request form is reachable and carries the e-mail field
        the view posts to."""
        response = self.client.get(reverse("password_reset"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="email"')

    def test_request_sends_link_to_the_address(self):
        """The happy request path: the form redirects to the "done"
        screen and the mail lands in the recipient's inbox with the
        reset link."""
        response = self.client.post(
            reverse("password_reset"), {"email": self.user.email}
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self._link_from_outbox()

    def test_unknown_email_does_not_reveal_the_account(self):
        """Anti-enumeration: an unknown address gets the same redirect
        as a known one and no mail is sent, so an attacker probing the
        form cannot tell which e-mails own accounts."""
        response = self.client.post(
            reverse("password_reset"), {"email": "ghost@example.com"}
        )
        # Same redirect as for a known address; no mail is sent
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(mail.outbox, [])

    def test_full_reset_flow(self):
        """The complete loop, from mailed link to working login:
        - the first GET on the link 302s to a token-less URL (the token
          moves into the session, so it cannot leak via Referer),
        - the confirm page carries both password fields, each with the
          registration-page visibility toggle — hence the count of 2,
        - POSTing a matching pair redirects to the completion screen,
        - the stored password verifies, the old one no longer logs in,
          the new one does."""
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
        """A garbage uid/token renders the confirm template in its
        invalid state: no password form, just the "invalid or has
        already been used" notice."""
        response = self.client.get(
            reverse("password_reset_confirm", args=["not-a-uid", "not-a-token"])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="new_password1"')
        self.assertContains(response, "invalid or has already been used")

    def test_link_is_single_use(self):
        """Tokens are one-time: after a successful reset the same link
        lands on the invalid page instead of the form, so a leaked link
        cannot be replayed."""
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
        """LocalizedPasswordResetForm renders the mail in the recipient's
        saved language instead of the request's: a ru-ru account gets
        the Russian greeting even though the test request itself speaks
        the default language."""
        get_user_model().objects.create_user(
            username="resetuser_ru",
            email="resetuser_ru@example.com",
            password="test-pass-123",
            language="ru-ru",
        )
        self._request_link(email="resetuser_ru@example.com")
        self.assertIn("Здравствуйте из Hangar 13.", mail.outbox[0].body)


class TurnstileTests(TestCase):
    """The Cloudflare Turnstile gate on the auth forms (registration,
    login, password-reset request): the widget only renders while
    enforcement is on, and no submission passes unless Cloudflare would
    accept its token. The siteverify call itself is mocked throughout —
    these tests pin the gate's wiring, not Cloudflare's service."""

    def setUp(self):
        """An existing account, used to prove that a gated login either
        lets the right credentials through or blocks everyone."""
        self.user = get_user_model().objects.create_user(
            username="turnstileuser",
            email="turnstileuser@example.com",
            password="test-pass-123",
        )

    def _captcha_error(self, response):
        """Whether the re-rendered form carries the captcha failure.
        Checked via as_data() by error code rather than message text,
        so the assertion does not depend on the active translation
        (iterating form.errors directly yields plain strings — Django
        6.1 unwraps the ValidationError messages there)."""
        form = response.context["form"]
        return any(
            error.code == "turnstile"
            for error_list in form.errors.as_data().values()
            for error in error_list
        )

    def test_auth_pages_render_the_widget_when_enabled(self):
        """With enforcement on, all three gated pages render the widget:
        the container div, the public site key and the api.js loader."""
        with self.settings(TURNSTILE_ENABLED=True, TURNSTILE_SITE_KEY="0xTESTKEY"):
            for url in (
                reverse("login"),
                reverse("register"),
                reverse("password_reset"),
            ):
                with self.subTest(url=url):
                    response = self.client.get(url)
                    self.assertContains(response, "cf-turnstile")
                    self.assertContains(response, 'data-sitekey="0xTESTKEY"')
                    self.assertContains(
                        response, "challenges.cloudflare.com/turnstile/v0/api.js"
                    )

    def test_no_widget_without_enforcement(self):
        """Without a secret key (enforcement off) the pages stay
        captcha-free; token-less submissions then pass, which the rest
        of this suite covers."""
        with self.settings(TURNSTILE_ENABLED=False):
            response = self.client.get(reverse("login"))
            self.assertNotContains(response, "cf-turnstile")

    def test_login_post_without_token_is_rejected(self):
        """A bot posting correct credentials without solving the
        captcha gets the captcha error back and stays logged out."""
        with self.settings(TURNSTILE_ENABLED=True):
            with mock.patch("apps.accounts.forms.verify_turnstile", return_value=False):
                response = self.client.post(
                    reverse("login"),
                    {"username": "turnstileuser", "password": "test-pass-123"},
                )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(self._captcha_error(response))
            # Still logged out: the protected page bounces to login
            response = self.client.get(reverse("my_user_page"))
            self.assertEqual(response.status_code, 302)

    def test_login_post_with_verified_token_logs_in(self):
        """The same credentials pass once Cloudflare accepts the token
        (mocked): the gate blocks unverified submissions only."""
        with self.settings(TURNSTILE_ENABLED=True):
            with mock.patch("apps.accounts.forms.verify_turnstile", return_value=True):
                response = self.client.post(
                    reverse("login"),
                    {"username": "turnstileuser", "password": "test-pass-123"},
                )
            self.assertEqual(response.status_code, 302)
            response = self.client.get(reverse("my_user_page"))
            self.assertEqual(response.status_code, 200)

    def test_registration_without_token_creates_no_user(self):
        """A registration that skips the captcha is rejected and no
        account is created."""
        with self.settings(TURNSTILE_ENABLED=True):
            with mock.patch("apps.accounts.forms.verify_turnstile", return_value=False):
                response = self.client.post(
                    reverse("register"),
                    {
                        "username": "gatedbot",
                        "email": "gatedbot@example.com",
                        "password": "test-pass-123",
                        "password_again": "test-pass-123",
                        "language": "en-us",
                    },
                )
            self.assertTrue(self._captcha_error(response))
            self.assertFalse(
                get_user_model().objects.filter(username="gatedbot").exists()
            )

    def test_reset_request_without_token_sends_no_mail(self):
        """The password-reset request without a verified captcha sends
        nothing — known addresses included, so the form cannot be used
        to spray reset mails or probe accounts."""
        with self.settings(TURNSTILE_ENABLED=True):
            with mock.patch("apps.accounts.forms.verify_turnstile", return_value=False):
                response = self.client.post(
                    reverse("password_reset"), {"email": self.user.email}
                )
            self.assertTrue(self._captcha_error(response))
            self.assertEqual(mail.outbox, [])

    def test_reset_request_with_verified_token_sends_the_link(self):
        """With Cloudflare accepting the token (mocked), the reset
        request proceeds and the mail lands as usual."""
        with self.settings(TURNSTILE_ENABLED=True):
            with mock.patch("apps.accounts.forms.verify_turnstile", return_value=True):
                response = self.client.post(
                    reverse("password_reset"), {"email": self.user.email}
                )
            self.assertRedirects(response, reverse("password_reset_done"))
            self.assertEqual(len(mail.outbox), 1)


class TurnstileVerifyTests(TestCase):
    """The siteverify call behind the gate (apps.accounts.turnstile):
    fail-closed on every failure mode — that is what keeps the forms
    shut when Cloudflare is unreachable or the configuration is broken.
    The HTTP call itself is mocked."""

    def test_disabled_enforcement_accepts_everything(self):
        """With no secret key configured the verifier accepts any
        token (including none) without calling Cloudflare."""
        with self.settings(TURNSTILE_ENABLED=False):
            self.assertTrue(turnstile.verify(""))
            self.assertTrue(turnstile.verify("whatever"))

    def test_missing_token_is_rejected(self):
        """Enforcement on but no token posted (the widget was skipped):
        rejected without any network call."""
        with self.settings(TURNSTILE_ENABLED=True, TURNSTILE_SECRET_KEY="secret"):
            with mock.patch("apps.accounts.turnstile.requests.post") as post:
                self.assertFalse(turnstile.verify(""))
            post.assert_not_called()

    def test_network_failure_is_rejected(self):
        """An unreachable siteverify API must not become an open door:
        the exception is caught and the token rejected (fail closed)."""
        with self.settings(TURNSTILE_ENABLED=True, TURNSTILE_SECRET_KEY="secret"):
            with mock.patch(
                "apps.accounts.turnstile.requests.post",
                side_effect=requests.RequestException("unreachable"),
            ):
                self.assertFalse(turnstile.verify("token"))

    def test_cloudflare_success_is_accepted(self):
        """A Cloudflare 'success' passes, and the secret plus the
        visitor's IP travel to siteverify as the extra anti-bot signal."""
        with self.settings(TURNSTILE_ENABLED=True, TURNSTILE_SECRET_KEY="secret"):
            with mock.patch("apps.accounts.turnstile.requests.post") as post:
                post.return_value.json.return_value = {"success": True}
                self.assertTrue(turnstile.verify("token", "203.0.113.7"))
            payload = post.call_args.kwargs["data"]
            self.assertEqual(payload["secret"], "secret")
            self.assertEqual(payload["response"], "token")
            self.assertEqual(payload["remoteip"], "203.0.113.7")

    def test_cloudflare_rejection_is_reported(self):
        """Anything other than success — e.g. an expired or duplicate
        token — fails the gate."""
        with self.settings(TURNSTILE_ENABLED=True, TURNSTILE_SECRET_KEY="secret"):
            with mock.patch("apps.accounts.turnstile.requests.post") as post:
                post.return_value.json.return_value = {
                    "success": False,
                    "error-codes": ["invalid-input-response"],
                }
                self.assertFalse(turnstile.verify("token"))


class PresenceTests(TestCase):
    """The online-presence feature: LastSeenMiddleware stamps
    authenticated users (throttled to one write per ONLINE_WINDOW),
    the is_online property derives the indicator from that timestamp,
    and the roster page, the user page and the online API endpoint
    surface it to visitors."""

    def setUp(self):
        """The user whose presence is tracked; other accounts are
        created per test where the contrast (online vs. offline) needs
        one."""
        self.user = get_user_model().objects.create_user(
            username="presencer",
            email="presencer@example.com",
            password="test-pass-123",
        )

    def test_is_online_follows_the_window(self):
        """The is_online property against ONLINE_WINDOW (3 minutes):
        never seen -> offline; seen a minute ago -> online; seen just
        past the window -> offline. The boundary on both sides is what
        makes the indicator trustworthy."""
        # Never seen before -> offline
        self.assertFalse(self.user.is_online)
        self.user.last_seen = timezone.now() - datetime.timedelta(minutes=1)
        self.assertTrue(self.user.is_online)
        self.user.last_seen = (
            timezone.now() - ONLINE_WINDOW - datetime.timedelta(seconds=1)
        )
        self.assertFalse(self.user.is_online)

    def test_request_stamps_last_seen(self):
        """LastSeenMiddleware stamps a user whose last_seen is None on
        their first request — after visiting the user page the
        timestamp exists, which is what makes is_online possible at
        all."""
        self.client.login(username="presencer", password="test-pass-123")
        self.client.get(reverse("my_user_page"))
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_seen)

    def test_last_seen_write_is_throttled(self):
        """The throttle: a last_seen already inside the window is not
        rewritten. One minute before now, a request must leave the
        timestamp untouched — one write per window instead of one per
        request keeps it off the hot path."""
        self.client.login(username="presencer", password="test-pass-123")
        stale = timezone.now() - datetime.timedelta(minutes=1)
        self.user.last_seen = stale
        self.user.save(update_fields=["last_seen"])
        self.client.get(reverse("my_user_page"))
        self.user.refresh_from_db()
        # Inside the window the timestamp must not be rewritten
        self.assertEqual(self.user.last_seen, stale)

    def test_online_endpoint_lists_active_users(self):
        """The API endpoint answers with the usernames active within
        the window: the freshly stamped user appears in the list, the
        never-active one does not — the same filter the pages use, so
        polling the endpoint matches the rendered indicators."""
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
        """The roster page renders the presence marker (the
        member-presence is-online class) plus a data-username hook —
        the polling script matches those hooks against the online
        endpoint's response to refresh the indicators without a reload."""
        self.user.last_seen = timezone.now()
        self.user.save(update_fields=["last_seen"])
        response = self.client.get(reverse("community:members"))
        self.assertContains(response, "member-presence is-online")
        self.assertContains(response, 'data-username="presencer"')

    def test_user_page_shows_presence(self):
        """The same indicator shows on another user's public page, so
        visitors can see whether the profile owner is around."""
        self.user.last_seen = timezone.now()
        self.user.save(update_fields=["last_seen"])
        response = self.client.get(reverse("other_user_page", args=["presencer"]))
        self.assertContains(response, "user-presence is-online")


class MinecraftNicknameCheckTests(TestCase):
    """The essay review page verifies a candidate's MC nickname through
    the check-minecraft-nickname endpoint, which proxies the official
    Mojang profile service (requests.get is mocked throughout)."""

    def _check(self, nickname):
        return self.client.get(
            reverse("api-user-check-minecraft-nickname", kwargs={"nickname": nickname})
        )

    @mock.patch("services.account.get_minecraft_uuid.get")
    def test_existing_nickname_is_reported_as_found(self, mock_get):
        """A 200 from Mojang means the nickname is a real account: the
        endpoint answers 200 with found=True and the canonical name."""
        mock_get.return_value = mock.Mock(
            status_code=200,
            json=mock.Mock(return_value={"id": "069a79", "name": "Notch"}),
        )
        response = self._check("Notch")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["errors"])
        self.assertTrue(payload["data"]["found"])
        self.assertEqual(payload["data"]["name"], "Notch")

    @mock.patch("services.account.get_minecraft_uuid.get")
    def test_unknown_nickname_is_not_an_error(self, mock_get):
        """Mojang's 404 for an unknown name is a valid answer — the
        endpoint still returns 200, with found=False."""
        mock_get.return_value = mock.Mock(status_code=404)
        response = self._check("NoSuchPlayer123")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["errors"])
        self.assertFalse(payload["data"]["found"])

    @mock.patch("services.account.get_minecraft_uuid.get")
    def test_malformed_nickname_is_rejected_without_calling_mojang(self, mock_get):
        """Input outside the 3-16 A-Za-z0-9_ rule never reaches the
        upstream service and comes back as an error."""
        response = self._check("ab")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["errors"])
        mock_get.assert_not_called()

    @mock.patch("services.account.get_minecraft_uuid.get")
    def test_upstream_failure_is_reported_as_error(self, mock_get):
        """A failing Mojang response (or an unreachable service) surfaces
        as errors=True instead of a fake 'not found'."""
        mock_get.return_value = mock.Mock(status_code=500)
        self.assertEqual(self._check("Notch").status_code, 400)

        mock_get.side_effect = requests.exceptions.RequestException
        response = self._check("Notch")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["errors"])
