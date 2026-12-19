from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import GroupMetadata
from apps.community.models import SERVER_PLAYER_GROUP, Essay, Project
from apps.community.views.views import RULES_AGREEMENT_SESSION_KEY

User = get_user_model()

WORTHY_ESSAY = " ".join(["word"] * 300)


class ServerWhitelistTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="candidate", password="test-pass-123"
        )

    def agree_rules(self):
        """Pass the rules gate: set the session flag the entrance checks."""
        session = self.client.session
        session[RULES_AGREEMENT_SESSION_KEY] = True
        session.save()

    def test_server_page_is_public(self):
        response = self.client.get(reverse("community:server"))
        self.assertEqual(response.status_code, 200)

    def test_entrance_requires_login(self):
        response = self.client.get(reverse("community:server_entrance"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('community:server_entrance')}",
        )

    def test_short_essay_is_rejected(self):
        self.client.force_login(self.user)
        self.agree_rules()
        response = self.client.post(
            reverse("community:server_entrance"),
            {"minecraft_username": "Candidate", "text": "too short"},
        )
        self.assertEqual(response.status_code, 200)  # form re-rendered with errors
        self.assertContains(response, "300")
        self.assertEqual(Essay.objects.count(), 0)

    def test_invalid_minecraft_username_is_rejected(self):
        self.client.force_login(self.user)
        self.agree_rules()
        response = self.client.post(
            reverse("community:server_entrance"),
            {"minecraft_username": "bad name!", "text": WORTHY_ESSAY},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Essay.objects.count(), 0)

    def test_valid_application_creates_essay_and_redirects(self):
        self.client.force_login(self.user)
        self.agree_rules()
        response = self.client.post(
            reverse("community:server_entrance"),
            {"minecraft_username": "Candidate", "text": WORTHY_ESSAY},
        )
        self.assertRedirects(response, reverse("community:server"))
        essay = Essay.objects.get()
        self.assertEqual(essay.user, self.user)
        self.assertEqual(essay.minecraft_username, "Candidate")
        self.assertEqual(essay.status, Essay.Status.CREATED)

    def test_pending_application_blocks_new_one(self):
        self.client.force_login(self.user)
        self.agree_rules()
        url = reverse("community:server_entrance")
        self.client.post(url, {"minecraft_username": "Candidate", "text": WORTHY_ESSAY})
        response = self.client.post(
            url, {"minecraft_username": "Candidate2", "text": WORTHY_ESSAY}
        )
        self.assertRedirects(response, reverse("community:server"))
        self.assertEqual(Essay.objects.count(), 1)

    def test_approval_grants_server_player_role(self):
        self.client.force_login(self.user)
        self.agree_rules()
        url = reverse("community:server_entrance")
        self.client.post(url, {"minecraft_username": "Candidate", "text": WORTHY_ESSAY})
        essay = Essay.objects.get()
        essay.status = Essay.Status.APPROVED
        essay.save()
        self.assertTrue(self.user.groups.filter(name=SERVER_PLAYER_GROUP).exists())

    def test_member_cannot_apply_again(self):
        group, _ = Group.objects.get_or_create(name=SERVER_PLAYER_GROUP)
        self.user.groups.add(group)
        self.client.force_login(self.user)
        response = self.client.get(reverse("community:server_entrance"))
        self.assertRedirects(response, reverse("community:server"))

    def test_server_page_renders_in_every_state(self):
        self.client.force_login(self.user)
        self.agree_rules()
        url = reverse("community:server")
        entrance = reverse("community:server_entrance")

        # No application yet
        response = self.client.get(url)
        self.assertContains(response, "NO APPLICATION YET")

        # Pending
        self.client.post(
            entrance, {"minecraft_username": "Candidate", "text": WORTHY_ESSAY}
        )
        response = self.client.get(url)
        self.assertContains(response, "UNDER REVIEW")

        # Denied -> can retry
        essay = Essay.objects.get()
        essay.status = Essay.Status.REJECTED
        essay.save()
        response = self.client.get(url)
        self.assertContains(response, "DENIED")

        # Approved -> member
        essay.status = Essay.Status.APPROVED
        essay.save()
        response = self.client.get(url)
        self.assertContains(response, "ACCEPTED")

    def test_essay_archive_lists_all_essays_newest_first(self):
        self.client.force_login(self.user)
        url = reverse("community:server")
        entrance = reverse("community:server_entrance")

        self.agree_rules()
        self.client.post(
            entrance, {"minecraft_username": "OldName", "text": WORTHY_ESSAY}
        )
        essay = Essay.objects.get()
        essay.status = Essay.Status.REJECTED
        essay.save()

        self.agree_rules()
        self.client.post(
            entrance, {"minecraft_username": "NewName", "text": WORTHY_ESSAY}
        )

        response = self.client.get(url)
        content = response.content.decode()
        self.assertContains(response, "essay-entry--rejected")
        self.assertContains(response, "essay-entry--created")
        # Newest essay first in the archive.
        self.assertLess(content.index("NewName"), content.index("OldName"))

    def test_rejected_candidate_can_submit_again(self):
        self.client.force_login(self.user)
        url = reverse("community:server_entrance")
        self.agree_rules()
        self.client.post(url, {"minecraft_username": "Candidate", "text": WORTHY_ESSAY})
        essay = Essay.objects.get()
        essay.status = Essay.Status.REJECTED
        essay.save()

        # The agreement was consumed by the first application, so the
        # rejected candidate must accept the rules again.
        self.agree_rules()
        response = self.client.post(
            url, {"minecraft_username": "Candidate", "text": WORTHY_ESSAY}
        )
        self.assertRedirects(response, reverse("community:server"))
        self.assertEqual(Essay.objects.count(), 2)


class RulesAgreementTests(TestCase):
    """The rules page is the gate in front of the whitelist application:
    a candidate must accept the rules before the essay form opens. The
    agreement lasts for one application — submitting an essay consumes
    it, so every new application is agreed once and only once."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="candidate", password="test-pass-123"
        )

    def test_rules_page_renders_for_anonymous(self):
        response = self.client.get(reverse("community:rules"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "COMMUNITY RULES")
        # Anonymous visitors cannot agree; they get a login prompt instead.
        self.assertNotContains(response, "I ACCEPT THE RULES")
        self.assertContains(response, reverse("login"))

    def test_entrance_redirects_to_rules_without_agreement(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("community:server_entrance"))
        self.assertRedirects(response, reverse("community:rules"))

    def test_accept_rules_opens_the_essay_form(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("community:rules"), {"action": "accept"})
        self.assertRedirects(response, reverse("community:server_entrance"))
        response = self.client.get(reverse("community:server_entrance"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PROVE YOUR WORTH")

    def test_refuse_rules_returns_to_the_community_page(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("community:rules"), {"action": "deny"})
        self.assertRedirects(response, f"{reverse('community:index')}?rules=denied")
        response = self.client.get(response.url)
        self.assertContains(response, "not worthy")

    def test_accepted_rules_page_offers_the_essay_form(self):
        self.client.force_login(self.user)
        session = self.client.session
        session[RULES_AGREEMENT_SESSION_KEY] = True
        session.save()
        response = self.client.get(reverse("community:rules"))
        self.assertContains(response, reverse("community:server_entrance"))

    def test_agreement_is_consumed_by_the_application(self):
        self.client.force_login(self.user)
        self.client.post(reverse("community:rules"), {"action": "accept"})
        self.client.post(
            reverse("community:server_entrance"),
            {"minecraft_username": "Candidate", "text": WORTHY_ESSAY},
        )
        # The agreement was given for this application only; submitting
        # the essay consumes it.
        self.assertNotIn(RULES_AGREEMENT_SESSION_KEY, self.client.session)

    def test_new_application_after_denial_requires_fresh_agreement(self):
        self.client.force_login(self.user)
        self.client.post(reverse("community:rules"), {"action": "accept"})
        self.client.post(
            reverse("community:server_entrance"),
            {"minecraft_username": "Candidate", "text": WORTHY_ESSAY},
        )
        essay = Essay.objects.get()
        essay.status = Essay.Status.REJECTED
        essay.save()

        # The gate sends the rejected candidate back to the rules.
        response = self.client.get(reverse("community:server_entrance"))
        self.assertRedirects(response, reverse("community:rules"))

        # A fresh agreement opens the form again.
        self.client.post(reverse("community:rules"), {"action": "accept"})
        response = self.client.post(
            reverse("community:server_entrance"),
            {"minecraft_username": "Candidate", "text": WORTHY_ESSAY},
        )
        self.assertRedirects(response, reverse("community:server"))
        self.assertEqual(Essay.objects.count(), 2)


class ServerReviewTests(TestCase):
    """The warden console: priority-gated review of pending essays."""

    def setUp(self):
        self.reviewer = User.objects.create_user(
            username="warden", password="test-pass-123", email="warden@example.com"
        )
        warden_group = Group.objects.create(name="Warden")
        GroupMetadata.objects.create(group=warden_group, priority=9000, is_special=True)
        self.reviewer.groups.add(warden_group)

        self.candidate = User.objects.create_user(
            username="candidate",
            password="test-pass-123",
            email="candidate@example.com",
        )

    def make_essay(self, username="Candidate", status=Essay.Status.CREATED):
        return Essay.objects.create(
            user=self.candidate,
            minecraft_username=username,
            text=WORTHY_ESSAY,
            status=status,
        )

    def test_review_requires_login(self):
        response = self.client.get(reverse("community:server_review"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('community:server_review')}",
        )

    def test_user_without_priority_gets_403(self):
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("community:server_review"))
        self.assertEqual(response.status_code, 403)

    def test_reviewer_sees_pending_in_queue_and_judged_in_archive(self):
        self.make_essay(username="PendingGuy")
        self.make_essay(username="ApprovedGuy", status=Essay.Status.APPROVED)
        self.make_essay(username="RejectedGuy", status=Essay.Status.REJECTED)
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server_review"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PendingGuy")
        self.assertContains(response, "ApprovedGuy")
        self.assertContains(response, "RejectedGuy")
        self.assertEqual(len(response.context["essays"]), 1)
        self.assertEqual(len(response.context["reviewed_essays"]), 2)

    def test_empty_queue(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server_review"))
        self.assertContains(response, "NO PENDING ESSAYS")

    def test_review_archive_shows_judged_essays_newest_first(self):
        old_essay = self.make_essay(username="OldGuy")
        old_essay.status = Essay.Status.REJECTED
        old_essay.save()
        new_essay = self.make_essay(username="NewGuy")
        new_essay.status = Essay.Status.APPROVED
        new_essay.save()

        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server_review"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "REVIEW ARCHIVE")
        self.assertContains(response, "OldGuy")
        self.assertContains(response, "NewGuy")
        self.assertEqual(len(response.context["essays"]), 0)
        self.assertEqual(len(response.context["reviewed_essays"]), 2)
        content = response.content.decode()
        self.assertLess(content.index("NewGuy"), content.index("OldGuy"))
        self.assertContains(response, "review-entry--rejected")
        self.assertContains(response, "review-entry--approved")

    def test_accept_approves_essay_and_grants_role(self):
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review"),
            {"essay_id": essay.pk, "action": "accept"},
        )
        self.assertRedirects(response, reverse("community:server_review"))
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.APPROVED)
        self.assertTrue(self.candidate.groups.filter(name=SERVER_PLAYER_GROUP).exists())

    def test_reject_marks_rejected_without_granting_role(self):
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review"),
            {"essay_id": essay.pk, "action": "reject"},
        )
        self.assertRedirects(response, reverse("community:server_review"))
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.REJECTED)
        self.assertFalse(
            self.candidate.groups.filter(name=SERVER_PLAYER_GROUP).exists()
        )

    def test_already_reviewed_essay_cannot_be_reviewed_again(self):
        essay = self.make_essay(status=Essay.Status.REJECTED)
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review"),
            {"essay_id": essay.pk, "action": "accept"},
        )
        self.assertRedirects(response, reverse("community:server_review"))
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.REJECTED)

    def test_menu_link_visible_only_for_reviewers(self):
        review_url = reverse("community:server_review")
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("community:server"))
        self.assertNotContains(response, review_url)

        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server"))
        self.assertContains(response, review_url)


class PendingEssayNotificationTests(TestCase):
    """The site-wide alert that keeps reviewers from missing pending
    essays: banner on every page plus the count pill on the menu link."""

    def setUp(self):
        self.reviewer = User.objects.create_user(
            username="warden", password="test-pass-123", email="warden@example.com"
        )
        warden_group = Group.objects.create(name="Warden")
        GroupMetadata.objects.create(group=warden_group, priority=9000, is_special=True)
        self.reviewer.groups.add(warden_group)

        self.candidate = User.objects.create_user(
            username="candidate",
            password="test-pass-123",
            email="candidate@example.com",
        )

    def make_essay(self, username="Candidate", status=Essay.Status.CREATED):
        return Essay.objects.create(
            user=self.candidate,
            minecraft_username=username,
            text=WORTHY_ESSAY,
            status=status,
        )

    def test_reviewer_sees_alert_with_count(self):
        self.make_essay(username="First")
        self.make_essay(username="Second")
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 2)
        self.assertContains(response, 'class="review-alert"')

    def test_alert_absent_when_queue_empty(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 0)
        self.assertNotContains(response, 'class="review-alert"')

    def test_alert_hidden_from_non_reviewers(self):
        self.make_essay()
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 0)
        self.assertNotContains(response, 'class="review-alert"')

    def test_alert_hidden_for_anonymous(self):
        self.make_essay()
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 0)
        self.assertNotContains(response, 'class="review-alert"')

    def test_alert_hidden_on_the_review_page_itself(self):
        self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server_review"))
        self.assertEqual(response.context["pending_essays_count"], 1)
        self.assertNotContains(response, 'class="review-alert"')

    def test_menu_badge_shows_pending_count(self):
        self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:index"))
        self.assertContains(response, '<span class="menu-badge">1</span>')

    def test_alert_disappears_after_last_essay_reviewed(self):
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        self.client.post(
            reverse("community:server_review"),
            {"essay_id": essay.pk, "action": "reject"},
        )
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 0)
        self.assertNotContains(response, 'class="review-alert"')
        self.assertNotContains(response, 'class="menu-badge"')


class ProjectPagesTests(TestCase):
    """The projects system: the about page lists the database entries
    with their short summaries, and each detail page renders the
    template referenced by its own record."""

    def test_about_page_lists_every_project(self):
        response = self.client.get(reverse("community:about_projects"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hangar-13")
        self.assertContains(response, "Pessimistic Things")
        self.assertContains(response, "ImEx")

    def test_detail_page_renders(self):
        response = self.client.get(
            reverse("community:project_detail", kwargs={"project_code": "hangar13"})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hangar-13")

    def test_unknown_project_code_is_404(self):
        response = self.client.get(
            reverse("community:project_detail", kwargs={"project_code": "nope"})
        )
        self.assertEqual(response.status_code, 404)

    def test_detail_template_is_chosen_from_the_database(self):
        Project.objects.create(
            code="test-project",
            title="Test Project",
            summary="A test entry.",
            template="community/projects/imex.html",
        )
        response = self.client.get(
            reverse("community:project_detail", kwargs={"project_code": "test-project"})
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/projects/imex.html")
