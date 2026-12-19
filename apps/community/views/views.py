from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db.models import Q
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import CustomUser
from apps.community.forms import EssayForm
from apps.community.models import (
    SERVER_PLAYER_GROUP,
    SERVER_REVIEW_PRIORITY,
    Essay,
    Project,
)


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
        essays = list(request.user.essays.order_by("-created_at", "-pk"))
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


def _can_review_essays(user):
    return user.groups.filter(metadata__priority__gte=SERVER_REVIEW_PRIORITY).exists()


@login_required
def server_review(request):
    """Warden console: every essay still waiting for a verdict. Access is
    gated on the GroupMetadata priority threshold (SERVER_REVIEW_PRIORITY);
    the menu link to this page is rendered for those roles only. Accepting
    flips the essay to APPROVED — the post_save signal then grants the
    Server Player role. Handling the actual Minecraft whitelist is a
    separate task and is not done here."""
    if not _can_review_essays(request.user):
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
    reviewed_essays = (
        Essay.objects.exclude(status=Essay.Status.CREATED)
        .select_related("user")
        .order_by("-created_at", "-pk")
    )
    return render(
        request,
        "community/server_review.html",
        {"essays": essays, "reviewed_essays": reviewed_essays},
    )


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
