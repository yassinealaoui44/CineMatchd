from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.http import JsonResponse

from imports.access import user_has_completed_import


def health(request):
    return JsonResponse({"status": "ok"})


@login_required
def home(request):
    if not user_has_completed_import(request.user):
        return redirect("imports:index")
    return render(request, "core/home.html")
