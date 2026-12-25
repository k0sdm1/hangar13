# Unit tests for the apps.community app. They cover the GTNH whitelist
# flow (rules gate, essay application, warden review, the reviewer
# notification), the community pages (about/projects), the trading bay
# (pricelist API, admin console, public browse page), the radio API
# behind the header player and its per-account favorites, and the
# music proposal form (login gate, ProposedTrack creation, url
# validation) with the still-unused ProposedTrackRate model.
#
# Run this suite per app: `manage.py test apps.community`. Both apps
# ship a top-level tests.py and the project inserts apps/ into sys.path,
# so one combined run trips a tests-module import collision — that
# error is a layout quirk, not a failing test.

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import GroupMetadata
from apps.community.models import (
    SERVER_PLAYER_GROUP,
    Essay,
    EssayReview,
    FavoritedTrack,
    Project,
    ProposedTrack,
    ProposedTrackRate,
    ProposedTradingBayItem,
    ProposedTradingBayItemRate,
    RadioPlaylist,
    RadioTrack,
    TradingBayFluidItem,
    TradingBaySolidItem,
)
from apps.community.views.views import RULES_AGREEMENT_SESSION_KEY
from services.community.playlist_matching import find_matching_playlists

User = get_user_model()

# Exactly MIN_ESSAY_WORDS (300) words joined with spaces — the minimum
# the essay form accepts, reused wherever a test needs a valid essay.
WORTHY_ESSAY = " ".join(["word"] * 300)


class ServerWhitelistTests(TestCase):
    """The GTNH whitelist application: the public landing page, the
    login/rules gates in front of the essay form, one application at a
    time, and the status screens shown back to the candidate."""

    def setUp(self):
        """A plain candidate: an account ready to log in, no groups, no
        essays — a clean slate every test in these classes starts
        from."""
        self.user = User.objects.create_user(
            username="candidate", password="test-pass-123"
        )

    def agree_rules(self):
        """Pass the rules gate: set the session flag the entrance checks."""
        session = self.client.session
        session[RULES_AGREEMENT_SESSION_KEY] = True
        session.save()

    def test_server_page_is_public(self):
        """The whitelist landing page is reachable without logging in:
        a 200 (not a redirect to login) proves the view carries no
        @login_required, so anonymous visitors can read the gate
        description before registering."""
        response = self.client.get(reverse("community:server"))
        self.assertEqual(response.status_code, 200)

    def test_entrance_requires_login(self):
        """The essay form itself is protected: an anonymous visitor is
        bounced to the login page, and next= points back at the
        entrance so signing in lands them straight on the form."""
        response = self.client.get(reverse("community:server_entrance"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('community:server_entrance')}",
        )

    def test_short_essay_is_rejected(self):
        """The form enforces MIN_ESSAY_WORDS (300). A two-word text
        fails validation, so the form is re-rendered with the error
        (status 200, the message mentions the 300-word minimum) and no
        Essay row is created — the candidate simply tries again."""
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
        """clean_minecraft_username enforces the classic MC naming rule
        (^[A-Za-z0-9_]{3,16}$): "bad name!" contains a space and a
        punctuation mark, so the form fails validation and nothing is
        saved even though the essay text itself is valid."""
        self.client.force_login(self.user)
        self.agree_rules()
        response = self.client.post(
            reverse("community:server_entrance"),
            {"minecraft_username": "bad name!", "text": WORTHY_ESSAY},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Essay.objects.count(), 0)

    def test_valid_application_creates_essay_and_redirects(self):
        """The happy path: a valid username plus a 300-word essay saves
        an Essay owned by the candidate in CREATED status, then the
        view redirects to the landing page where the "under review"
        state now shows up."""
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
        """One application at a time: the entrance view finds a CREATED
        essay already on file and redirects instead of showing the
        form, so the second POST creates nothing — the count stays 1
        and the candidate is told to wait for the verdict."""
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
        """The verdict is delivered by the post_save signal on Essay:
        saving an instance whose status is APPROVED grants the
        candidate the special "Server Player" group. The test flips
        the status directly on the model because the signal — not the
        review view — owns the role grant."""
        self.client.force_login(self.user)
        self.agree_rules()
        url = reverse("community:server_entrance")
        self.client.post(url, {"minecraft_username": "Candidate", "text": WORTHY_ESSAY})
        essay = Essay.objects.get()
        essay.status = Essay.Status.APPROVED
        essay.save()
        self.assertTrue(self.user.groups.filter(name=SERVER_PLAYER_GROUP).exists())

    def test_member_cannot_apply_again(self):
        """An already-approved member is stopped at the entrance: the
        view detects the Server Player group and redirects to the
        landing page, so membership blocks any further application."""
        group, _ = Group.objects.get_or_create(name=SERVER_PLAYER_GROUP)
        self.user.groups.add(group)
        self.client.force_login(self.user)
        response = self.client.get(reverse("community:server_entrance"))
        self.assertRedirects(response, reverse("community:server"))

    def test_server_page_renders_in_every_state(self):
        """The landing page reflects the application state step by
        step, so the test walks one essay through every status and
        checks the matching screen: none -> "NO APPLICATION YET",
        CREATED -> "UNDER REVIEW", REJECTED -> "DENIED", APPROVED ->
        "ACCEPTED"."""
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
        """The archive lists every essay of the candidate, newest
        first. "Newest first" is verified with string indexes —
        "NewName" must occur before "OldName" in the HTML — and both
        status classes (essay-entry--rejected / --created) must be
        rendered. The second application needs a fresh rules
        agreement because submitting one consumes it."""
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

    def test_archive_shows_the_stored_review_beside_the_essay(self):
        """Once a verdict carries feedback, the candidate's archive
        shows it next to the essay: the review comment, the static
        star row (mark 2 -> two filled, three empty stars) and the
        review date. An essay without a stored review — pending or
        judged without one — must render no review box at all, so
        the box appears exactly once for the two-essay setup here."""
        self.client.force_login(self.user)
        essay = Essay.objects.create(
            user=self.user,
            minecraft_username="Reviewed",
            text=WORTHY_ESSAY,
            status=Essay.Status.REJECTED,
        )
        EssayReview.objects.create(essay=essay, text="Weak argument.", mark=2)
        Essay.objects.create(
            user=self.user,
            minecraft_username="Silent",
            text=WORTHY_ESSAY,
            status=Essay.Status.CREATED,
        )
        response = self.client.get(reverse("community:server"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "WARDEN'S REVIEW")
        self.assertContains(response, "Weak argument.")
        self.assertContains(response, "★★☆☆☆")
        self.assertContains(response, "Reviewed")
        self.assertEqual(response.content.decode().count("WARDEN'S REVIEW"), 1)

    def test_rejected_candidate_can_submit_again(self):
        """A denied candidate is not locked out forever: once the essay
        is REJECTED the entrance opens again, and — after agreeing to
        the rules afresh, the first submission having consumed the
        agreement — a second essay is saved (count becomes 2)."""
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
        """A plain candidate: an account ready to log in, no groups, no
        essays — a clean slate every test in these classes starts
        from."""
        self.user = User.objects.create_user(
            username="candidate", password="test-pass-123"
        )

    def test_rules_page_renders_for_anonymous(self):
        """The rules page is public, but an anonymous visitor cannot
        accept: the accept button is not rendered and a login link is
        shown instead, because an agreement only makes sense from a
        logged-in candidate."""
        response = self.client.get(reverse("community:rules"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "COMMUNITY RULES")
        # Anonymous visitors cannot agree; they get a login prompt instead.
        self.assertNotContains(response, "I ACCEPT THE RULES")
        self.assertContains(response, reverse("login"))

    def test_entrance_redirects_to_rules_without_agreement(self):
        """The gate in action: a logged-in candidate without the
        session agreement flag is redirected from the essay form to
        the rules page — no essay can be written before the rules are
        accepted."""
        self.client.force_login(self.user)
        response = self.client.get(reverse("community:server_entrance"))
        self.assertRedirects(response, reverse("community:rules"))

    def test_accept_rules_opens_the_essay_form(self):
        """POSTing action=accept stores the agreement flag and
        redirects to the entrance; the follow-up GET now renders the
        essay form ("PROVE YOUR WORTH") instead of bouncing back to
        the rules."""
        self.client.force_login(self.user)
        response = self.client.post(reverse("community:rules"), {"action": "accept"})
        self.assertRedirects(response, reverse("community:server_entrance"))
        response = self.client.get(reverse("community:server_entrance"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PROVE YOUR WORTH")

    def test_refuse_rules_returns_to_the_community_page(self):
        """Any action other than accept (here action=deny) counts as a
        refusal: the candidate goes back to the community page with
        rules=denied, and that page answers with its "not worthy"
        notice."""
        self.client.force_login(self.user)
        response = self.client.post(reverse("community:rules"), {"action": "deny"})
        self.assertRedirects(response, f"{reverse('community:index')}?rules=denied")
        response = self.client.get(response.url)
        self.assertContains(response, "not worthy")

    def test_accepted_rules_page_offers_the_essay_form(self):
        """With the agreement already in the session the rules page
        stops being a gate: it links straight to the essay form, so an
        accepted candidate can jump there without the redirect
        dance."""
        self.client.force_login(self.user)
        session = self.client.session
        session[RULES_AGREEMENT_SESSION_KEY] = True
        session.save()
        response = self.client.get(reverse("community:rules"))
        self.assertContains(response, reverse("community:server_entrance"))

    def test_agreement_is_consumed_by_the_application(self):
        """The agreement is scoped to a single application: after the
        essay is submitted the view pops the session key, so the flag
        is gone and the next application has to agree again."""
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
        """The full loop for a rejected candidate: with the agreement
        consumed, the entrance redirects back to the rules; a fresh
        accept reopens the form and the second essay is saved — count
        becomes 2."""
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
        """Two sides of the console: a warden (a group carrying
        GroupMetadata priority 9000, the SERVER_REVIEW_PRIORITY tier)
        and an ordinary candidate with no decorated groups."""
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
        """Create an essay for the candidate with the given Minecraft
        name and status; the text is always the valid 300-word essay,
        so tests vary only the fields they care about."""
        return Essay.objects.create(
            user=self.candidate,
            minecraft_username=username,
            text=WORTHY_ESSAY,
            status=status,
        )

    def test_review_requires_login(self):
        """The warden console is behind @login_required: anonymous
        visitors are redirected to the login page with next= pointing
        back at the review URL."""
        response = self.client.get(reverse("community:server_review"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('community:server_review')}",
        )

    def test_user_without_priority_gets_403(self):
        """The console is gated on the GroupMetadata.priority threshold
        (>= SERVER_REVIEW_PRIORITY, 9000): a candidate without any
        decorated group gets PermissionDenied -> 403 instead of the
        review screen."""
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("community:server_review"))
        self.assertEqual(response.status_code, 403)

    def test_reviewer_sees_pending_in_queue_and_judged_in_archive(self):
        """The console splits essays in two: CREATED ones form the
        pending queue (context "essays"), everything judged goes to
        the archive ("reviewed_essays"). All three names are rendered
        somewhere on the page, but only PendingGuy may appear in the
        queue itself."""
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
        """With nothing pending the console still renders (200) and
        shows its empty-state message instead of an empty table."""
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server_review"))
        self.assertContains(response, "NO PENDING ESSAYS")

    def test_review_archive_shows_judged_essays_newest_first(self):
        """The archive lists judged essays newest first — checked via
        string indexes ("NewGuy" before "OldGuy") — and every row
        carries its verdict class (review-entry--rejected /
        --approved) so the outcome is visible at a glance. Nothing is
        left in the pending queue."""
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

    def test_review_archive_shows_the_stored_review(self):
        """The console archive carries the warden's feedback too —
        the same review box the candidate sees on their own page:
        comment, star row and date. A judged essay without a stored
        review renders no box, so the review markup appears exactly
        once for the two-essay setup here."""
        essay = self.make_essay(username="JudgedGuy", status=Essay.Status.REJECTED)
        EssayReview.objects.create(essay=essay, text="Weak argument.", mark=2)
        self.make_essay(username="SilentGuy", status=Essay.Status.APPROVED)
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server_review"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "WARDEN'S REVIEW")
        self.assertContains(response, "Weak argument.")
        self.assertContains(response, "★★☆☆☆")
        self.assertContains(response, "JudgedGuy")
        self.assertEqual(response.content.decode().count("WARDEN'S REVIEW"), 1)

    def test_accept_approves_essay_and_grants_role(self):
        """POSTing action=accept flips the essay to APPROVED and
        redirects back to the console; the post_save signal reacts to
        that save and grants the Server Player group. Both halves are
        checked: the stored status and the role on the candidate."""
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
        """The negative verdict: the essay becomes REJECTED and the
        candidate gets no group at all — only APPROVED triggers the
        role grant in the signal."""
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
        """Idempotence guard: the view only picks essays with status
        CREATED, so an action posted for an already-rejected essay
        finds nothing to review — the essay stays REJECTED and the
        console just reports the stale action."""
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
        """The menu link to the console is role-aware: a plain
        candidate never sees the review URL on the page, a warden
        does — the entry point matches who may actually open it."""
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
        """Two sides of the console: a warden (a group carrying
        GroupMetadata priority 9000, the SERVER_REVIEW_PRIORITY tier)
        and an ordinary candidate with no decorated groups."""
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
        """Create an essay for the candidate with the given Minecraft
        name and status; the text is always the valid 300-word essay,
        so tests vary only the fields they care about."""
        return Essay.objects.create(
            user=self.candidate,
            minecraft_username=username,
            text=WORTHY_ESSAY,
            status=status,
        )

    def test_reviewer_sees_alert_with_count(self):
        """PendingEssaysMiddleware counts CREATED essays once per
        request for reviewers and exposes the result as
        request.pending_essays_count, which the header template turns
        into the review-alert banner. The test asserts both the
        context value (2) and the rendered banner class."""
        self.make_essay(username="First")
        self.make_essay(username="Second")
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 2)
        self.assertContains(response, 'class="review-alert"')

    def test_alert_absent_when_queue_empty(self):
        """No pending essays -> the count is 0 and the banner is not
        rendered at all: reviewers are not nagged about an empty
        queue."""
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 0)
        self.assertNotContains(response, 'class="review-alert"')

    def test_alert_hidden_from_non_reviewers(self):
        """The middleware only runs the count query for users whose
        group priority reaches SERVER_REVIEW_PRIORITY; a plain
        candidate gets 0 even with essays waiting, so no banner can
        leak to non-reviewers."""
        self.make_essay()
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 0)
        self.assertNotContains(response, 'class="review-alert"')

    def test_alert_hidden_for_anonymous(self):
        """Anonymous visitors are never reviewers: the middleware
        short-circuits on !is_authenticated and the count stays 0, so
        the banner cannot appear on logged-out pages either."""
        self.make_essay()
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_essays_count"], 0)
        self.assertNotContains(response, 'class="review-alert"')

    def test_alert_hidden_on_the_review_page_itself(self):
        """On the console the banner would repeat what the page itself
        shows. The count is still computed (1) for the badge, but the
        template suppresses the alert on that very page."""
        self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:server_review"))
        self.assertEqual(response.context["pending_essays_count"], 1)
        self.assertNotContains(response, 'class="review-alert"')

    def test_menu_badge_shows_pending_count(self):
        """The menu link to the console carries a count pill
        (menu-badge) so reviewers see at a glance how many essays
        await a verdict — here exactly 1."""
        self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:index"))
        self.assertContains(response, '<span class="menu-badge">1</span>')

    def test_alert_disappears_after_last_essay_reviewed(self):
        """The notification is live, not a one-off: after the warden
        rejects the only pending essay, the next page load recomputes
        the count to 0 and both the banner and the menu badge are
        gone."""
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

    def test_alert_lives_inside_the_htmx_swap_region(self):
        """The banner is rendered inside #content-area — the region
        hx-boost swaps on internal navigation — so navigating without a
        full reload still brings a freshly rendered alert (or its
        absence): the review page copy disappears dynamically and a
        newly appeared essay shows up without a hard reload."""
        self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:index"))
        content = response.content.decode()
        # Match the opening tag without the closing bracket: the div now
        # also carries hx-history-elt="true" (it scopes htmx's back/forward
        # history cache to the swap region), so the old exact string with
        # the trailing ">" no longer appears. The assertion still checks
        # that the alert comes after the content-area tag — i.e. lives
        # inside the swap region.
        self.assertLess(
            content.index('<div id="content-area"'),
            content.index('class="review-alert"'),
        )

    def test_review_badge_endpoint_returns_the_count_pill(self):
        """The fragment endpoint feeds the persistent header badge:
        for a reviewer it returns exactly the count pill markup the
        menu renders inline."""
        self.make_essay()
        self.make_essay(username="Second")
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:review_badge"))
        self.assertContains(response, '<span class="menu-badge">2</span>')

    def test_review_badge_endpoint_empty_when_queue_empty(self):
        """No pending essays: the fragment is empty, so a refresh on
        navigation clears a stale pill from the header menu."""
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("community:review_badge"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "menu-badge")

    def test_review_badge_endpoint_hidden_from_non_reviewers(self):
        """The middleware only counts for reviewers, so a candidate
        refreshing the badge gets nothing back."""
        self.make_essay()
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("community:review_badge"))
        self.assertNotContains(response, "menu-badge")


class PendingVotesBadgeTests(TestCase):
    """The header vote badges: a count pill next to each category link
    in the vote dropdown (open proposals the visitor has not rated
    yet), plus the fragment endpoint that keeps the persistent shell
    current under hx-boost navigation — the same mechanics as the
    review badge, since the header is never re-rendered by a swap."""

    def setUp(self):
        """A proposer with one open track and one open item on the two
        boards, and a voter whose badges are under test."""
        self.proposer = User.objects.create_user(
            username="proposer", password="test-pass-123", email="proposer@example.com"
        )
        self.voter = User.objects.create_user(
            username="voter", password="test-pass-123", email="voter@example.com"
        )
        self.track = ProposedTrack.objects.create(
            user=self.proposer, name="Starship", url="dQw4w9WgXcQ", playlist="chill"
        )
        self.item = ProposedTradingBayItem.objects.create(
            user=self.proposer, name="Iron Ingot", buy_price=10.0, sell_price=25.0
        )

    def fetch_badge(self, user=None):
        """GET the badge fragment as the given user (the voter by
        default) and return the response body as text."""
        self.client.force_login(user or self.voter)
        response = self.client.get(reverse("community:pending_votes_badge"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_badge_counts_every_unvoted_proposal_per_category(self):
        """Neither board has been rated by the voter, so the fragment
        carries one pill per category — the same slot markup the
        dropdown renders inline on a full page load."""
        body = self.fetch_badge()
        self.assertIn(
            '<span data-vote-slot="tracks"><span class="menu-badge">1</span></span>',
            body,
        )
        self.assertIn(
            '<span data-vote-slot="tradable"><span class="menu-badge">1</span></span>',
            body,
        )

    def test_badge_drops_categories_the_voter_has_rated(self):
        """Once the voter rates a proposal, its category slot comes
        back empty — a refresh therefore clears the stale pill from
        the header without a reload."""
        ProposedTrackRate.objects.create(user=self.voter, track=self.track, rate=4)
        body = self.fetch_badge()
        self.assertIn('<span data-vote-slot="tracks"></span>', body)
        self.assertIn(
            '<span data-vote-slot="tradable"><span class="menu-badge">1</span></span>',
            body,
        )

    def test_badge_ignores_the_voters_own_proposals(self):
        """The proposer's own proposals never count toward their own
        badge — rating yourself is locked out on the board, so the
        badge must not invite it either. Here the proposer owns both
        open proposals, so the fragment is empty for them."""
        body = self.fetch_badge(user=self.proposer)
        self.assertNotIn("menu-badge", body)

    def test_badge_is_empty_for_anonymous_visitors(self):
        """A guest cannot vote, so the fragment carries no pills —
        the badge never nags a visitor with no account to vote with
        (and the resolver's null-id guard keeps the counts honest)."""
        response = self.client.get(reverse("community:pending_votes_badge"))
        self.assertNotIn("menu-badge", response.content.decode())

    def test_index_renders_the_slots_and_blink_for_a_pending_voter(self):
        """The page render seeds the same chrome the fragment refresh
        replaces: both dropdown links carry their slot anchor with
        the live count, and the vote button blinks while anything
        waits for the visitor's mark."""
        self.client.force_login(self.voter)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_votes"]["total"], 2)
        self.assertContains(
            response,
            '<span data-vote-slot="tracks"><span class="menu-badge">1</span></span>',
        )
        self.assertContains(
            response,
            '<span data-vote-slot="tradable"><span class="menu-badge">1</span></span>',
        )
        # The blink lives on the button's class attribute — the class
        # name alone also appears in the stylesheet, so assert the
        # rendered attribute, not the bare word.
        self.assertContains(response, 'class="vote-slow-blinking btn"')

    def test_index_stops_blinking_once_everything_is_rated(self):
        """After the voter rates both open proposals, the next page
        load drops the blink and both pills — the badge state is
        recomputed per request, never sticky."""
        ProposedTrackRate.objects.create(user=self.voter, track=self.track, rate=3)
        ProposedTradingBayItemRate.objects.create(
            user=self.voter, item=self.item, rate=5
        )
        self.client.force_login(self.voter)
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["pending_votes"]["total"], 0)
        self.assertNotContains(response, 'class="vote-slow-blinking btn"')


class ProjectPagesTests(TestCase):
    """The projects system: the about page lists the database entries
    with their short summaries, and each detail page renders the
    template referenced by its own record."""

    def test_about_page_lists_every_project(self):
        """The about page renders one entry per Project row in the
        database: the three seeded projects (Hangar-13, Pessimistic
        Things, ImEx) must all appear with their short summaries."""
        response = self.client.get(reverse("community:about_projects"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hangar-13")
        self.assertContains(response, "Pessimistic Things")
        self.assertContains(response, "ImEx")

    def test_detail_page_renders(self):
        """A known project code resolves through get_object_or_404 and
        renders that project's detail page — 200 with the project's
        title in the output."""
        response = self.client.get(
            reverse("community:project_detail", kwargs={"project_code": "hangar13"})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hangar-13")

    def test_unknown_project_code_is_404(self):
        """An unknown code hits get_object_or_404's miss path: a clean
        404 instead of a crash or a half-empty page."""
        response = self.client.get(
            reverse("community:project_detail", kwargs={"project_code": "nope"})
        )
        self.assertEqual(response.status_code, 404)

    def test_detail_template_is_chosen_from_the_database(self):
        """The DB-driven heart of the detail page: the view renders
        whichever template the Project record names in its template
        field. The test plants a row pointing at imex.html and
        asserts that exact template was used."""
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


class TradingBayPricelistTests(TestCase):
    """The trading bay API is populated from the database: every solid
    item and fluid the admins stored shows up in the pricelist payload."""

    def setUp(self):
        """One enabled solid item and one enabled fluid — exactly the
        stock the pricelist tests expect the API to serve."""
        self.solid = TradingBaySolidItem.objects.create(
            name="Iron Ingot",
            buy_price=1.0,
            sell_price=2.5,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=2,
        )
        self.fluid = TradingBayFluidItem.objects.create(
            name="Molten Epoxy",
            buy_price=0.5,
            sell_price=1.25,
            fluid_name="molten.epoxid",
        )

    def test_pricelist_serves_items_from_the_database(self):
        """The endpoint serialises the database straight into the API
        payload: the setUp solid and fluid come back as their
        to_dict() representations under data.goods.items /
        data.goods.fluids, with errors=False signalling success."""
        response = self.client.get(reverse("api-community-get-pricelist"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["errors"])
        goods = data["data"]["goods"]
        self.assertEqual(len(goods["items"]), 1)
        self.assertEqual(goods["items"][0], self.solid.to_dict())
        self.assertEqual(len(goods["fluids"]), 1)
        self.assertEqual(goods["fluids"][0], self.fluid.to_dict())

    def test_pricelist_is_empty_without_items(self):
        """An empty database yields empty lists rather than an error —
        the payload shape stays constant so the client never has to
        special-case "nothing stocked yet"."""
        TradingBaySolidItem.objects.all().delete()
        TradingBayFluidItem.objects.all().delete()
        response = self.client.get(reverse("api-community-get-pricelist"))
        goods = response.json()["data"]["goods"]
        self.assertEqual(goods["items"], [])
        self.assertEqual(goods["fluids"], [])

    def test_new_items_are_enabled_by_default(self):
        """is_enabled defaults to True on the abstract TradingBayItem:
        anything an admin adds is live in the pricelist immediately,
        and taking an item offline is a deliberate action."""
        self.assertTrue(self.solid.is_enabled)
        self.assertTrue(self.fluid.is_enabled)

    def test_disabled_items_are_not_served_by_the_api(self):
        """The API reads through the default manager, which filters
        out is_enabled=False rows: the two disabled items created here
        must not appear, only the enabled setUp stock."""
        TradingBaySolidItem.objects.create(
            name="Disabled Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=0,
            is_enabled=False,
        )
        TradingBayFluidItem.objects.create(
            name="Disabled Fluid",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="disabled.fluid",
            is_enabled=False,
        )
        response = self.client.get(reverse("api-community-get-pricelist"))
        goods = response.json()["data"]["goods"]
        self.assertEqual(len(goods["items"]), 1)
        self.assertEqual(goods["items"][0], self.solid.to_dict())
        self.assertEqual(len(goods["fluids"]), 1)
        self.assertEqual(goods["fluids"][0], self.fluid.to_dict())


class TradingBayAdminTests(TestCase):
    """The trading bay manager: priority-gated view of everything in the
    database plus forms to add new solid items and fluids."""

    def setUp(self):
        """Two roles the trading bay screens branch on: a hangar admin
        (group with GroupMetadata priority 9000) and a plain commoner
        without any decorated group."""
        self.admin = User.objects.create_user(
            username="admin", password="test-pass-123", email="admin@example.com"
        )
        admin_group = Group.objects.create(name="Hangar Admin")
        GroupMetadata.objects.create(group=admin_group, priority=9000, is_special=True)
        self.admin.groups.add(admin_group)

        self.commoner = User.objects.create_user(
            username="commoner",
            password="test-pass-123",
            email="commoner@example.com",
        )

    def test_requires_login(self):
        """The console is behind @login_required: anonymous visitors
        are redirected to the login page with next= pointing back at
        the console."""
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('community:trading_bay_admin')}",
        )

    def test_user_without_priority_gets_403(self):
        """The same priority gate as the review console: a user
        without a group at/above SERVER_REVIEW_PRIORITY gets
        PermissionDenied -> 403, never the manager screen."""
        self.client.force_login(self.commoner)
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertEqual(response.status_code, 403)

    def test_admin_sees_everything_in_the_database(self):
        """The console lists rows from the database — including the
        fluid's technical name, not just its display name: Tin Ingot,
        Molten Tin and molten.tin all appear in the rendered page."""
        TradingBaySolidItem.objects.create(
            name="Tin Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=3,
        )
        TradingBayFluidItem.objects.create(
            name="Molten Tin",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="molten.tin",
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tin Ingot")
        self.assertContains(response, "Molten Tin")
        self.assertContains(response, "molten.tin")

    def test_disabled_items_are_listed_in_the_console_with_their_status(self):
        """The console is the only surface that shows disabled entries
        (it reads through all_objects), each marked with its status
        class — tb-status--off offline, tb-status--on live — so an
        admin can see what is hidden from the public and act on it."""
        # The console is the only place a disabled entry can be seen and
        # brought back online, so it must list them too, marked OFFLINE.
        TradingBaySolidItem.objects.create(
            name="Disabled Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=0,
            is_enabled=False,
        )
        TradingBayFluidItem.objects.create(
            name="Disabled Fluid",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="disabled.fluid",
            is_enabled=False,
        )
        TradingBaySolidItem.objects.create(
            name="Live Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=0,
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertContains(response, "Disabled Ingot")
        self.assertContains(response, "disabled.fluid")
        self.assertContains(response, "Live Ingot")
        self.assertContains(response, "tb-status--off")
        self.assertContains(response, "tb-status--on")

    def test_disabled_items_remain_visible_in_the_django_admin(self):
        """Belt and braces: the custom manager hides disabled items
        from ordinary querysets, but the Django admin changelist must
        still list them — it is where entries get toggled back on."""
        # The default manager hides disabled items; the Django admin is
        # where they get toggled back on, so it must still list them.
        TradingBaySolidItem.objects.create(
            name="Disabled Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=0,
            is_enabled=False,
        )
        root = User.objects.create_superuser(
            username="root", password="test-pass-123", email="root@example.com"
        )
        self.client.force_login(root)
        response = self.client.get(
            reverse("admin:community_tradingbaysoliditem_changelist")
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Disabled Ingot")

    def test_admin_can_add_a_solid_item(self):
        """The add form is discriminated by the add_type POST field:
        "solid" routes the prefixed solid-* fields into
        TradingBaySolidItemForm, which saves a new row and redirects
        back to the console. metadata arrives as a string and the
        form converts it to an integer."""
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("community:trading_bay_admin"),
            {
                "add_type": "solid",
                "solid-name": "Copper Ingot",
                "solid-mod_id": "gregtech",
                "solid-item_name": "gt.metaitem.01",
                "solid-metadata": "6",
                "solid-buy_price": "1.5",
                "solid-sell_price": "3.0",
                "solid-is_enabled": "on",
            },
        )
        self.assertRedirects(response, reverse("community:trading_bay_admin"))
        item = TradingBaySolidItem.objects.get()
        self.assertEqual(item.name, "Copper Ingot")
        self.assertEqual(item.metadata, 6)

    def test_admin_can_add_a_fluid(self):
        """add_type=fluid routes the prefixed fluid-* fields into
        TradingBayFluidItemForm; the new fluid is saved — enabled,
        since the checkbox was posted — and the console redirects."""
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("community:trading_bay_admin"),
            {
                "add_type": "fluid",
                "fluid-name": "Molten Redstone",
                "fluid-fluid_name": "molten.redstone",
                "fluid-buy_price": "0.25",
                "fluid-sell_price": "0.75",
                "fluid-is_enabled": "on",
            },
        )
        self.assertRedirects(response, reverse("community:trading_bay_admin"))
        item = TradingBayFluidItem.objects.get()
        self.assertEqual(item.fluid_name, "molten.redstone")
        self.assertTrue(item.is_enabled)

    def test_invalid_solid_item_is_not_saved(self):
        """The validation-failure path: an empty name, a non-numeric
        metadata and a negative buy price all fail the form, so the
        console re-renders (200) with errors and the database stays
        empty — no garbage row is ever persisted."""
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("community:trading_bay_admin"),
            {
                "add_type": "solid",
                "solid-name": "",
                "solid-mod_id": "gregtech",
                "solid-item_name": "gt.metaitem.01",
                "solid-metadata": "not-a-number",
                "solid-buy_price": "-1",
                "solid-sell_price": "3.0",
            },
        )
        # Form re-rendered with validation errors, nothing persisted.
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TradingBaySolidItem.objects.count(), 0)

    def test_item_added_via_the_console_shows_up_in_the_api(self):
        """End-to-end check of the admin loop: a fluid added through
        the console POST is served by the pricelist API right away —
        both screens read the same database and the new row is enabled
        by default."""
        self.client.force_login(self.admin)
        self.client.post(
            reverse("community:trading_bay_admin"),
            {
                "add_type": "fluid",
                "fluid-name": "Molten Iron",
                "fluid-fluid_name": "molten.iron",
                "fluid-buy_price": "1.0",
                "fluid-sell_price": "2.0",
                "fluid-is_enabled": "on",
            },
        )
        data = self.client.get(reverse("api-community-get-pricelist")).json()
        self.assertEqual(data["data"]["goods"]["fluids"][0]["fluidName"], "molten.iron")

    def test_menu_link_visible_to_everyone(self):
        """The trading bay has a single menu entry point shown to
        everyone — anonymous, commoner and admin alike; which screen
        it leads to is decided by the view, not by hiding the link."""
        # The single trading bay entry point sits in the menu for every
        # visitor; who gets which screen is decided by the view.
        trading_bay_url = reverse("community:trading_bay")

        response = self.client.get(reverse("community:index"))
        self.assertContains(response, trading_bay_url)

        self.client.force_login(self.commoner)
        response = self.client.get(reverse("community:index"))
        self.assertContains(response, trading_bay_url)

        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:index"))
        self.assertContains(response, trading_bay_url)

    def _solid_names(self, **params):
        """GET the console with the given query params and return the
        solid item names in the order the view rendered them — that
        order is exactly what the sorting tests assert."""
        response = self.client.get(reverse("community:trading_bay_admin"), params)
        self.assertEqual(response.status_code, 200)
        return [item.name for item in response.context["solid_items"]]

    def test_solid_search_matches_each_column_separately(self):
        """Per-column search: solid_mod and solid_item match on
        icontains (so "gregtech"/"metaitem" hit both rows) while
        solid_name narrows to one. Empty parameters are ignored and
        leave the listing unchanged."""
        TradingBaySolidItem.objects.create(
            name="Tin Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=3,
        )
        TradingBaySolidItem.objects.create(
            name="Copper Ingot",
            buy_price=1.5,
            sell_price=3.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=6,
        )
        self.client.force_login(self.admin)
        # Match by mod id covers both items, by item name as well.
        self.assertEqual(len(self._solid_names(solid_mod="gregtech")), 2)
        self.assertEqual(len(self._solid_names(solid_item="metaitem")), 2)
        # Match by name covers only one of them.
        self.assertEqual(self._solid_names(solid_name="copper"), ["Copper Ingot"])
        # Empty filters are ignored.
        self.assertEqual(
            self._solid_names(solid_name="", solid_mod="", solid_item=""),
            self._solid_names(),
        )

    def test_solid_search_combines_filled_filters(self):
        """Filled filters are ANDed — an item must satisfy every filled
        column at once: "copper" + gregtech keeps only Copper Ingot,
        and a filled filter that matches nothing empties the whole
        list."""
        TradingBaySolidItem.objects.create(
            name="Copper Ingot",
            buy_price=1.5,
            sell_price=3.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=6,
        )
        TradingBaySolidItem.objects.create(
            name="Copper Plate",
            buy_price=1.5,
            sell_price=3.0,
            mod_id="ic2",
            item_name="gt.metaitem.02",
            metadata=7,
        )
        self.client.force_login(self.admin)
        # Both filters filled: an item must match every one of them.
        self.assertEqual(
            self._solid_names(solid_name="copper", solid_mod="gregtech"),
            ["Copper Ingot"],
        )
        # One filled filter alone still matches on its own.
        self.assertEqual(len(self._solid_names(solid_mod="gregtech")), 1)
        # A filled filter that matches nothing collapses the whole list.
        self.assertEqual(
            self._solid_names(solid_name="copper", solid_mod="nonexistent"),
            [],
        )

    def test_fluid_search_matches_name_and_fluid_name(self):
        """Fluid search has its own parameter pair: fluid_name
        (display name) and fluid_fluid (technical name). Each matches
        on icontains independently; filled ones combine, so
        molten+honey matches nothing."""
        TradingBayFluidItem.objects.create(
            name="Molten Tin",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="molten.tin",
        )
        TradingBayFluidItem.objects.create(
            name="Honeypot",
            buy_price=2.0,
            sell_price=4.0,
            fluid_name="honey",
        )
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("community:trading_bay_admin"), {"fluid_name": "molten"}
        )
        self.assertEqual(
            [item.name for item in response.context["fluid_items"]],
            ["Molten Tin"],
        )
        response = self.client.get(
            reverse("community:trading_bay_admin"), {"fluid_fluid": "honey"}
        )
        self.assertEqual(
            [item.name for item in response.context["fluid_items"]],
            ["Honeypot"],
        )
        # Filled filters combine: nothing matches all three at once.
        response = self.client.get(
            reverse("community:trading_bay_admin"),
            {"fluid_name": "molten", "fluid_fluid": "honey"},
        )
        self.assertEqual(list(response.context["fluid_items"]), [])

    def test_price_sorting_picks_one_direction_at_a_time(self):
        """The four sortings map to exactly one order_by each
        (TRADING_BAY_SORTS): buy_asc puts the cheapest first, buy_desc
        the dearest, likewise for sell. With three fixed prices the
        expected order is fully determined."""
        for name, buy, sell in [("A", 3.0, 10.0), ("B", 1.0, 30.0), ("C", 2.0, 20.0)]:
            TradingBaySolidItem.objects.create(
                name=name,
                buy_price=buy,
                sell_price=sell,
                mod_id="gregtech",
                item_name="gt.metaitem.01",
                metadata=0,
            )
        self.client.force_login(self.admin)
        self.assertEqual(self._solid_names(solid_sort="buy_asc"), ["B", "C", "A"])
        self.assertEqual(self._solid_names(solid_sort="buy_desc"), ["A", "C", "B"])
        self.assertEqual(self._solid_names(solid_sort="sell_asc"), ["A", "C", "B"])
        self.assertEqual(self._solid_names(solid_sort="sell_desc"), ["B", "C", "A"])

    def test_unknown_sort_value_falls_back_to_insertion_order(self):
        """TRADING_BAY_SORTS.get(key, "pk") — any unrecognised sort
        value falls back to primary-key order, which for freshly
        created rows is insertion order (A before B)."""
        TradingBaySolidItem.objects.create(
            name="A",
            buy_price=5.0,
            sell_price=1.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=0,
        )
        TradingBaySolidItem.objects.create(
            name="B",
            buy_price=1.0,
            sell_price=5.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=0,
        )
        self.client.force_login(self.admin)
        self.assertEqual(self._solid_names(solid_sort="sell_upwards"), ["A", "B"])

    def test_search_with_no_hits_keeps_table_and_shows_empty_message(self):
        """A search with no results must not lose the interface: the
        table and its per-column filter inputs stay rendered so the
        admin can correct the query, and a dedicated empty message
        appears instead of the old "NO MATCHES" banner."""
        TradingBaySolidItem.objects.create(
            name="Tin Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=3,
        )
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("community:trading_bay_admin"), {"solid_name": "zzz"}
        )
        # The table (headers and per-column filter inputs) stays rendered
        # so the admin can search again without a reload.
        self.assertContains(response, 'name="solid_name"')
        self.assertContains(response, "No solid items match the current filters.")
        self.assertNotContains(response, "NO MATCHES")

    def test_fluid_search_with_no_hits_keeps_table_and_shows_empty_message(self):
        """The same no-hits contract for the fluid table: the filter
        inputs survive and the fluid-specific empty message is shown."""
        TradingBayFluidItem.objects.create(
            name="Molten Tin",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="molten.tin",
        )
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("community:trading_bay_admin"), {"fluid_name": "zzz"}
        )
        self.assertContains(response, 'name="fluid_name"')
        self.assertContains(response, "No fluids match the current filters.")
        self.assertNotContains(response, "NO MATCHES")

    # --- editing entries ---

    def _edit_url(self, kind, item):
        """Build the edit URL for one entry of either kind, mirroring
        the console's /admin/edit/<kind>/<pk>/ links."""
        return reverse(
            "community:trading_bay_admin_edit",
            kwargs={"kind": kind, "item_pk": item.pk},
        )

    def make_solid(self, name="Tin Ingot", **kwargs):
        """Create a solid item with sensible defaults, overridable via
        kwargs — the edit tests tweak only what they exercise."""
        return TradingBaySolidItem.objects.create(
            name=name,
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=3,
            **kwargs,
        )

    def test_edit_page_requires_login(self):
        """The edit form is behind @login_required like the console:
        anonymous visitors are redirected to login with next= pointing
        at the edit URL."""
        item = self.make_solid()
        edit_url = self._edit_url("solid", item)
        response = self.client.get(edit_url)
        self.assertRedirects(response, f"{reverse('login')}?next={edit_url}")

    def test_edit_page_is_gated_on_hangar_admin_priority(self):
        """The edit page carries the same hangar-admin gate as the
        console — a commoner gets 403 even with a perfectly valid edit
        URL."""
        item = self.make_solid()
        self.client.force_login(self.commoner)
        response = self.client.get(self._edit_url("solid", item))
        self.assertEqual(response.status_code, 403)

    def test_unknown_kind_is_404(self):
        """kind must be one of TRADING_BAY_KINDS ("solid"/"fluid");
        anything else ("gas" here) raises Http404 before the model is
        even looked at."""
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse(
                "community:trading_bay_admin_edit",
                kwargs={"kind": "gas", "item_pk": 1},
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_missing_item_is_404(self):
        """A valid kind but a nonexistent pk goes through
        get_object_or_404: the edit page answers 404 instead of
        crashing on a missing row."""
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse(
                "community:trading_bay_admin_edit",
                kwargs={"kind": "solid", "item_pk": 999},
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_edit_page_prefills_the_current_values(self):
        """GETing the edit page builds the form bound to the instance,
        so the rendered fields carry the current values — checked both
        in the HTML (the name is shown) and in the form's initial
        data."""
        item = self.make_solid(name="Prefill Ingot")
        self.client.force_login(self.admin)
        response = self.client.get(self._edit_url("solid", item))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/trading_bay_admin_edit.html")
        self.assertContains(response, "Prefill Ingot")
        self.assertEqual(response.context["form"].initial["name"], "Prefill Ingot")

    def test_admin_can_edit_a_solid_item(self):
        """POSTing the prefixed solid-* fields with the instance bound
        updates the row in place. refresh_from_db re-reads every
        changed field from the database to prove the save really
        happened."""
        item = self.make_solid()
        self.client.force_login(self.admin)
        response = self.client.post(
            self._edit_url("solid", item),
            {
                "solid-name": "Renamed Ingot",
                "solid-mod_id": "ic2",
                "solid-item_name": "gt.metaitem.02",
                "solid-metadata": "7",
                "solid-buy_price": "4.0",
                "solid-sell_price": "8.0",
                "solid-is_enabled": "on",
            },
        )
        self.assertRedirects(response, reverse("community:trading_bay_admin"))
        item.refresh_from_db()
        self.assertEqual(item.name, "Renamed Ingot")
        self.assertEqual(item.mod_id, "ic2")
        self.assertEqual(item.item_name, "gt.metaitem.02")
        self.assertEqual(item.metadata, 7)
        self.assertEqual(item.buy_price, 4.0)
        self.assertEqual(item.sell_price, 8.0)

    def test_edit_form_works_for_fluids_too(self):
        """The same edit surface serves fluids: kind=fluid binds
        TradingBayFluidItemForm to the instance and the posted
        fluid-* fields update the name and the technical name."""
        fluid = TradingBayFluidItem.objects.create(
            name="Molten Tin",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="molten.tin",
        )
        self.client.force_login(self.admin)
        response = self.client.post(
            self._edit_url("fluid", fluid),
            {
                "fluid-name": "Molten Titanium",
                "fluid-fluid_name": "molten.titanium",
                "fluid-buy_price": "0.75",
                "fluid-sell_price": "1.5",
                "fluid-is_enabled": "on",
            },
        )
        self.assertRedirects(response, reverse("community:trading_bay_admin"))
        fluid.refresh_from_db()
        self.assertEqual(fluid.name, "Molten Titanium")
        self.assertEqual(fluid.fluid_name, "molten.titanium")

    def test_disabled_item_can_be_brought_back_online_through_the_edit_form(self):
        """The re-enable path: an offline row is still editable (the
        console reads through all_objects) and posting the is_enabled
        checkbox flips it back on — the pricelist API, which filters
        disabled rows, serves it again right after."""
        item = self.make_solid(name="Offline Ingot", is_enabled=False)
        self.client.force_login(self.admin)
        response = self.client.post(
            self._edit_url("solid", item),
            {
                "solid-name": "Offline Ingot",
                "solid-mod_id": "gregtech",
                "solid-item_name": "gt.metaitem.01",
                "solid-metadata": "3",
                "solid-buy_price": "1.0",
                "solid-sell_price": "2.0",
                "solid-is_enabled": "on",
            },
        )
        self.assertRedirects(response, reverse("community:trading_bay_admin"))
        item.refresh_from_db()
        self.assertTrue(item.is_enabled)
        # Back online: the pricelist API serves it again.
        data = self.client.get(reverse("api-community-get-pricelist")).json()
        self.assertEqual(len(data["data"]["goods"]["items"]), 1)

    def test_edit_form_can_take_an_item_offline(self):
        """The inverse: a ModelForm treats a missing checkbox as
        unchecked, so posting the edit form without solid-is_enabled
        saves the item with is_enabled=False and the pricelist API
        stops serving it."""
        item = self.make_solid()
        self.client.force_login(self.admin)
        response = self.client.post(
            self._edit_url("solid", item),
            {
                "solid-name": "Tin Ingot",
                "solid-mod_id": "gregtech",
                "solid-item_name": "gt.metaitem.01",
                "solid-metadata": "3",
                "solid-buy_price": "1.0",
                "solid-sell_price": "2.0",
            },
        )
        self.assertRedirects(response, reverse("community:trading_bay_admin"))
        item.refresh_from_db()
        self.assertFalse(item.is_enabled)
        # Offline: gone from the pricelist API.
        data = self.client.get(reverse("api-community-get-pricelist")).json()
        self.assertEqual(data["data"]["goods"]["items"], [])

    def test_disabled_item_is_editable_from_the_console(self):
        """Disabled entries must keep their EDIT link in the console —
        that link is the only way back online — and the edit page
        itself has to open for them (200)."""
        # The edit link must exist for disabled entries too — that is
        # how an admin gets them back online.
        item = self.make_solid(name="Offline Ingot", is_enabled=False)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertContains(response, self._edit_url("solid", item))
        edit_response = self.client.get(self._edit_url("solid", item))
        self.assertEqual(edit_response.status_code, 200)

    def test_console_offers_an_edit_link_for_every_entry(self):
        """Every inventory row — solid and fluid alike — links to its
        own edit URL, so the admin can reach the edit form for any
        entry type straight from the console."""
        solid = self.make_solid(name="Solid Link")
        fluid = TradingBayFluidItem.objects.create(
            name="Fluid Link",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="fluid.link",
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertContains(response, self._edit_url("solid", solid))
        self.assertContains(response, self._edit_url("fluid", fluid))


class TradingBayBrowseTests(TestCase):
    """The public pricelist page: the single trading bay entry point
    forwards everyone without hangar-admin priority to a browse-only
    view of the database — no add forms, no manager wording."""

    def setUp(self):
        """Two roles the trading bay screens branch on: a hangar admin
        (group with GroupMetadata priority 9000) and a plain commoner
        without any decorated group."""
        self.admin = User.objects.create_user(
            username="admin", password="test-pass-123", email="admin@example.com"
        )
        admin_group = Group.objects.create(name="Hangar Admin")
        GroupMetadata.objects.create(group=admin_group, priority=9000, is_special=True)
        self.admin.groups.add(admin_group)

        self.commoner = User.objects.create_user(
            username="commoner",
            password="test-pass-123",
            email="commoner@example.com",
        )

        TradingBaySolidItem.objects.create(
            name="Tin Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=3,
        )
        TradingBayFluidItem.objects.create(
            name="Molten Tin",
            buy_price=0.5,
            sell_price=1.0,
            fluid_name="molten.tin",
        )

    def test_anonymous_visitors_can_browse_the_pricelist(self):
        """The public pricelist page needs no login: anonymous
        visitors get the browse template with the enabled items from
        the database — names and technical names both rendered."""
        response = self.client.get(reverse("community:trading_bay"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/trading_bay.html")
        self.assertContains(response, "Tin Ingot")
        self.assertContains(response, "molten.tin")

    def test_disabled_items_are_hidden_from_the_public_page(self):
        """The browse page uses the enabled-only default manager, so
        the disabled row stays invisible while the enabled one shows —
        the public page never leaks offline stock."""
        TradingBaySolidItem.objects.create(
            name="Disabled Ingot",
            buy_price=1.0,
            sell_price=2.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=0,
            is_enabled=False,
        )
        response = self.client.get(reverse("community:trading_bay"))
        self.assertContains(response, "Tin Ingot")
        self.assertNotContains(response, "Disabled Ingot")

    def test_commoner_gets_the_browse_page_without_creation_forms(self):
        """A logged-in commoner (no priority group) lands on the same
        browse-only page: none of the manager console's furniture
        (title, add buttons, add_type field) leaks into their view."""
        self.client.force_login(self.commoner)
        response = self.client.get(reverse("community:trading_bay"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/trading_bay.html")
        self.assertContains(response, "Tin Ingot")
        # No manager console features leak to common users.
        self.assertNotContains(response, "TRADING BAY MANAGER")
        self.assertNotContains(response, "ADD SOLID ITEM")
        self.assertNotContains(response, 'name="add_type"')

    def test_admin_entry_point_forwards_to_the_manager_console(self):
        """The single menu entry point branches on role: a hangar
        admin GETting the trading bay URL is forwarded to the manager
        console, template and add forms included."""
        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:trading_bay"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/trading_bay_admin.html")
        self.assertContains(response, "TRADING BAY MANAGER")
        self.assertContains(response, 'name="add_type"')

    def test_browse_page_searches_and_sorts_like_the_console(self):
        """The browse page shares _trading_bay_inventory with the
        console, so the same GET parameters work here: solid_name
        filters to the matching row and solid_sort=buy_asc orders by
        price (Tin 1.0 before Copper 1.5)."""
        TradingBaySolidItem.objects.create(
            name="Copper Ingot",
            buy_price=1.5,
            sell_price=3.0,
            mod_id="gregtech",
            item_name="gt.metaitem.01",
            metadata=6,
        )
        self.client.force_login(self.commoner)
        response = self.client.get(
            reverse("community:trading_bay"), {"solid_name": "copper"}
        )
        self.assertEqual(
            [item.name for item in response.context["solid_items"]], ["Copper Ingot"]
        )
        response = self.client.get(
            reverse("community:trading_bay"), {"solid_sort": "buy_asc"}
        )
        self.assertEqual(
            [item.name for item in response.context["solid_items"]],
            ["Tin Ingot", "Copper Ingot"],
        )


class RadioApiTests(TestCase):
    """The radio API feeds the hangar header player: all tracks, all
    playlists and the tracks of one playlist, in deterministic or mixed
    order."""

    def setUp(self):
        """One playlist holding two enabled tracks plus a disabled one,
        and one track outside any playlist — every filtering case the
        radio API tests need."""
        self.playlist = RadioPlaylist.objects.create(name="Chillwave")
        self.first = RadioTrack.objects.create(
            playlist=self.playlist, name="Alpha", url="video-alpha"
        )
        self.second = RadioTrack.objects.create(
            playlist=self.playlist, name="Beta", url="video-beta"
        )
        self.orphan = RadioTrack.objects.create(name="Orphan", url="video-orphan")
        self.disabled = RadioTrack.objects.create(
            playlist=self.playlist, name="Zeta", url="video-zeta", is_enabled=False
        )

    def test_tracks_endpoint_serves_enabled_tracks_sorted(self):
        """The tracks endpoint serves only enabled tracks, sorted by
        name: Alpha, Beta, Orphan — the disabled Zeta is filtered out.
        Each payload carries the video id, the title and the playlist
        id; the orphan track's playlistId is null."""
        response = self.client.get(reverse("api-radio-get-tracks"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["errors"])
        tracks = data["data"]["tracks"]
        self.assertEqual(
            [track["name"] for track in tracks], ["Alpha", "Beta", "Orphan"]
        )
        self.assertEqual(tracks[0]["id"], self.first.pk)
        self.assertEqual(tracks[0]["videoId"], "video-alpha")
        self.assertEqual(tracks[0]["playlistId"], self.playlist.pk)
        self.assertIsNone(tracks[2]["playlistId"])

    def test_tracks_endpoint_mixed_returns_the_same_tracks(self):
        """?sort=mixed shuffles the order (order_by("?")) but never
        changes the set: the same three enabled tracks come back in a
        random order, so the test compares sorted names."""
        response = self.client.get(reverse("api-radio-get-tracks"), {"sort": "mixed"})
        tracks = response.json()["data"]["tracks"]
        self.assertEqual(
            sorted(track["name"] for track in tracks), ["Alpha", "Beta", "Orphan"]
        )

    def test_playlists_endpoint_counts_enabled_tracks(self):
        """The playlists endpoint annotates each playlist with the
        count of its ENABLED tracks (a filtered Count): the
        three-track playlist reports 2 because Zeta is disabled."""
        response = self.client.get(reverse("api-radio-get-playlists"))
        self.assertEqual(response.status_code, 200)
        playlists = response.json()["data"]["playlists"]
        self.assertEqual(len(playlists), 1)
        self.assertEqual(playlists[0]["name"], "Chillwave")
        self.assertEqual(playlists[0]["trackCount"], 2)

    def test_playlist_tracks_endpoint(self):
        """The per-playlist endpoint returns that playlist's enabled
        tracks sorted by name — Alpha and Beta, in order."""
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": self.playlist.pk})
        )
        self.assertEqual(response.status_code, 200)
        tracks = response.json()["data"]["tracks"]
        self.assertEqual([track["name"] for track in tracks], ["Alpha", "Beta"])

    def test_playlist_tracks_endpoint_mixed(self):
        """The same endpoint with ?sort=mixed still returns exactly
        the enabled tracks of the playlist, in random order —
        compared as a sorted set."""
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": self.playlist.pk}),
            {"sort": "mixed"},
        )
        tracks = response.json()["data"]["tracks"]
        self.assertEqual(sorted(track["name"] for track in tracks), ["Alpha", "Beta"])

    def test_unknown_playlist_returns_404(self):
        """A playlist id that does not exist raises DoesNotExist in
        the view, which answers with a 404 JSON error payload
        (errors=True) instead of a traceback."""
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": 999999})
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response.json()["errors"])

    def test_non_numeric_playlist_id_returns_404(self):
        """A non-numeric pk makes RadioPlaylist.objects.get raise
        ValueError (an invalid primary key type) — the view catches
        that too and answers 404, so a malformed URL never 500s."""
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": "not-a-number"})
        )
        self.assertEqual(response.status_code, 404)


class FavoritesApiTests(TestCase):
    """The favorites API behind the radio's star toggle: the account's
    own favorited tracks (enabled only, in added order) and the
    add/remove toggle — both closed to anonymous visitors."""

    def setUp(self):
        """Two accounts, one playlist holding an enabled and a disabled
        track — the same furniture as RadioApiTests, plus a second user
        to prove favorites never leak across accounts."""
        self.user = User.objects.create_user(
            username="listener",
            password="test-pass-123",
            email="listener@example.com",
        )
        self.other = User.objects.create_user(
            username="other",
            password="test-pass-123",
            email="other@example.com",
        )
        self.playlist = RadioPlaylist.objects.create(name="Chillwave")
        self.first = RadioTrack.objects.create(
            playlist=self.playlist, name="Alpha", url="video-alpha"
        )
        self.second = RadioTrack.objects.create(
            playlist=self.playlist, name="Beta", url="video-beta"
        )
        self.disabled = RadioTrack.objects.create(
            playlist=self.playlist, name="Zeta", url="video-zeta", is_enabled=False
        )

    def favorite(self, track, user=None):
        """Record a favorite for the given user (the main listener by
        default)."""
        return FavoritedTrack.objects.create(user=user or self.user, track=track)

    def toggle(self, track_id):
        """POST the toggle endpoint as the logged-in listener and
        return the response."""
        self.client.force_login(self.user)
        return self.client.post(
            reverse("api-radio-favorites"),
            data={"trackId": track_id},
            content_type="application/json",
        )

    def test_favorites_get_requires_login(self):
        """An anonymous GET gets the 403 error envelope: favorites
        belong to an account, there is nothing anonymous to serve."""
        response = self.client.get(reverse("api-radio-favorites"))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()["errors"])

    def test_toggle_favorite_requires_login(self):
        """The same gate on the toggle: an anonymous POST never
        touches the favorites table."""
        response = self.client.post(
            reverse("api-radio-favorites"),
            data={"trackId": self.first.pk},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(FavoritedTrack.objects.exists())

    def test_get_returns_own_favorites_in_added_order(self):
        """The list is the account's own favorites in added order —
        Beta before Alpha because it was favorited first — and every
        payload entry carries the same track shape the radio serves
        everywhere else (videoId, name, playlistId)."""
        self.favorite(self.second)
        self.favorite(self.first)
        self.client.force_login(self.user)
        response = self.client.get(reverse("api-radio-favorites"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["errors"])
        tracks = data["data"]["tracks"]
        self.assertEqual([track["name"] for track in tracks], ["Beta", "Alpha"])
        self.assertEqual(tracks[0]["videoId"], "video-beta")
        self.assertEqual(tracks[0]["playlistId"], self.playlist.pk)

    def test_get_filters_disabled_favorites(self):
        """A disabled track never plays, so it never leaks into the
        favorites list even while favorited — and it comes back once
        the admins re-enable it (the favorite survives the outage)."""
        self.favorite(self.first)
        self.favorite(self.disabled)
        self.client.force_login(self.user)
        url = reverse("api-radio-favorites")

        def favorite_names():
            return [
                track["name"] for track in self.client.get(url).json()["data"]["tracks"]
            ]

        self.assertEqual(favorite_names(), ["Alpha"])
        self.disabled.is_enabled = True
        self.disabled.save()
        self.assertEqual(favorite_names(), ["Alpha", "Zeta"])

    def test_get_mixed_returns_the_same_set(self):
        """?sort=mixed shuffles the order but keeps the set: the same
        enabled favorites come back, compared as a sorted list."""
        self.favorite(self.first)
        self.favorite(self.second)
        self.client.force_login(self.user)
        response = self.client.get(reverse("api-radio-favorites"), {"sort": "mixed"})
        tracks = response.json()["data"]["tracks"]
        self.assertEqual(sorted(track["name"] for track in tracks), ["Alpha", "Beta"])

    def test_toggle_adds_then_removes(self):
        """The star is a single toggle: one POST adds (favorited true),
        the next removes (favorited false), and the database row
        follows it both ways."""
        response = self.toggle(self.first.pk)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["data"]["favorited"])
        self.assertTrue(
            FavoritedTrack.objects.filter(user=self.user, track=self.first).exists()
        )
        response = self.toggle(self.first.pk)
        self.assertFalse(response.json()["data"]["favorited"])
        self.assertFalse(
            FavoritedTrack.objects.filter(user=self.user, track=self.first).exists()
        )

    def test_toggle_unknown_track_returns_404(self):
        """A track id that does not exist answers 404 without
        touching the favorites table."""
        response = self.toggle(999999)
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response.json()["errors"])
        self.assertFalse(FavoritedTrack.objects.exists())

    def test_toggle_without_track_id_returns_400(self):
        """A payload without trackId is rejected with 400 — the
        toggle needs to know which track to star."""
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("api-radio-favorites"),
            data={},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["errors"])

    def test_favorites_are_per_account(self):
        """Favorites never leak across accounts: the list is scoped to
        the requesting user, and toggling leaves everyone else's rows
        untouched — the same track can be favorited by both."""
        self.favorite(self.first, user=self.other)
        self.client.force_login(self.user)
        tracks = self.client.get(reverse("api-radio-favorites")).json()["data"][
            "tracks"
        ]
        self.assertEqual(tracks, [])
        self.toggle(self.first.pk)
        self.assertEqual(FavoritedTrack.objects.count(), 2)
        self.assertTrue(
            FavoritedTrack.objects.filter(user=self.user, track=self.first).exists()
        )
        self.assertTrue(
            FavoritedTrack.objects.filter(user=self.other, track=self.first).exists()
        )


class EssayReviewDetailTests(TestCase):
    """The essay detail page behind the warden console: the full essay
    plus the review form — a comment, a 0-5 mark and the ACCEPT/REJECT
    verdict — and the one-review-per-essay bookkeeping that goes with
    it (EssayReview is a OneToOne on Essay; the Essay model itself is
    never modified by the review)."""

    def setUp(self):
        """The same two sides as ServerReviewTests: a warden (group
        carrying GroupMetadata priority 9000, the SERVER_REVIEW_PRIORITY
        tier) and a candidate with no decorated groups."""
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
        """Create an essay for the candidate with the given status; the
        text is always the valid 300-word essay, so tests vary only
        what they care about."""
        return Essay.objects.create(
            user=self.candidate,
            minecraft_username=username,
            text=WORTHY_ESSAY,
            status=status,
        )

    def test_detail_requires_login(self):
        """The detail page is behind @login_required like the console:
        an anonymous visitor is bounced to the login page with next=
        pointing back at the essay URL."""
        essay = self.make_essay()
        response = self.client.get(
            reverse("community:server_review_essay", args=[essay.pk])
        )
        self.assertRedirects(
            response,
            f"{reverse('login')}?next="
            f"{reverse('community:server_review_essay', args=[essay.pk])}",
        )

    def test_detail_403_for_non_warden(self):
        """The same priority gate as the console: a candidate without
        a decorated group gets PermissionDenied -> 403 instead of the
        essay page."""
        essay = self.make_essay()
        self.client.force_login(self.candidate)
        response = self.client.get(
            reverse("community:server_review_essay", args=[essay.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_pending_essay_renders_with_review_form(self):
        """A pending essay opens with its full text and the review
        form: the comment textarea, the star radios (0-5) and both
        verdict buttons."""
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.get(
            reverse("community:server_review_essay", args=[essay.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, essay.minecraft_username)
        self.assertContains(response, "WARDEN'S COMMENT")
        self.assertContains(response, 'name="mark"')
        self.assertContains(response, 'value="accept"')
        self.assertContains(response, 'value="reject"')

    def test_accept_creates_review_and_grants_role(self):
        """The verdict flow on the detail page: posting a comment plus
        a mark saves the EssayReview, flips the essay to APPROVED —
        the post_save signal grants the Server Player group — and
        returns to the console."""
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review_essay", args=[essay.pk]),
            {"text": "Well argued.", "mark": 4, "action": "accept"},
        )
        self.assertRedirects(response, reverse("community:server_review"))
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.APPROVED)
        review = EssayReview.objects.get()
        self.assertEqual(review.essay, essay)
        self.assertEqual(review.text, "Well argued.")
        self.assertEqual(review.mark, 4)
        self.assertTrue(self.candidate.groups.filter(name=SERVER_PLAYER_GROUP).exists())

    def test_reject_creates_review_without_granting_role(self):
        """The negative verdict: the essay becomes REJECTED, the review
        is still recorded, and the candidate gets no group — only
        APPROVED triggers the role grant in the signal."""
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review_essay", args=[essay.pk]),
            {"text": "Needs work.", "mark": 2, "action": "reject"},
        )
        self.assertRedirects(response, reverse("community:server_review"))
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.REJECTED)
        self.assertEqual(EssayReview.objects.get().mark, 2)
        self.assertFalse(
            self.candidate.groups.filter(name=SERVER_PLAYER_GROUP).exists()
        )

    def test_mark_out_of_range_is_rejected(self):
        """The model validators (0-5) guard the form too: a mark of 9
        re-renders the page with errors (200, no redirect) and saves
        nothing — no review, essay still pending."""
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review_essay", args=[essay.pk]),
            {"text": "Whatever.", "mark": 9, "action": "accept"},
        )
        self.assertEqual(response.status_code, 200)
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.CREATED)
        self.assertEqual(EssayReview.objects.count(), 0)

    def test_empty_comment_is_rejected(self):
        """The comment is required: a verdict without feedback would
        leave the candidate in the dark, which is exactly what this
        feature exists to fix. Whitespace-only text does not count."""
        essay = self.make_essay()
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review_essay", args=[essay.pk]),
            {"text": "   ", "mark": 3, "action": "accept"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(EssayReview.objects.count(), 0)
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.CREATED)

    def test_verdict_on_judged_essay_is_refused(self):
        """Idempotence guard, same spirit as the console's: the detail
        page only judges essays that are still CREATED, so a verdict
        posted for an already-rejected essay changes nothing."""
        essay = self.make_essay(status=Essay.Status.REJECTED)
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("community:server_review_essay", args=[essay.pk]),
            {"text": "Too late.", "mark": 1, "action": "accept"},
        )
        self.assertRedirects(
            response, reverse("community:server_review_essay", args=[essay.pk])
        )
        essay.refresh_from_db()
        self.assertEqual(essay.status, Essay.Status.REJECTED)
        self.assertEqual(EssayReview.objects.count(), 0)

    def test_judged_essay_renders_readonly_with_review(self):
        """An already-judged essay opens without the form: the verdict
        banner plus the stored review are shown instead, and no
        verdict buttons remain on the page."""
        essay = self.make_essay(status=Essay.Status.REJECTED)
        EssayReview.objects.create(essay=essay, text="Too short.", mark=1)
        self.client.force_login(self.reviewer)
        response = self.client.get(
            reverse("community:server_review_essay", args=[essay.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "REJECTED")
        self.assertContains(response, "Too short.")
        self.assertNotContains(response, 'value="accept"')

    def test_existing_review_prefills_and_verdict_updates_it(self):
        """The future automatic-reviewer case: a review already on the
        essay opens the form prefilled, and the warden's verdict
        updates that same record instead of creating a second one —
        one essay, one review (OneToOne)."""
        essay = self.make_essay()
        EssayReview.objects.create(essay=essay, text="Draft review.", mark=3)
        self.client.force_login(self.reviewer)
        response = self.client.get(
            reverse("community:server_review_essay", args=[essay.pk])
        )
        self.assertContains(response, "Draft review.")
        self.client.post(
            reverse("community:server_review_essay", args=[essay.pk]),
            {"text": "Final word.", "mark": 5, "action": "accept"},
        )
        self.assertEqual(EssayReview.objects.count(), 1)
        review = EssayReview.objects.get()
        self.assertEqual(review.text, "Final word.")
        self.assertEqual(review.mark, 5)


class MusicProposalTests(TestCase):
    """The music proposal surface behind the header's vote menu: the
    public voting board plus the login-gated proposal form, which now
    really saves ProposedTrack rows. The board's track list and the
    voting logic themselves are a separate step and are still stubs."""

    def setUp(self):
        """A plain proposer: an account ready to log in and no
        proposals yet — a clean slate for every test here."""
        self.user = User.objects.create_user(
            username="proposer", password="test-pass-123"
        )

    def test_music_votes_page_is_public(self):
        """The board opens to everyone: a 200 without logging in, the
        vote menu lives in the shell, and the page carries the button
        leading to the proposal form. (Kept from the stub era — the
        board page itself is still list-less.)"""
        response = self.client.get(reverse("community:music_votes"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="voteButton"')
        self.assertContains(response, reverse("community:music_propose"))

    def test_music_propose_requires_login(self):
        """The form is behind login: an anonymous GET is redirected to
        the login page instead of rendering — a proposal belongs to an
        account, so the account is needed up front."""
        response = self.client.get(reverse("community:music_propose"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_propose_form_renders_for_logged_in_user(self):
        """A logged-in user gets the form carrying the three model
        fields — name, url and playlist — under one CSRF token."""
        self.client.force_login(self.user)
        response = self.client.get(reverse("community:music_propose"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="name"')
        self.assertContains(response, 'name="url"')
        self.assertContains(response, 'name="playlist"')

    def test_valid_proposal_creates_track_and_returns_to_board(self):
        """A valid submission saves the ProposedTrack under the
        logged-in user — a full watch?v= link is reduced to the bare
        video id — and returns to the board via POST/redirect/GET,
        where the confirmation flash now renders. The redirect target
        is checked without fetching (fetch_redirect_response=False):
        fetching it here would consume the message before the explicit
        GET below can see it."""
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("community:music_propose"),
            {
                "name": "Starship",
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "playlist": "hangar ambience",
            },
        )
        self.assertRedirects(
            response,
            reverse("community:music_votes"),
            fetch_redirect_response=False,
        )
        track = ProposedTrack.objects.get()
        self.assertEqual(track.user, self.user)
        self.assertEqual(track.name, "Starship")
        self.assertEqual(track.url, "dQw4w9WgXcQ")
        self.assertEqual(track.playlist, "hangar ambience")
        board = self.client.get(reverse("community:music_votes"))
        self.assertContains(board, "Proposal received")

    def test_bare_video_id_and_youtu_be_links_are_accepted(self):
        """The url field takes the bare 11-symbol id or a youtu.be
        short link just as well as a watch?v= link; every accepted
        form is stored as the id alone."""
        self.client.force_login(self.user)
        self.client.post(
            reverse("community:music_propose"),
            {"name": "Bare", "url": "dQw4w9WgXcQ", "playlist": "p"},
        )
        self.client.post(
            reverse("community:music_propose"),
            {
                "name": "Short",
                "url": "https://youtu.be/aB3cD4eF5gH",
                "playlist": "p",
            },
        )
        self.assertEqual(
            list(ProposedTrack.objects.order_by("pk").values_list("url", flat=True)),
            ["dQw4w9WgXcQ", "aB3cD4eF5gH"],
        )

    def test_duplicate_video_is_rejected(self):
        """The unique url stops a second proposal for the same video:
        nothing is created and the form comes back with the error on a
        200 instead of redirecting."""
        ProposedTrack.objects.create(
            user=self.user, name="First", url="dQw4w9WgXcQ", playlist="p"
        )
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("community:music_propose"),
            {"name": "Second", "url": "dQw4w9WgXcQ", "playlist": "p"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ProposedTrack.objects.count(), 1)
        self.assertContains(response, "already on the airwaves")

    def test_non_youtube_url_is_rejected(self):
        """A value that is neither a video id nor a YouTube link fails
        validation — no row appears and the reason is shown."""
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("community:music_propose"),
            {
                "name": "Nope",
                "url": "https://soundcloud.com/some-track",
                "playlist": "p",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ProposedTrack.objects.count(), 0)
        self.assertContains(response, "does not look like a YouTube video")


class ProposedTrackRateTests(TestCase):
    """The rate record behind the future voting: one user's 0–5 mark
    on a proposed track. No view consumes it yet — these tests pin the
    shape (FKs to user and track, the range validators) so the voting
    step can build on it."""

    def setUp(self):
        """A proposer with one track on the board to rate."""
        self.user = User.objects.create_user(
            username="proposer", password="test-pass-123"
        )
        self.track = ProposedTrack.objects.create(
            user=self.user, name="Starship", url="dQw4w9WgXcQ", playlist="p"
        )

    def test_rate_saves_with_valid_mark(self):
        """A 0–5 mark passes validation and stores as-is; str() reads
        like the record it is, ready for the voting UI to render."""
        rate = ProposedTrackRate(user=self.user, track=self.track, rate=4)
        rate.full_clean()
        rate.save()
        self.assertEqual(ProposedTrackRate.objects.get().rate, 4)
        self.assertIn("4", str(rate))

    def test_mark_out_of_range_is_rejected(self):
        """The validators refuse marks outside 0–5 on full_clean —
        the guarantee any future vote form can rely on."""
        bad = ProposedTrackRate(user=self.user, track=self.track, rate=6)
        with self.assertRaises(ValidationError):
            bad.full_clean()
        bad.rate = -1
        with self.assertRaises(ValidationError):
            bad.full_clean()


class MusicBoardViewTests(TestCase):
    """The voting board page (community:music_votes): it lists every
    proposed track with its live aggregate, names the proposer, and
    wires the per-track player and star control — including the two
    lock-outs: a proposer never rates their own track, and an
    anonymous visitor only gets a login prompt."""

    def setUp(self):
        """A proposer with one track already on the board."""
        self.owner = User.objects.create_user(
            username="owner", password="test-pass-123", email="owner@example.com"
        )
        self.voter = User.objects.create_user(
            username="voter", password="test-pass-123", email="voter@example.com"
        )
        self.track = ProposedTrack.objects.create(
            user=self.owner, name="Starship", url="dQw4w9WgXcQ", playlist="chill"
        )

    def vote(self, rate, user=None, track=None):
        """Record a vote directly on the model (the board view only
        reads these rows — it never writes them)."""
        ProposedTrackRate.objects.create(
            user=user or self.voter, track=track or self.track, rate=rate
        )

    def test_board_lists_track_with_name_proposer_and_video(self):
        """The board renders the proposal's name, its proposer and the
        YouTube sanity-check link (built from the stored video id), so
        a visitor can both listen and verify the source."""
        response = self.client.get(reverse("community:music_votes"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Starship")
        self.assertContains(response, "owner")  # proposer display name
        self.assertContains(response, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def test_board_shows_live_average_and_vote_count(self):
        """The overall rating is the live aggregate: two marks (3 and
        4) average to 3.5 over two votes, and both numbers are on the
        page before anyone clicks anything."""
        self.vote(3)
        self.vote(4, user=self.owner)  # a second voter is fine here
        response = self.client.get(reverse("community:music_votes"))
        self.assertContains(response, "3.5")
        self.assertContains(response, "(2)")

    def test_board_unrated_track_shows_a_dash(self):
        """A track with no votes has no average to show — the board
        prints an em dash instead of a misleading 0.0."""
        response = self.client.get(reverse("community:music_votes"))
        self.assertContains(response, "—")
        self.assertContains(response, "(0)")

    def test_board_marks_the_owner_and_locks_their_stars(self):
        """The proposer sees their own track with the star control
        disabled and an explanatory hint — rating yourself would not
        be fair, and the lock is rendered, not just enforced."""
        self.client.force_login(self.owner)
        response = self.client.get(reverse("community:music_votes"))
        self.assertContains(response, "You cannot rate your own proposal.")
        # Every vote control inside the owner's track card is disabled
        # (the 0 chip plus the five stars — six in all).
        content = response.content.decode()
        article = content.split('class="feature-card mv-track"')[1].split("</article>")[
            0
        ]
        self.assertEqual(article.count("disabled"), 6)

    def test_board_shows_the_visitor_own_vote(self):
        """A visitor who already voted sees their mark lit: the row
        carries their rate and the matching star renders with the "on"
        class so the board remembers their choice."""
        self.vote(4)
        self.client.force_login(self.voter)
        response = self.client.get(reverse("community:music_votes"))
        track_row = [
            row
            for row in response.context["pending_tracks"]
            if row["id"] == self.track.pk
        ][0]
        self.assertEqual(track_row["user_rate"], 4)
        self.assertFalse(track_row["is_owner"])

    def test_board_anonymous_gets_a_login_prompt_not_stars(self):
        """An anonymous visitor can read the board but not vote: the
        star controls are disabled and a login link is offered."""
        response = self.client.get(reverse("community:music_votes"))
        self.assertContains(response, reverse("login"))
        content = response.content.decode()
        self.assertIn("Log in to vote.", content)

    def test_board_orders_newest_first(self):
        """Proposals are listed newest first — verified with string
        indexes so "Newer" must appear before "Older" in the HTML."""
        ProposedTrack.objects.create(
            user=self.owner, name="Older", url="old00000001", playlist="p"
        )
        ProposedTrack.objects.create(
            user=self.owner, name="Newer", url="new00000001", playlist="p"
        )
        response = self.client.get(reverse("community:music_votes"))
        content = response.content.decode()
        self.assertLess(content.index("Newer"), content.index("Older"))

    def test_board_sort_control_marks_the_active_order(self):
        """The board carries the SORT switch with its three orders, and
        the active one arrives preselected so the page never lies about
        what it is showing."""
        response = self.client.get(
            reverse("community:music_votes") + "?sort=rating_asc"
        )
        content = response.content.decode()
        self.assertIn('name="sort"', content)
        self.assertIn('<option value="rating_asc" selected', content)

    def test_board_best_rated_sort_orders_by_average_descending(self):
        """SORT=rating_desc puts the higher aggregate on top: marks of
        5 and 4 (average 4.5) must precede 1 and 2 (average 1.5)."""
        hot = ProposedTrack.objects.create(
            user=self.owner, name="Hot", url="hot000000001", playlist="p"
        )
        cold = ProposedTrack.objects.create(
            user=self.owner, name="Cold", url="cold00000001", playlist="p"
        )
        # One row per (user, track), so the second mark on each track
        # comes from the owner (proposers may rate other people's tracks).
        self.vote(5, track=hot)
        self.vote(4, user=self.owner, track=hot)
        self.vote(1, track=cold)
        self.vote(2, user=self.owner, track=cold)
        response = self.client.get(
            reverse("community:music_votes") + "?sort=rating_desc"
        )
        content = response.content.decode()
        self.assertLess(content.index("Hot"), content.index("Cold"))

    def test_board_lowest_rated_sort_orders_by_average_ascending(self):
        """SORT=rating_asc mirrors it: the lower aggregate leads."""
        hot = ProposedTrack.objects.create(
            user=self.owner, name="Hot", url="hot000000002", playlist="p"
        )
        cold = ProposedTrack.objects.create(
            user=self.owner, name="Cold", url="cold00000002", playlist="p"
        )
        self.vote(5, track=hot)
        self.vote(4, user=self.owner, track=hot)
        self.vote(1, track=cold)
        self.vote(2, user=self.owner, track=cold)
        response = self.client.get(
            reverse("community:music_votes") + "?sort=rating_asc"
        )
        content = response.content.decode()
        self.assertLess(content.index("Cold"), content.index("Hot"))

    def test_board_rating_sorts_keep_unrated_tracks_at_the_bottom(self):
        """A proposal with no marks has no aggregate to rank by, so it
        stays below the rated ones in both rating directions instead of
        posing as the best or the worst on the board."""
        zephyr = ProposedTrack.objects.create(
            user=self.owner, name="Zephyr", url="zephyr00001", playlist="p"
        )
        self.vote(3, track=zephyr)
        for sort_key in ("rating_desc", "rating_asc"):
            with self.subTest(sort_key=sort_key):
                response = self.client.get(
                    reverse("community:music_votes") + "?sort=" + sort_key
                )
                content = response.content.decode()
                self.assertLess(content.index("Zephyr"), content.index("Starship"))

    def test_board_unknown_sort_falls_back_to_newest_first(self):
        """An unknown sort value is ignored: the board keeps its
        newest-first default rather than erroring or emptying."""
        ProposedTrack.objects.create(
            user=self.owner, name="Older", url="old00000003", playlist="p"
        )
        ProposedTrack.objects.create(
            user=self.owner, name="Newer", url="new00000003", playlist="p"
        )
        response = self.client.get(reverse("community:music_votes") + "?sort=bogus")
        content = response.content.decode()
        self.assertLess(content.index("Newer"), content.index("Older"))

    def test_board_empty_state_when_nothing_proposed(self):
        """With no proposals the board still renders, but shows its
        empty-state invitation instead of a track list."""
        ProposedTrack.objects.all().delete()
        response = self.client.get(reverse("community:music_votes"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No tracks proposed yet")


class MusicVoteApiTests(TestCase):
    """The vote endpoint (api-music-vote): the board's single writing
    piece. It casts or revises a 0–5 mark on a proposed track — one
    row per (user, track), last value wins — and returns the fresh
    aggregate so the page can repaint live. Gates: login required, no
    self-ratings, strict 0–5 range."""

    VOTE_URL = "api-music-vote"

    def setUp(self):
        """A proposer with a track on the board, plus a separate voter
        (the proposer cannot rate their own track, so the happy path
        needs someone else)."""
        self.owner = User.objects.create_user(
            username="owner", password="test-pass-123", email="owner@example.com"
        )
        self.voter = User.objects.create_user(
            username="voter", password="test-pass-123", email="voter@example.com"
        )
        self.track = ProposedTrack.objects.create(
            user=self.owner, name="Starship", url="dQw4w9WgXcQ", playlist="chill"
        )

    def cast(self, rate, user=None, track_id=None):
        """POST the vote endpoint as the given user and return the
        parsed response."""
        self.client.force_login(user or self.voter)
        response = self.client.post(
            reverse(self.VOTE_URL),
            data={
                "trackId": self.track.pk if track_id is None else track_id,
                "rate": rate,
            },
            content_type="application/json",
        )
        return response

    def test_vote_requires_login(self):
        """An anonymous visitor gets the 403 error envelope: a vote
        belongs to an account, so the endpoint never writes for a
        stranger."""
        response = self.client.post(
            reverse(self.VOTE_URL),
            data={"trackId": self.track.pk, "rate": 4},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()["errors"])
        self.assertEqual(ProposedTrackRate.objects.count(), 0)

    def test_vote_creates_the_rate_and_returns_aggregate(self):
        """The happy path: the first POST inserts the ProposedTrackRate
        and answers with the fresh aggregate — rate 4, average 4.0 over
        one vote — so the board can repaint without a refetch."""
        response = self.cast(4)
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["rate"], 4)
        self.assertEqual(data["average"], 4.0)
        self.assertEqual(data["votes"], 1)
        rate = ProposedTrackRate.objects.get()
        self.assertEqual(rate.user, self.voter)
        self.assertEqual(rate.track, self.track)
        self.assertEqual(rate.rate, 4)

    def test_revote_updates_the_same_row_instead_of_duplicating(self):
        """The mechanic: click 1, change your mind, click 5. The second
        POST revises the same row — still exactly one rate, now 5 — so
        a user votes once but may revote freely."""
        self.cast(1)
        response = self.cast(5)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["rate"], 5)
        self.assertEqual(ProposedTrackRate.objects.count(), 1)
        self.assertEqual(ProposedTrackRate.objects.get().rate, 5)

    def test_zero_is_a_real_votable_score(self):
        """0 is a genuine mark, not "unrated": the endpoint accepts it
        and stores it, and the aggregate reflects it (a single 0
        averages to 0.0)."""
        response = self.cast(0)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["rate"], 0)
        self.assertEqual(response.json()["data"]["average"], 0.0)
        self.assertEqual(ProposedTrackRate.objects.get().rate, 0)

    def test_proposer_cannot_rate_their_own_track(self):
        """Self-rating is refused with 403 — it would not be fair — and
        no row is written."""
        response = self.cast(5, user=self.owner)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()["errors"])
        self.assertEqual(ProposedTrackRate.objects.count(), 0)

    def test_rate_out_of_range_is_rejected(self):
        """Marks outside 0–5 are rejected with 400 before anything is
        stored — 6 above, -1 below."""
        self.assertEqual(self.cast(6).status_code, 400)
        self.assertEqual(self.cast(-1).status_code, 400)
        self.assertEqual(ProposedTrackRate.objects.count(), 0)

    def test_missing_track_id_is_rejected(self):
        """A payload without trackId is a 400 — the endpoint cannot
        guess which track to rate."""
        self.client.force_login(self.voter)
        response = self.client.post(
            reverse(self.VOTE_URL),
            data={"rate": 4},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["errors"])

    def test_unknown_track_is_rejected(self):
        """A track id that does not exist answers 404 without writing
        anything."""
        response = self.cast(4, track_id=999999)
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response.json()["errors"])
        self.assertEqual(ProposedTrackRate.objects.count(), 0)

    def test_non_numeric_rate_is_rejected(self):
        """A rate that is not a number fails the int() coercion and
        comes back as a 400 rather than a 500."""
        response = self.cast("not-a-number")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["errors"])

    def test_aggregate_averages_every_vote_to_one_decimal(self):
        """With three voters (2, 4, 5) the average is 3.7 over three
        votes — the response carries the true aggregate, not just the
        caller's own mark. The proposer stays out: only non-owners can
        vote, so the three marks come from three separate accounts."""
        voter2 = User.objects.create_user(
            username="voter2", password="test-pass-123", email="voter2@example.com"
        )
        voter3 = User.objects.create_user(
            username="voter3", password="test-pass-123", email="voter3@example.com"
        )
        self.cast(2)  # the setUp voter
        self.cast(4, user=voter2)
        response = self.cast(5, user=voter3)  # the last vote returns the aggregate
        data = response.json()["data"]
        self.assertEqual(data["average"], 3.7)
        self.assertEqual(data["votes"], 3)


class ProposedTrackReviewTests(TestCase):
    """The admin review surface for proposed tracks: the detail page
    (community:music_track_review) gated on the same hangar-admin tier
    as the essay console, the read-only playlist matcher that ranks
    existing playlists against the proposal's free-form tag, and the
    two verdicts — approve creates a real RadioTrack (to an existing,
    a newly named or no playlist) and flips the proposal to approved,
    reject flips it to rejected. Nothing is ever deleted: decided
    proposals stay as history, render read-only, leave the board's
    voting section for the history one and stop collecting votes."""

    def setUp(self):
        """Three sides: a proposer with one pending proposal tagged
        "chill", a hangar admin (group carrying GroupMetadata priority
        9000, the SERVER_REVIEW_PRIORITY tier) and a plain member the
        gate must refuse."""
        self.proposer = User.objects.create_user(
            username="proposer", password="test-pass-123", email="proposer@example.com"
        )
        self.track = ProposedTrack.objects.create(
            user=self.proposer, name="Starship", url="dQw4w9WgXcQ", playlist="chill"
        )
        self.admin = User.objects.create_user(
            username="admin", password="test-pass-123", email="admin@example.com"
        )
        admin_group = Group.objects.create(name="Admin")
        GroupMetadata.objects.create(group=admin_group, priority=9000, is_special=True)
        self.admin.groups.add(admin_group)
        self.member = User.objects.create_user(
            username="member", password="test-pass-123", email="member@example.com"
        )

    def review_url(self):
        """The review page URL of the setUp proposal."""
        return reverse("community:music_track_review", args=[self.track.pk])

    def approve(self, **overrides):
        """POST the approve action as the admin and return the
        response; every form field can be overridden."""
        data = {
            "action": "approve",
            "name": "Starship",
            "url": "dQw4w9WgXcQ",
            "playlist": "",
            "new_playlist_name": "",
        }
        data.update(overrides)
        return self.client.post(self.review_url(), data)

    def test_new_proposals_default_to_pending(self):
        """A freshly created proposal carries the pending status —
        the default the whole review flow starts from."""
        self.assertEqual(self.track.status, ProposedTrack.Status.PENDING)

    def test_review_requires_login(self):
        """Anonymous visitors are bounced to the login page — the
        review is @login_required before the admin gate."""
        response = self.client.get(self.review_url())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_review_refuses_non_admin_members(self):
        """A logged-in member without the priority-9000 group gets
        403 — the review console is hangar admin only."""
        self.client.force_login(self.member)
        response = self.client.get(self.review_url())
        self.assertEqual(response.status_code, 403)

    def test_review_renders_for_admin(self):
        """The admin sees the proposal detail: its name, the status
        chip, the matcher panel and the approve form with its action
        buttons."""
        self.client.force_login(self.admin)
        response = self.client.get(self.review_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Starship")
        self.assertContains(response, "PENDING")
        self.assertContains(response, "PLAYLIST MATCH")
        self.assertContains(response, 'name="action"')

    def test_unknown_proposal_is_404(self):
        """A review URL pointing at a proposal that does not exist
        answers 404 — no guesswork, no half page."""
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("community:music_track_review", args=[999999])
        )
        self.assertEqual(response.status_code, 404)

    def test_matcher_ranks_exact_and_contains_and_drops_noise(self):
        """The matcher ranks a playlist named exactly like the tag
        first, then one whose name contains it, and drops anything
        below the similarity floor."""
        exact = RadioPlaylist.objects.create(name="Chill")
        contains = RadioPlaylist.objects.create(name="Chill Beats")
        noise = RadioPlaylist.objects.create(name="Hard Rock")
        matches = find_matching_playlists("chill", [noise, contains, exact])
        self.assertEqual([p for p, _score, _kind in matches], [exact, contains])
        self.assertEqual([kind for _p, _score, kind in matches], ["exact", "contains"])

    def test_matcher_finds_similar_names(self):
        """A near-miss tag (a typo-level difference) still surfaces
        as a "similar" candidate rather than vanishing."""
        playlist = RadioPlaylist.objects.create(name="Hangar Ambience")
        matches = find_matching_playlists("hangar ambient", [playlist])
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0][2], "similar")

    def test_matcher_returns_nothing_for_a_blank_tag(self):
        """An empty (or whitespace-only) playlist tag has nothing to
        match against — the matcher answers with an empty list."""
        RadioPlaylist.objects.create(name="Chill")
        self.assertEqual(find_matching_playlists("", RadioPlaylist.objects.all()), [])
        self.assertEqual(
            find_matching_playlists("   ", RadioPlaylist.objects.all()), []
        )

    def test_review_page_shows_matches_without_touching_the_database(self):
        """The suggestions render on the page, and merely looking at
        it creates no playlist, no RadioTrack and flips no status —
        every database change stays an explicit admin action."""
        RadioPlaylist.objects.create(name="Chill")
        self.client.force_login(self.admin)
        response = self.client.get(self.review_url())
        self.assertContains(response, "Chill")
        self.assertContains(response, "exact match")
        self.assertEqual(RadioPlaylist.objects.count(), 1)
        self.assertEqual(RadioTrack.objects.count(), 0)
        self.assertEqual(self.track.status, ProposedTrack.Status.PENDING)

    def test_approve_form_starts_filled_from_the_proposal(self):
        """The approve form opens pre-filled with the proposal's own
        name, video id and playlist tag — the admin edits, does not
        retype."""
        self.client.force_login(self.admin)
        response = self.client.get(self.review_url())
        self.assertContains(response, 'value="Starship"')
        self.assertContains(response, 'value="dQw4w9WgXcQ"')
        self.assertContains(response, 'value="chill"')

    def test_approve_links_the_track_to_a_chosen_playlist(self):
        """Approving with an existing playlist from the dropdown
        creates the RadioTrack linked to it and flips the proposal to
        approved — the proposal row itself is kept, never deleted."""
        playlist = RadioPlaylist.objects.create(name="Chill")
        self.client.force_login(self.admin)
        response = self.approve(playlist=str(playlist.pk))
        self.assertRedirects(
            response,
            reverse("community:music_votes"),
            fetch_redirect_response=False,
        )
        radio_track = RadioTrack.objects.get()
        self.assertEqual(radio_track.name, "Starship")
        self.assertEqual(radio_track.url, "dQw4w9WgXcQ")
        self.assertEqual(radio_track.playlist, playlist)
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, ProposedTrack.Status.APPROVED)
        self.assertTrue(ProposedTrack.objects.filter(pk=self.track.pk).exists())

    def test_approve_with_a_new_playlist_name_creates_it(self):
        """Filling in a new playlist name wins over the dropdown: the
        playlist is created from it and the track lands inside."""
        self.client.force_login(self.admin)
        self.approve(new_playlist_name="Deep Space")
        playlist = RadioPlaylist.objects.get()
        self.assertEqual(playlist.name, "Deep Space")
        self.assertEqual(RadioTrack.objects.get().playlist, playlist)
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, ProposedTrack.Status.APPROVED)

    def test_approve_with_an_existing_name_reuses_the_playlist(self):
        """A new name matching an existing playlist (case
        insensitive) reuses it instead of creating a duplicate."""
        existing = RadioPlaylist.objects.create(name="Deep Space")
        self.client.force_login(self.admin)
        self.approve(new_playlist_name="deep space")
        self.assertEqual(RadioPlaylist.objects.count(), 1)
        self.assertEqual(RadioTrack.objects.get().playlist, existing)

    def test_approve_without_a_playlist_leaves_the_track_alone(self):
        """With the dropdown empty and no new name, the track is
        created unlinked — playing on its own, in no playlist."""
        self.client.force_login(self.admin)
        self.approve()
        self.assertIsNone(RadioTrack.objects.get().playlist)
        self.assertEqual(RadioPlaylist.objects.count(), 0)
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, ProposedTrack.Status.APPROVED)

    def test_approve_rejects_a_video_already_on_the_airwaves(self):
        """A video that is already a real RadioTrack cannot be
        approved again: the form comes back with the error, nothing
        new is created and the proposal stays pending."""
        RadioTrack.objects.create(name="Other", url="dQw4w9WgXcQ")
        self.client.force_login(self.admin)
        response = self.approve()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already on the airwaves")
        self.assertEqual(RadioTrack.objects.count(), 1)
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, ProposedTrack.Status.PENDING)

    def test_reject_flips_the_status_without_touching_the_radio(self):
        """Rejecting marks the proposal rejected, creates no
        RadioTrack and returns the admin to the board — the proposal
        stays in the database as history."""
        self.client.force_login(self.admin)
        response = self.client.post(self.review_url(), {"action": "reject"})
        self.assertRedirects(
            response,
            reverse("community:music_votes"),
            fetch_redirect_response=False,
        )
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, ProposedTrack.Status.REJECTED)
        self.assertEqual(RadioTrack.objects.count(), 0)
        self.assertTrue(ProposedTrack.objects.filter(pk=self.track.pk).exists())

    def test_unknown_action_is_refused(self):
        """An action that is neither approve nor reject changes
        nothing — the admin is bounced back to the review page with
        the proposal still pending."""
        self.client.force_login(self.admin)
        response = self.client.post(self.review_url(), {"action": "teleport"})
        self.assertRedirects(response, self.review_url())
        self.assertEqual(self.track.status, ProposedTrack.Status.PENDING)
        self.assertEqual(RadioTrack.objects.count(), 0)

    def test_decided_proposal_renders_read_only(self):
        """An approved proposal shows its verdict instead of the
        approve form — the page is history, not a second chance."""
        self.track.status = ProposedTrack.Status.APPROVED
        self.track.save()
        self.client.force_login(self.admin)
        response = self.client.get(self.review_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "APPROVED")
        self.assertNotContains(response, 'name="action"')

    def test_posting_to_a_decided_proposal_changes_nothing(self):
        """A second verdict on an already-decided proposal is
        refused: the admin is redirected back, the status stands and
        no track is created."""
        self.track.status = ProposedTrack.Status.REJECTED
        self.track.save()
        self.client.force_login(self.admin)
        response = self.approve()
        self.assertRedirects(response, self.review_url())
        self.assertEqual(self.track.status, ProposedTrack.Status.REJECTED)
        self.assertEqual(RadioTrack.objects.count(), 0)

    def test_board_lists_pending_above_the_closed_history(self):
        """The board splits in two: the still-pending proposal stays
        in the voting section on top, the decided ones render below
        under HISTORY carrying their status badges."""
        ProposedTrack.objects.create(
            user=self.proposer,
            name="Approved Tune",
            url="appr00000001",
            playlist="chill",
            status=ProposedTrack.Status.APPROVED,
        )
        ProposedTrack.objects.create(
            user=self.proposer,
            name="Rejected Tune",
            url="rej00000002",
            playlist="chill",
            status=ProposedTrack.Status.REJECTED,
        )
        response = self.client.get(reverse("community:music_votes"))
        content = response.content.decode()
        self.assertLess(content.index("Starship"), content.index("Approved Tune"))
        self.assertContains(response, "HISTORY")
        self.assertIn("mv-status--approved", content)
        self.assertIn("mv-status--rejected", content)
        self.assertEqual(len(response.context["pending_tracks"]), 1)
        self.assertEqual(len(response.context["closed_tracks"]), 2)

    def test_board_shows_the_review_link_only_for_admins(self):
        """The REVIEW link into the review page is rendered for the
        hangar admin only — members and anonymous visitors never see
        it."""
        review_url = reverse("community:music_track_review", args=[self.track.pk])
        self.client.force_login(self.member)
        member_board = self.client.get(reverse("community:music_votes"))
        self.assertNotContains(member_board, review_url)
        self.client.force_login(self.admin)
        admin_board = self.client.get(reverse("community:music_votes"))
        self.assertContains(admin_board, review_url)

    def test_vote_endpoint_refuses_a_decided_proposal(self):
        """Once a proposal is decided it stops collecting marks: a
        vote on an approved or rejected proposal is a 400 and writes
        no rate row."""
        self.track.status = ProposedTrack.Status.APPROVED
        self.track.save()
        self.client.force_login(self.member)
        response = self.client.post(
            reverse("api-music-vote"),
            data={"trackId": self.track.pk, "rate": 4},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["errors"])
        self.assertEqual(ProposedTrackRate.objects.count(), 0)
