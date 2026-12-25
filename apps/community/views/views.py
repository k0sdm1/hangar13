from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db.models import Avg, Case, Count, Q, Value, When
from django.http import Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import CustomUser
from apps.community.forms import (
    EssayForm,
    EssayReviewForm,
    ProposedTrackForm,
    ProposedTradingBayItemForm,
    ProposedTradingBayItemRateForm,
    RadioTrackProposalForm,
    TradingBayFluidItemForm,
    TradingBaySolidItemForm,
)
from apps.community.models import (
    SERVER_PLAYER_GROUP,
    SERVER_REVIEW_PRIORITY,
    Essay,
    Project,
    ProposedTrack,
    ProposedTrackRate,
    ProposedTradingBayItem,
    ProposedTradingBayItemRate,
    RadioPlaylist,
    TradingBayFluidItem,
    TradingBaySolidItem,
)
from services.community.pending_votes_resolver import get_pending_votes_for_user
from services.community.playlist_matching import find_matching_playlists


def index(request):
    context = {
        "username": (
            request.user.username if request.user.is_authenticated else "stranger"
        ),
    }
    return render(request, "community/index.html", context)


# The rules agreement gates the whitelist application: accepting the
# rules on the rules page sets this session flag, and the entrance view
# checks it before showing the essay form. The flag is consumed when an
# essay is submitted, so every application is agreed once and only once.
RULES_AGREEMENT_SESSION_KEY = "gtnh_rules_agreed"


def rules(request):
    """Community rules — and the agreement gate in front of the whitelist
    application. A candidate must read the rules and accept them before
    the essay form opens: accepting stores the agreement in the session
    for the current application, refusing returns the candidate to the
    community page."""
    if request.method == "POST":
        if request.POST.get("action") == "accept":
            request.session[RULES_AGREEMENT_SESSION_KEY] = True
            return redirect("community:server_entrance")
        return redirect(f"{reverse('community:index')}?rules=denied")
    return render(
        request,
        "community/rules.html",
        {"agreed": bool(request.session.get(RULES_AGREEMENT_SESSION_KEY))},
    )


MEMBERS_PER_PAGE = 20


def _top_group(user):
    """The user's highest-priority group, resolved in Python from the
    prefetched groups so rendering never hits the database per row."""
    best = None
    for group in user.groups.all():
        metadata = getattr(group, "metadata", None)
        priority = metadata.priority if metadata is not None else 0
        if best is None or priority > best[1]:
            best = (group, priority)
    if best is None:
        return None
    group, priority = best
    metadata = getattr(group, "metadata", None)
    return {
        "name": group.name,
        "priority": priority,
        "is_decorated": bool(metadata is not None and metadata.priority > 0),
    }


def _tenure(user):
    """How long the user has been in the community, e.g. '2y 3mo 5d'."""
    days = (timezone.localdate() - timezone.localdate(user.registrered_at)).days
    years, days = divmod(days, 365)
    months, days = divmod(days, 30)
    parts = []
    if years:
        parts.append(f"{years}y")
    if months:
        parts.append(f"{months}mo")
    if days or not parts:
        parts.append(f"{days}d")
    return " ".join(parts)


def members(request):
    """Public roster of the community: every member from oldest to
    newest, searchable by name and filterable by special group."""
    query = request.GET.get("q", "").strip()
    group_name = request.GET.get("group", "").strip()

    users = CustomUser.objects.prefetch_related("groups__metadata")
    if query:
        users = users.filter(
            Q(username__icontains=query) | Q(display_name__icontains=query)
        )
    if group_name:
        users = users.filter(groups__name=group_name)
    users = users.order_by("registrered_at", "pk")

    paginator = Paginator(users, MEMBERS_PER_PAGE)
    try:
        page_obj = paginator.page(request.GET.get("page", 1))
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)

    rows = [
        {"user": user, "badge": _top_group(user), "tenure": _tenure(user)}
        for user in page_obj
    ]

    return render(
        request,
        "community/members.html",
        {
            "rows": rows,
            "page_obj": page_obj,
            "query": query,
            "group_options": Group.objects.filter(metadata__is_special=True).order_by(
                "-metadata__priority", "name"
            ),
            "current_group": group_name,
            # Preserved across pagination links so search/filter survive
            # page changes.
            "base_query": urlencode(
                {k: v for k, v in (("q", query), ("group", group_name)) if v}
            ),
        },
    )


def _is_server_player(user):
    return user.groups.filter(name=SERVER_PLAYER_GROUP).exists()


def server(request):
    """Landing page of the GTNH whitelist: describes the gate and shows
    the visitor's application status (under review / denied / member)
    together with the archive of all their essays, newest first."""
    context = {
        "is_server_player": False,
        "pending_essay": None,
        "last_essay": None,
        "essays": [],
    }
    if request.user.is_authenticated:
        context["is_server_player"] = _is_server_player(request.user)
        if context["is_server_player"]:
            # Accepted players get the mods archive link with installation
            # instructions; the template hides the block when the URL is
            # unset (empty MODS_FOLDER_URL in .env).
            context["mods_folder_url"] = settings.MODS_FOLDER_URL
        # select_related("review"): the archive renders each essay's
        # stored review (comment + stars) inline, so the reverse
        # OneToOne is prefetched instead of hit per row.
        essays = list(
            request.user.essays.select_related("review").order_by("-created_at", "-pk")
        )
        context["essays"] = essays
        context["pending_essay"] = next(
            (e for e in essays if e.status == Essay.Status.CREATED), None
        )
        context["last_essay"] = essays[0] if essays else None
    return render(request, "community/server.html", context)


@login_required
def server_entrance(request):
    """Whitelist application form. One application at a time; candidates
    who were denied may submit a new, more persuasive essay."""
    if _is_server_player(request.user):
        messages.info(
            request,
            _(
                "You are already an accepted member of the server — "
                "the gate is open for you."
            ),
        )
        return redirect("community:server")
    if request.user.essays.filter(status=Essay.Status.CREATED).exists():
        messages.info(
            request,
            _(
                "Your application is still under review. Wait for the verdict "
                "before submitting another essay."
            ),
        )
        return redirect("community:server")
    if not request.session.get(RULES_AGREEMENT_SESSION_KEY):
        messages.info(
            request,
            _(
                "Before the essay: read the community rules and accept them. "
                "The wardens expect agreement before words."
            ),
        )
        return redirect("community:rules")

    if request.method == "POST":
        form = EssayForm(request.POST)
        if form.is_valid():
            essay = form.save(commit=False)
            essay.user = request.user
            essay.save()
            # The agreement was given for this application only; the next
            # one starts with a fresh read of the rules.
            request.session.pop(RULES_AGREEMENT_SESSION_KEY, None)
            messages.success(
                request,
                _(
                    "Application received. The wardens will consider your essay; "
                    "the verdict arrives as a change of your role."
                ),
            )
            return redirect("community:server")
    else:
        form = EssayForm()
    return render(request, "community/server_entrance.html", {"form": form})


def _is_hangar_admin(user):
    """High-priority gate for the admin consoles: the user belongs to a
    group whose GroupMetadata.priority is at or above SERVER_REVIEW_PRIORITY
    (the hangar-admin tier). Shared by the essay-review warden console and
    the trading bay manager, so both open for exactly the same roles."""
    return user.groups.filter(metadata__priority__gte=SERVER_REVIEW_PRIORITY).exists()


@login_required
def server_review(request):
    """Warden console: every essay still waiting for a verdict. Access is
    gated on the GroupMetadata priority threshold (SERVER_REVIEW_PRIORITY);
    the menu link to this page is rendered for those roles only. The
    ACCEPT/REJECT buttons now live on the essay detail page
    (server_review_essay), which also records a review; this view keeps
    a compatibility POST path that flips the status without one — the
    post_save signal then grants the Server Player role either way.
    Handling the actual Minecraft whitelist is a separate task and is
    not done here."""
    if not _is_hangar_admin(request.user):
        raise PermissionDenied

    if request.method == "POST":
        action = request.POST.get("action")
        if action not in ("accept", "reject"):
            messages.error(request, _("Unknown review action."))
            return redirect("community:server_review")
        essay = Essay.objects.filter(
            pk=request.POST.get("essay_id"),
            status=Essay.Status.CREATED,
        ).first()
        if essay is None:
            messages.error(
                request,
                _(
                    "This essay is not pending anymore — it has already been "
                    "reviewed."
                ),
            )
            return redirect("community:server_review")
        essay.status = (
            Essay.Status.APPROVED if action == "accept" else Essay.Status.REJECTED
        )
        essay.save()
        if action == "accept":
            messages.success(
                request,
                _("Essay #%s accepted. The candidate joins the server.") % essay.pk,
            )
        else:
            messages.success(
                request,
                _("Essay #%s rejected. The candidate may try again.") % essay.pk,
            )
        return redirect("community:server_review")

    essays = (
        Essay.objects.filter(status=Essay.Status.CREATED)
        .select_related("user")
        .order_by("created_at", "pk")
    )
    # "review" is prefetched alongside "user": the archive entries
    # render the stored review (comment + stars) inline.
    reviewed_essays = (
        Essay.objects.exclude(status=Essay.Status.CREATED)
        .select_related("user", "review")
        .order_by("-created_at", "-pk")
    )
    return render(
        request,
        "community/server_review.html",
        {"essays": essays, "reviewed_essays": reviewed_essays},
    )


@login_required
def server_review_essay(request, essay_pk):
    """Warden's detail page for a single essay: the full essay text
    plus the review form — a comment, a 0-5 mark and the ACCEPT /
    REJECT verdict buttons that used to sit on the console itself.
    Judging saves the EssayReview (one per essay) in the same step;
    when a review already exists — e.g. left by an automatic reviewer
    — the form opens prefilled and the verdict updates that record
    instead of creating a second one. Essays that are already judged
    render read-only: the verdict banner plus the stored review, when
    there is one. Access uses the same hangar-admin gate as the
    console."""
    if not _is_hangar_admin(request.user):
        raise PermissionDenied
    essay = get_object_or_404(Essay.objects.select_related("user"), pk=essay_pk)
    review = getattr(essay, "review", None)

    form = None
    if request.method == "POST":
        if essay.status != Essay.Status.CREATED:
            messages.error(
                request,
                _(
                    "This essay is not pending anymore — it has already been "
                    "reviewed."
                ),
            )
            return redirect("community:server_review_essay", essay.pk)
        action = request.POST.get("action")
        if action not in ("accept", "reject"):
            messages.error(request, _("Unknown review action."))
            return redirect("community:server_review_essay", essay.pk)
        form = EssayReviewForm(request.POST, instance=review)
        if form.is_valid():
            review = form.save(commit=False)
            review.essay = essay
            review.save()
            essay.status = (
                Essay.Status.APPROVED if action == "accept" else Essay.Status.REJECTED
            )
            essay.save()
            if action == "accept":
                messages.success(
                    request,
                    _("Essay #%s accepted. The candidate joins the server.") % essay.pk,
                )
            else:
                messages.success(
                    request,
                    _("Essay #%s rejected. The candidate may try again.") % essay.pk,
                )
            return redirect("community:server_review")
    elif essay.status == Essay.Status.CREATED:
        form = EssayReviewForm(instance=review)

    # The star widget re-renders with the submitted mark when the form
    # comes back invalid; otherwise the existing review's mark (or 0).
    selected_mark = review.mark if review else 0
    if form is not None and form.is_bound:
        try:
            selected_mark = int(form["mark"].value)
        except (TypeError, ValueError):
            pass

    context = {
        "essay": essay,
        "review": review,
        "form": form,
        "star_choices": [5, 4, 3, 2, 1],
        "selected_mark": selected_mark,
    }
    if review is not None:
        context["review_stars"] = review.stars
    return render(request, "community/server_review_essay.html", context)


def review_badge(request):
    """Fragment endpoint for the count pill in the header menu: returns
    only the pending-essay badge markup (empty when nothing waits), so
    the persistent shell can refresh it after hx-boost navigation
    without a full reload. PendingEssaysMiddleware already resolves the
    count — zero for anonymous visitors and non-reviewers — so this
    view needs no gate of its own."""
    return render(request, "community/review_badge.html")


def pending_votes_badge(request):
    """Fragment endpoint for the count pills in the header vote menu:
    returns only the per-category badge markup (empty when the visitor
    has rated every open proposal), so the persistent shell can refresh
    it after hx-boost navigation — and after the music board's fetch
    votes — without a full reload. Anonymous visitors get the empty
    fragment: a guest cannot vote, so there is nothing to badge."""
    pending_votes = {"tracks": 0, "tradable": 0, "total": 0}
    if request.user.is_authenticated:
        pending_votes = get_pending_votes_for_user(request.user.pk)
    return render(
        request,
        "community/pending_votes_badge.html",
        {"pending_votes": pending_votes},
    )


# Price sortings offered by the trading bay console: exactly one price
# direction at a time (buy/sell, asc/desc); any other value — including
# none — falls back to insertion order.
TRADING_BAY_SORTS = {
    "buy_asc": "buy_price",
    "buy_desc": "-buy_price",
    "sell_asc": "sell_price",
    "sell_desc": "-sell_price",
}


def _trading_bay_inventory(request, include_disabled=False):
    """Per-column search and single-direction price sorting for the
    trading bay screens, shared by the admin console and the public
    browse page: every searchable column has its own GET parameter
    (solid_name/solid_mod/solid_item, fluid_name/fluid_fluid), empty
    ones are ignored and filled ones narrow the list further; the sort
    picks one price direction, anything else falls back to insertion
    order. include_disabled is for the admin console only: it reads
    through all_objects so disabled entries stay listed there and can
    be edited or re-enabled, while the public page keeps the
    enabled-only default manager."""
    solid_filters = {
        "name": request.GET.get("solid_name", "").strip(),
        "mod_id": request.GET.get("solid_mod", "").strip(),
        "item_name": request.GET.get("solid_item", "").strip(),
    }
    fluid_filters = {
        "name": request.GET.get("fluid_name", "").strip(),
        "fluid_name": request.GET.get("fluid_fluid", "").strip(),
    }
    solid_sort_key = request.GET.get("solid_sort", "")
    fluid_sort_key = request.GET.get("fluid_sort", "")

    solid_manager = (
        TradingBaySolidItem.all_objects
        if include_disabled
        else TradingBaySolidItem.objects
    )
    fluid_manager = (
        TradingBayFluidItem.all_objects
        if include_disabled
        else TradingBayFluidItem.objects
    )

    solid_items = solid_manager.all()
    for field, value in solid_filters.items():
        if value:
            solid_items = solid_items.filter(**{f"{field}__icontains": value})
    fluid_items = fluid_manager.all()
    for field, value in fluid_filters.items():
        if value:
            fluid_items = fluid_items.filter(**{f"{field}__icontains": value})

    return {
        "solid_items": solid_items.order_by(
            TRADING_BAY_SORTS.get(solid_sort_key, "pk")
        ),
        "fluid_items": fluid_items.order_by(
            TRADING_BAY_SORTS.get(fluid_sort_key, "pk")
        ),
        "solid_name": solid_filters["name"],
        "solid_mod": solid_filters["mod_id"],
        "solid_item": solid_filters["item_name"],
        "fluid_name": fluid_filters["name"],
        "fluid_fluid": fluid_filters["fluid_name"],
        "solid_sort": solid_sort_key,
        "fluid_sort": fluid_sort_key,
    }


@login_required
def trading_bay_admin(request):
    """Trading bay manager for hangar admins. It lists everything stored
    in the database — enabled entries and disabled ones alike, each with
    its status — and offers forms to add new entries (both kinds inherit
    from the abstract TradingBayItem). Disabled entries stay visible
    here precisely so they can be opened in the edit form and brought
    back online; the pricelist API and the public page keep hiding them.
    Access is gated on the same high-priority role as the essay-review
    console (GroupMetadata.priority >= SERVER_REVIEW_PRIORITY). Each
    inventory list is searched and sorted independently: every
    searchable column has its own GET parameter (solid_name/solid_mod/
    solid_item, fluid_name/fluid_fluid), empty ones are ignored and
    filled ones are combined; the sort picks a single price direction."""
    if not _is_hangar_admin(request.user):
        raise PermissionDenied

    solid_form = TradingBaySolidItemForm(prefix="solid")
    fluid_form = TradingBayFluidItemForm(prefix="fluid")

    if request.method == "POST":
        add_type = request.POST.get("add_type")
        if add_type == "solid":
            solid_form = TradingBaySolidItemForm(request.POST, prefix="solid")
            if solid_form.is_valid():
                item = solid_form.save()
                messages.success(
                    request,
                    _("Solid item added to the trading bay: %(name)s")
                    % {"name": item.name},
                )
                return redirect("community:trading_bay_admin")
        elif add_type == "fluid":
            fluid_form = TradingBayFluidItemForm(request.POST, prefix="fluid")
            if fluid_form.is_valid():
                item = fluid_form.save()
                messages.success(
                    request,
                    _("Fluid added to the trading bay: %(name)s") % {"name": item.name},
                )
                return redirect("community:trading_bay_admin")
        else:
            messages.error(request, _("Unknown item type."))

    # include_disabled: the console must also see the offline entries,
    # otherwise there would be no way to re-enable them from here.
    context = _trading_bay_inventory(request, include_disabled=True)
    context["solid_form"] = solid_form
    context["fluid_form"] = fluid_form
    return render(request, "community/trading_bay_admin.html", context)


# The trading bay kinds an edit URL can name: model plus form. The
# console links each inventory row to
# /community/trading-bay/admin/edit/<kind>/<pk>/.
TRADING_BAY_KINDS = {
    "solid": (TradingBaySolidItem, TradingBaySolidItemForm),
    "fluid": (TradingBayFluidItem, TradingBayFluidItemForm),
}


@login_required
def trading_bay_admin_edit(request, kind, item_pk):
    """Edit form for a single trading bay entry, opened from the EDIT
    link in the console inventory. Disabled entries are editable too —
    the inventory reads through all_objects — so the ENABLED checkbox
    on this form is the way to bring an offline entry back online (and
    to take an online one offline again). Access uses the same
    hangar-admin gate as the console itself."""
    if not _is_hangar_admin(request.user):
        raise PermissionDenied
    if kind not in TRADING_BAY_KINDS:
        raise Http404
    model, form_class = TRADING_BAY_KINDS[kind]
    item = get_object_or_404(model.all_objects, pk=item_pk)

    if request.method == "POST":
        form = form_class(request.POST, instance=item, prefix=kind)
        if form.is_valid():
            item = form.save()
            messages.success(
                request,
                _("Trading bay entry updated: %(name)s") % {"name": item.name},
            )
            return redirect("community:trading_bay_admin")
    else:
        form = form_class(instance=item, prefix=kind)

    return render(
        request,
        "community/trading_bay_admin_edit.html",
        {"item": item, "kind": kind, "form": form},
    )


def trading_bay(request):
    """Single menu entry point for the trading bay, open to everyone:
    hangar admins (the same high-priority tier that opens the
    essay-review console) are forwarded to the manager console with its
    add forms, everyone else — anonymous visitors included — lands on
    the browse-only pricelist page."""
    if request.user.is_authenticated and _is_hangar_admin(request.user):
        return trading_bay_admin(request)
    return render(
        request, "community/trading_bay.html", _trading_bay_inventory(request)
    )


# Board sorting for the trading bay proposal vote, mirroring the music
# board: the default read is newest-first; the rating sorts push
# unrated proposals to the bottom of both directions.
TRADING_BAY_VOTE_UNRATED_LAST = Case(
    When(rating_count=0, then=Value(1)), default=Value(0)
)
TRADING_BAY_VOTE_SORTS = {
    "rating_desc": [TRADING_BAY_VOTE_UNRATED_LAST, "-avg_rating"],
    "rating_asc": [TRADING_BAY_VOTE_UNRATED_LAST, "avg_rating"],
}


def trading_bay_votes(request):
    """Voting board for the next tradable object: the community
    proposes what should enter the trading bay — in their own words,
    with optional «id:meta» — and rates each other's proposals 0–5.
    Every open proposal is listed with its live rating aggregate; the
    logged-in visitor's own mark is carried for the star highlight,
    and a proposal locks itself out of voting for its own author.
    Decided proposals drop out of the voting section and stay below it
    as history. The SORT switch reorders the board like the music one;
    an unknown value falls back to the newest-first default."""
    sort_key = request.GET.get("sort", "").strip()
    if sort_key not in TRADING_BAY_VOTE_SORTS:
        sort_key = ""
    items = ProposedTradingBayItem.objects.select_related("user").annotate(
        avg_rating=Avg("rates__rate"), rating_count=Count("rates")
    )
    if sort_key:
        items = items.order_by(*TRADING_BAY_VOTE_SORTS[sort_key])
    else:
        items = items.order_by("-pk")
    # The visitor's own marks in one query, keyed by item id.
    own_rates = {}
    if request.user.is_authenticated:
        own_rates = dict(
            ProposedTradingBayItemRate.objects.filter(user=request.user).values_list(
                "item_id", "rate"
            )
        )
    item_list = [
        {
            "id": item.pk,
            "name": item.name,
            "item_ref": item.item_ref,
            "buy_price": item.buy_price,
            "sell_price": item.sell_price,
            "proposer": item.user.display_name or item.user.username,
            "created_at": item.created_at,
            "is_owner": bool(
                request.user.is_authenticated and item.user_id == request.user.pk
            ),
            "avg_rating": item.avg_rating,
            "rating_count": item.rating_count,
            "user_rate": own_rates.get(item.pk),
            "status": item.status,
        }
        for item in items
    ]
    # Open proposals on top, decided ones below as history — the split
    # happens here so the template only renders.
    pending_items = [
        entry
        for entry in item_list
        if entry["status"] == ProposedTradingBayItem.Status.PENDING
    ]
    closed_items = [
        entry
        for entry in item_list
        if entry["status"] != ProposedTradingBayItem.Status.PENDING
    ]
    return render(
        request,
        "community/trading_bay_votes.html",
        {
            "pending_items": pending_items,
            "closed_items": closed_items,
            "sort_key": sort_key,
        },
    )


@login_required
def trading_bay_propose(request):
    """Form for proposing the next tradable object: the proposer names
    it in their own words, optionally adds the «id:meta» technical
    identifier and sets the buy and sell prices — a zero price marks
    the object as not bought or not sold. A valid submission stores the
    ProposedTradingBayItem under the logged-in user and returns them to
    the voting board."""
    if request.method == "POST":
        form = ProposedTradingBayItemForm(request.POST)
        if form.is_valid():
            item = form.save(commit=False)
            item.user = request.user
            item.save()
            messages.success(
                request,
                _("Proposal received — the hangar will weigh it and vote."),
            )
            return redirect("community:trading_bay_votes")
    else:
        form = ProposedTradingBayItemForm()
    return render(request, "community/trading_bay_propose.html", {"form": form})


@login_required
def trading_bay_rate(request, item_pk):
    """Records or updates the visitor's 0–5 rating of a proposal, then
    sends them back to the board. The star widget on the board is a
    plain form (one auto-submitting radio per star), so hx-boost swaps
    the re-rendered board in without a full reload; the same row is
    updated on a repeat vote — last click wins. Only open proposals
    accept votes, and an author cannot rate their own proposal."""
    if request.method != "POST":
        return redirect("community:trading_bay_votes")
    item = get_object_or_404(ProposedTradingBayItem, pk=item_pk)
    if item.status != ProposedTradingBayItem.Status.PENDING:
        messages.error(
            request,
            _("This proposal is not open for votes anymore."),
        )
        return redirect("community:trading_bay_votes")
    if item.user_id == request.user.pk:
        messages.error(
            request,
            _("You cannot rate your own proposal."),
        )
        return redirect("community:trading_bay_votes")
    rate_obj = ProposedTradingBayItemRate.objects.filter(
        user=request.user, item=item
    ).first()
    form = ProposedTradingBayItemRateForm(request.POST, instance=rate_obj)
    if form.is_valid():
        rating = form.save(commit=False)
        rating.user = request.user
        rating.item = item
        rating.save()
        messages.success(request, _("Rating recorded."))
    else:
        messages.error(
            request,
            _("That rating is not valid — pick a mark from 0 to 5."),
        )
    return redirect("community:trading_bay_votes")


def projects_about(request):
    """Общая страница о проектах: краткая запись на каждый проект из
    базы и указание, где брать полные детали. Сами детали живут на
    отдельных страницах project_detail — их состав и шаблон заданы
    записью в базе."""
    return render(
        request,
        "community/projects_about.html",
        {"projects": Project.objects.order_by("pk")},
    )


def project_detail(request, project_code):
    """Детальная страница одного проекта. Шаблон выбирается из базы
    (поле template записи), поэтому каждый проект рисуется собственным
    досье; неизвестный код — честный 404."""
    project = get_object_or_404(Project, code=project_code)
    return render(request, project.template, {"project": project})


# Board sorting: the default read is newest-first; the rating sorts
# push unrated proposals to the bottom of both directions. Avg leaves
# unrated tracks NULL and backends disagree on where NULLs land in an
# ORDER BY, so the CASE flag says it explicitly instead.
MUSIC_VOTE_UNRATED_LAST = Case(When(rating_count=0, then=Value(1)), default=Value(0))
MUSIC_VOTE_SORTS = {
    "rating_desc": [MUSIC_VOTE_UNRATED_LAST, "-avg_rating"],
    "rating_asc": [MUSIC_VOTE_UNRATED_LAST, "avg_rating"],
}


def music_votes(request):
    """Music voting board: the hangar community proposes tracks for the
    radio player, listens to each other's suggestions and votes on
    them — highly rated proposals may be approved by an admin and
    added to the player. Every proposal is listed newest-first with its
    live rating aggregate; the logged-in visitor's own mark is carried
    for the star highlight, and the proposer's own track is flagged so
    the board locks it out of voting (rating yourself is not fair).
    The SORT switch reorders the board by the aggregate — best or worst
    rated first, with unrated proposals held at the bottom; any unknown
    value falls back to the newest-first default. Decided proposals
    (approved or rejected on the review page) drop out of the voting
    section and are shown below it as history; hangar admins get a
    REVIEW link on every card."""
    sort_key = request.GET.get("sort", "").strip()
    if sort_key not in MUSIC_VOTE_SORTS:
        sort_key = ""
    tracks = ProposedTrack.objects.select_related("user").annotate(
        avg_rating=Avg("rates__rate"), rating_count=Count("rates")
    )
    if sort_key:
        tracks = tracks.order_by(*MUSIC_VOTE_SORTS[sort_key])
    else:
        tracks = tracks.order_by("-pk")
    # The visitor's own marks in one query, keyed by track id.
    own_rates = {}
    if request.user.is_authenticated:
        own_rates = dict(
            ProposedTrackRate.objects.filter(user=request.user).values_list(
                "track_id", "rate"
            )
        )
    track_list = [
        {
            "id": track.pk,
            "name": track.name,
            "video_id": track.url,
            "playlist": track.playlist,
            "proposer": track.user.display_name or track.user.username,
            "is_owner": bool(
                request.user.is_authenticated and track.user_id == request.user.pk
            ),
            "avg_rating": track.avg_rating,
            "rating_count": track.rating_count,
            "user_rate": own_rates.get(track.pk),
            "status": track.status,
        }
        for track in tracks
    ]
    # The board splits into two sections: proposals still open for votes
    # on top, and the decided ones below as history — approved or
    # rejected, they never leave the page, they just stop collecting
    # marks. The split happens here so the template only renders.
    pending_tracks = [
        entry for entry in track_list if entry["status"] == ProposedTrack.Status.PENDING
    ]
    closed_tracks = [
        entry for entry in track_list if entry["status"] != ProposedTrack.Status.PENDING
    ]
    is_admin = request.user.is_authenticated and _is_hangar_admin(request.user)
    return render(
        request,
        "community/music_votes.html",
        {
            "pending_tracks": pending_tracks,
            "closed_tracks": closed_tracks,
            "is_admin": is_admin,
            "sort_key": sort_key,
        },
    )


@login_required
def music_propose(request):
    """Form for proposing a track to the hangar radio: the proposer
    names the track, points at its YouTube video (a full link or just
    the id) and tags a playlist. A valid submission stores the
    ProposedTrack under the logged-in user and returns them to the
    board; voting on the proposals themselves is a separate step."""
    if request.method == "POST":
        form = ProposedTrackForm(request.POST)
        if form.is_valid():
            track = form.save(commit=False)
            track.user = request.user
            track.save()
            messages.success(
                request,
                _("Proposal received — the hangar will listen and vote."),
            )
            return redirect("community:music_votes")
    else:
        form = ProposedTrackForm()
    return render(request, "community/music_propose.html", {"form": form})


@login_required
def music_track_review(request, track_pk):
    """Admin's detail page for a single proposed track, reached from
    the REVIEW link on the voting board (hangar-admin gate, the same
    tier as the essay console). It shows the proposal with its
    community rating plus the matcher's playlist suggestions — the
    matching is read-only: it never creates or links anything by
    itself. The admin then either approves — creating a real
    RadioTrack from the proposal, linked to an existing playlist, to
    a newly named one, or to no playlist at all — or rejects the
    proposal outright. Both decisions flip the ProposedTrack status
    (approved / rejected); the row itself is never deleted, it only
    leaves the voting section of the board. Decided proposals render
    read-only."""
    if not _is_hangar_admin(request.user):
        raise PermissionDenied
    track = get_object_or_404(ProposedTrack.objects.select_related("user"), pk=track_pk)
    aggregate = ProposedTrackRate.objects.filter(track=track).aggregate(
        avg_rating=Avg("rate"), rating_count=Count("id")
    )
    # Read-only suggestions: the matcher ranks every existing playlist
    # against the proposal's free-form playlist tag. Linking or
    # creating a playlist stays an explicit admin decision below.
    matches = find_matching_playlists(track.playlist, RadioPlaylist.objects.all())

    form = None
    if request.method == "POST":
        if track.status != ProposedTrack.Status.PENDING:
            messages.error(
                request,
                _(
                    "This proposal is not pending anymore — it has already "
                    "been decided."
                ),
            )
            return redirect("community:music_track_review", track.pk)
        action = request.POST.get("action")
        if action not in ("approve", "reject"):
            messages.error(request, _("Unknown review action."))
            return redirect("community:music_track_review", track.pk)
        if action == "reject":
            track.status = ProposedTrack.Status.REJECTED
            track.save()
            messages.success(
                request,
                _("Proposal #%s rejected. It stays on the board as history.")
                % track.pk,
            )
            return redirect("community:music_votes")
        form = RadioTrackProposalForm(request.POST, proposal=track, matches=matches)
        if form.is_valid():
            radio_track = form.save(commit=False)
            playlist = form.cleaned_data["playlist"]
            new_name = form.cleaned_data["new_playlist_name"]
            if new_name:
                # A filled-in name wins over the dropdown: an existing
                # playlist with the same name is reused, otherwise a
                # new one is created. Nothing is ever created without
                # this field being filled.
                playlist = RadioPlaylist.objects.filter(name__iexact=new_name).first()
                if playlist is None:
                    playlist = RadioPlaylist.objects.create(name=new_name)
            radio_track.playlist = playlist
            radio_track.save()
            track.status = ProposedTrack.Status.APPROVED
            track.save()
            messages.success(
                request,
                _("Proposal #%s approved — the track is on the airwaves.") % track.pk,
            )
            return redirect("community:music_votes")
    elif track.status == ProposedTrack.Status.PENDING:
        form = RadioTrackProposalForm(proposal=track, matches=matches)

    return render(
        request,
        "community/music_track_review.html",
        {
            "track": track,
            "form": form,
            "matches": matches,
            "avg_rating": aggregate["avg_rating"],
            "rating_count": aggregate["rating_count"],
        },
    )


def page_400(request, exception):
    return render(request, "400.html", {}, status=400)


def page_403(request, exception):
    return render(request, "403.html", {}, status=403)


def page_404(request, exception):
    return render(request, "404.html", {}, status=404)


def page_500(request):
    return render(request, "500.html", {}, status=500)


def page_503(request):
    return render(request, "503.html", {}, status=503)
