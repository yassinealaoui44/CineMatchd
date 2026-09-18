from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from imports.models import ImportJob

from .forms import RegistrationForm
from .models import Profile


def register(request):
    if request.user.is_authenticated:
        return redirect("core:home")

    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("core:home")

    return render(request, "accounts/register.html", {"form": form})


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
