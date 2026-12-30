from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

from apps.accounts.forms import (
    CustomUserRegistrationForm,
    CustomUserLoginForm,
    LocalizedPasswordResetForm,
)
from apps.accounts.models import CustomUser
from hangar13.middleware import client_ip
from services.account.display_name import change_status


def _role_info(user):
    """Badge data for any user, in the same shape as the user_role
    context processor (which only resolves the logged-in request user)."""
    group = user.get_group
    if group is None:
        return None
    metadata = getattr(group, "metadata", None)
    return {
        "name": group.name,
        "is_decorated": metadata is not None and metadata.priority > 0,
        "priority": metadata.priority,
    }


def _render_user_page(request, profile_user):
    is_owner = request.user.is_authenticated and request.user.pk == profile_user.pk
    context = {
        "profile_user": profile_user,
        "profile_user_group": _role_info(profile_user),
        "is_owner": is_owner,
    }
    if is_owner:
        allowed, next_allowed, days = change_status(profile_user)
        context["display_name_change"] = {
            "allowed": allowed,
            "next_allowed": next_allowed,
            "cooldown_days": days,
        }
    return render(request, "accounts/user_page.html", context)


@login_required
def me(request):
    return _render_user_page(request, request.user)


def user(request, username):
    profile_user = (
        CustomUser.objects.filter(username__iexact=username).order_by("pk").first()
    )
    if profile_user is None:
        raise Http404
    return _render_user_page(request, profile_user)


def register_page(request):
    if request.user and request.user.is_authenticated:
        return redirect("community:index")
    if request.method == "POST":
        try:
            form = CustomUserRegistrationForm(
                request.POST, remote_ip=client_ip(request)
            )
            if form.is_valid():
                form = CustomUserRegistrationForm(
                    request.POST, remote_ip=client_ip(request)
                )
                user = form.save(commit=False)
                password = form.cleaned_data["password"]
                user.set_password(password)
                user.save()
                user = authenticate(request, username=user.username, password=password)
                if user is not None:
                    login(request, user)
                return redirect("community:index")
            else:
                submitted_data = form.data.copy()
                form = CustomUserRegistrationForm(
                    submitted_data, remote_ip=client_ip(request)
                )
                return render(request, "accounts/registration.html", {"form": form})
        except Exception:
            from logging import getLogger

            logger = getLogger("app_file")
            logger.error("REGISTRATION FORM ERRORS:")
            logger.error(form.errors.as_json())
            logger.error("NON FIELD ERRORS:", form.non_field_errors())
            logger.error(
                "TURNSTILE TOKEN:", bool(form.data.get("cf-turnstile-response"))
            )
            logger.error("REMOTE IP:", form.remote_ip)
            return render(request, "accounts/registration.html", {"form": form})
    else:
        form = CustomUserRegistrationForm()
        return render(request, "accounts/registration.html", {"form": form})


def login_page(request):
    if request.user and request.user.is_authenticated:
        return redirect("/community/")
    if request.method == "POST":
        print("post on login")
        form = CustomUserLoginForm(request.POST, remote_ip=client_ip(request))
        if form.is_valid():
            username = form.cleaned_data["username"]
            password = form.cleaned_data["password"]
            user_obj = (
                CustomUser.objects.filter(username__iexact=username)
                .order_by("pk")
                .first()
            )
            auth_username = user_obj.username if user_obj else username
            user = authenticate(request, username=auth_username, password=password)
            if user is not None:
                print("user found", user)
                login(request, user)
                raw_next = request.POST.get("next") or request.GET.get("next")
                if raw_next and url_has_allowed_host_and_scheme(
                    url=raw_next,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    next_url = raw_next
                else:
                    next_url = "/community/"
                return redirect(next_url)
            else:
                return render(request, "accounts/login.html", {"form": form})
        else:
            print("form is not valid")
            return render(request, "accounts/login.html", {"form": form})
    else:
        form = CustomUserLoginForm()
        return render(request, "accounts/login.html", {"form": form})


@login_required
def logout_page(request):
    logout(request)
    return redirect("/community/")


@login_required
def change_language(request):
    if request.method == "POST":
        lang = request.POST.get("language")
        if lang in dict(settings.LANGUAGES):
            # CustomUser.save() keeps preferred_language in sync with language
            request.user.language = lang
            request.user.save()
    next_url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = "/"
    return redirect(next_url)


@login_required
def change_display_name(request):
    """Change the visible (display) name. The cooldown between changes is
    determined by the user's group priority — see
    services.account.display_name."""
    if request.method != "POST":
        return redirect("my_user_page")

    name = request.POST.get("display_name", "").strip()
    allowed, next_allowed, days = change_status(request.user)

    if not allowed:
        messages.error(
            request,
            _(
                "Your rank does not allow changing the visible name yet. "
                "The next change is possible on %(date)s."
            )
            % {"date": timezone.localdate(next_allowed)},
        )
    elif not name:
        messages.error(request, _("The visible name cannot be empty."))
    elif len(name) > CustomUser._meta.get_field("display_name").max_length:
        messages.error(request, _("The visible name is too long."))
    elif (
        CustomUser.objects.filter(display_name__iexact=name)
        .exclude(pk=request.user.pk)
        .exists()
    ):
        messages.error(request, _("This visible name is already taken."))
    else:
        request.user.display_name = name
        request.user.display_name_changed_at = timezone.now()
        request.user.save()
        messages.success(request, _("The visible name has been updated."))

    return redirect("my_user_page")


# --- Password reset -------------------------------------------------------
# Built on Django's stock reset flow (one-time tokens, expiry, protection
# against email enumeration); only the look, the per-recipient language and
# the URLs are customized.


class PasswordResetView(auth_views.PasswordResetView):
    """Requests a reset link by email. The email goes out in the
    recipient's own language (see LocalizedPasswordResetForm)."""

    form_class = LocalizedPasswordResetForm
    template_name = "accounts/password_reset_form.html"
    email_template_name = "accounts/password_reset_email.txt"
    html_email_template_name = "accounts/password_reset_email.html"
    subject_template_name = "accounts/password_reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        # The Turnstile check inside the form uses the visitor's address
        # as an extra anti-bot signal for Cloudflare.
        kwargs["remote_ip"] = client_ip(self.request)
        return kwargs


class PasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("password_reset_complete")


class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"
