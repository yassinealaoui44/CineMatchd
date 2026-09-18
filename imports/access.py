from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ObjectDoesNotExist
from django.shortcuts import redirect

from .models import ImportJob


def user_has_completed_import(user):
    """Return the server-side onboarding state for an authenticated user."""
    if not user.is_authenticated:
        return False

    try:
        profile = user.profile
    except ObjectDoesNotExist:
        profile = None
    if profile and profile.onboarding_completed_at is not None:
        return True

    return ImportJob.objects.filter(
        user=user,
        status=ImportJob.Status.COMPLETED,
    ).exists()


def completed_import_required(view_function):
    """Protect recommendation screens until Letterboxd import succeeds."""
    @wraps(view_function)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not user_has_completed_import(request.user):
            return redirect("imports:index")
        return view_function(request, *args, **kwargs)

    return wrapped
