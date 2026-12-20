from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import GroupMetadata
from apps.community.models import (
    SERVER_PLAYER_GROUP,
    Essay,
    Project,
    RadioPlaylist,
    RadioTrack,
    TradingBayFluidItem,
    TradingBaySolidItem,
)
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


class TradingBayPricelistTests(TestCase):
    """The trading bay API is populated from the database: every solid
    item and fluid the admins stored shows up in the pricelist payload."""

    def setUp(self):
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
        TradingBaySolidItem.objects.all().delete()
        TradingBayFluidItem.objects.all().delete()
        response = self.client.get(reverse("api-community-get-pricelist"))
        goods = response.json()["data"]["goods"]
        self.assertEqual(goods["items"], [])
        self.assertEqual(goods["fluids"], [])

    def test_new_items_are_enabled_by_default(self):
        self.assertTrue(self.solid.is_enabled)
        self.assertTrue(self.fluid.is_enabled)

    def test_disabled_items_are_not_served_by_the_api(self):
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
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('community:trading_bay_admin')}",
        )

    def test_user_without_priority_gets_403(self):
        self.client.force_login(self.commoner)
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertEqual(response.status_code, 403)

    def test_admin_sees_everything_in_the_database(self):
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
        response = self.client.get(reverse("community:trading_bay_admin"), params)
        self.assertEqual(response.status_code, 200)
        return [item.name for item in response.context["solid_items"]]

    def test_solid_search_matches_each_column_separately(self):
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
        return reverse(
            "community:trading_bay_admin_edit",
            kwargs={"kind": kind, "item_pk": item.pk},
        )

    def make_solid(self, name="Tin Ingot", **kwargs):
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
        item = self.make_solid()
        edit_url = self._edit_url("solid", item)
        response = self.client.get(edit_url)
        self.assertRedirects(response, f"{reverse('login')}?next={edit_url}")

    def test_edit_page_is_gated_on_hangar_admin_priority(self):
        item = self.make_solid()
        self.client.force_login(self.commoner)
        response = self.client.get(self._edit_url("solid", item))
        self.assertEqual(response.status_code, 403)

    def test_unknown_kind_is_404(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse(
                "community:trading_bay_admin_edit",
                kwargs={"kind": "gas", "item_pk": 1},
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_missing_item_is_404(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse(
                "community:trading_bay_admin_edit",
                kwargs={"kind": "solid", "item_pk": 999},
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_edit_page_prefills_the_current_values(self):
        item = self.make_solid(name="Prefill Ingot")
        self.client.force_login(self.admin)
        response = self.client.get(self._edit_url("solid", item))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/trading_bay_admin_edit.html")
        self.assertContains(response, "Prefill Ingot")
        self.assertEqual(response.context["form"].initial["name"], "Prefill Ingot")

    def test_admin_can_edit_a_solid_item(self):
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
        # The edit link must exist for disabled entries too — that is
        # how an admin gets them back online.
        item = self.make_solid(name="Offline Ingot", is_enabled=False)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:trading_bay_admin"))
        self.assertContains(response, self._edit_url("solid", item))
        edit_response = self.client.get(self._edit_url("solid", item))
        self.assertEqual(edit_response.status_code, 200)

    def test_console_offers_an_edit_link_for_every_entry(self):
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
        response = self.client.get(reverse("community:trading_bay"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/trading_bay.html")
        self.assertContains(response, "Tin Ingot")
        self.assertContains(response, "molten.tin")

    def test_disabled_items_are_hidden_from_the_public_page(self):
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
        self.client.force_login(self.admin)
        response = self.client.get(reverse("community:trading_bay"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "community/trading_bay_admin.html")
        self.assertContains(response, "TRADING BAY MANAGER")
        self.assertContains(response, 'name="add_type"')

    def test_browse_page_searches_and_sorts_like_the_console(self):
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
        response = self.client.get(reverse("api-radio-get-tracks"), {"sort": "mixed"})
        tracks = response.json()["data"]["tracks"]
        self.assertEqual(
            sorted(track["name"] for track in tracks), ["Alpha", "Beta", "Orphan"]
        )

    def test_playlists_endpoint_counts_enabled_tracks(self):
        response = self.client.get(reverse("api-radio-get-playlists"))
        self.assertEqual(response.status_code, 200)
        playlists = response.json()["data"]["playlists"]
        self.assertEqual(len(playlists), 1)
        self.assertEqual(playlists[0]["name"], "Chillwave")
        self.assertEqual(playlists[0]["trackCount"], 2)

    def test_playlist_tracks_endpoint(self):
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": self.playlist.pk})
        )
        self.assertEqual(response.status_code, 200)
        tracks = response.json()["data"]["tracks"]
        self.assertEqual([track["name"] for track in tracks], ["Alpha", "Beta"])

    def test_playlist_tracks_endpoint_mixed(self):
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": self.playlist.pk}),
            {"sort": "mixed"},
        )
        tracks = response.json()["data"]["tracks"]
        self.assertEqual(sorted(track["name"] for track in tracks), ["Alpha", "Beta"])

    def test_unknown_playlist_returns_404(self):
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": 999999})
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response.json()["errors"])

    def test_non_numeric_playlist_id_returns_404(self):
        response = self.client.get(
            reverse("api-radio-get-playlist-tracks", kwargs={"pk": "not-a-number"})
        )
        self.assertEqual(response.status_code, 404)
