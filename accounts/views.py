from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from core.security import (
    consume_rate_limit,
    get_client_ip,
    log_security_event,
    rate_limit_response,
    release_rate_limit,
)
from imports.models import ImportJob

from .forms import RegistrationForm
from .models import Profile
from .turnstile import verify_turnstile


def _registration_context(form, *, security_error=""):
    return {
        "form": form,
        "security_error": security_error,
        "turnstile_enabled": settings.TURNSTILE_ENABLED,
        "turnstile_site_key": settings.TURNSTILE_SITE_KEY,
    }


def _render_registration(request, form, *, status=200, security_error=""):
    return render(
        request,
        "accounts/register.html",
        _registration_context(form, security_error=security_error),
        status=status,
    )


def register(request):
    if request.user.is_authenticated:
        return redirect("core:home")

    form = RegistrationForm(request.POST or None)
    if request.method == "POST":
        client_ip = get_client_ip(request)
        for scope, limit, window, reason in (
            (
                "registration-ip",
                settings.REGISTRATION_RATE_LIMIT,
                settings.REGISTRATION_RATE_WINDOW_SECONDS,
                "short_window",
            ),
            (
                "registration-ip-burst",
                settings.REGISTRATION_BURST_RATE_LIMIT,
                settings.REGISTRATION_BURST_WINDOW_SECONDS,
                "broad_window",
            ),
        ):
            decision = consume_rate_limit(
                scope=scope,
                identity=client_ip,
                limit=limit,
                window_seconds=window,
            )
            if not decision.allowed:
                return rate_limit_response(
                    request,
                    endpoint="register",
                    message="Too many signup attempts. Please try again in a few minutes.",
                    retry_after=decision.retry_after,
                    reason=reason,
                )

        if request.POST.get("contact_fax", "").strip():
            log_security_event(
                request,
                endpoint="register",
                event_type="bot_rejected",
                status=400,
                reason="honeypot",
            )
            return _render_registration(
                request,
                form,
                status=400,
                security_error="We couldn't verify this signup. Please try again.",
            )

        if settings.TURNSTILE_ENABLED:
            verification = verify_turnstile(
                request.POST.get("cf-turnstile-response", ""),
                remote_ip=client_ip,
                expected_hostname=request.get_host().split(":", 1)[0],
            )
            if not verification.success:
                status = 503 if verification.unavailable else 400
                message = (
                    "Verification is temporarily unavailable. Please try again shortly."
                    if verification.unavailable
                    else "Please complete the verification and try again."
                )
                log_security_event(
                    request,
                    endpoint="register",
                    event_type="bot_rejected",
                    status=status,
                    reason=verification.reason,
                )
                return _render_registration(
                    request,
                    form,
                    status=status,
                    security_error=message,
                )

        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect("core:home")

    return _render_registration(request, form)


class AbuseProtectedLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        client_ip = get_client_ip(request)
        identity = request.POST.get("username", "").strip().casefold()[:254] or "<blank>"
        reservations = []
        for scope, key, limit, reason in (
            ("login-ip", client_ip, settings.LOGIN_RATE_LIMIT, "ip_failures"),
            (
                "login-identity-ip",
                f"{client_ip}:{identity}",
                settings.LOGIN_IDENTITY_RATE_LIMIT,
                "identity_ip_failures",
            ),
        ):
            decision = consume_rate_limit(
                scope=scope,
                identity=key,
                limit=limit,
                window_seconds=settings.LOGIN_RATE_WINDOW_SECONDS,
            )
            reservations.append(decision)
            if not decision.allowed:
                return rate_limit_response(
                    request,
                    endpoint="login",
                    message="Too many login attempts. Please try again in a few minutes.",
                    retry_after=decision.retry_after,
                    reason=reason,
                )

        response = super().post(request, *args, **kwargs)
        if request.user.is_authenticated:
            for decision in reservations:
                release_rate_limit(decision)
        return response


@login_required
def profile(request):
    profile_record, _ = Profile.objects.get_or_create(user=request.user)
    latest_import = ImportJob.objects.filter(user=request.user).first()

    return render(
        request,
        "accounts/profile.html",
        {
            "profile_record": profile_record,
            "latest_import": latest_import,
        },
    )
