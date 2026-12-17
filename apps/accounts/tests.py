from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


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
