from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from core.security import consume_rate_limit, rate_limit_response

from .access import user_has_completed_import
from .forms import LetterboxdImportForm
from .models import ImportJob
from .services import ImportProcessingError, run_letterboxd_import
from .zip_upload import MAX_ZIP_BYTES


@login_required
def index(request):
    if request.method == "POST":
        decision = consume_rate_limit(
            scope="letterboxd-import-user",
            identity=str(request.user.pk),
            limit=settings.IMPORT_RATE_LIMIT,
            window_seconds=settings.IMPORT_RATE_WINDOW_SECONDS,
        )
        if not decision.allowed:
            return rate_limit_response(
                request,
                endpoint="import",
                message="Too many import attempts. Please wait a few minutes before trying again.",
                retry_after=decision.retry_after,
                reason="user_window",
            )

    form = (
        LetterboxdImportForm(request.POST, request.FILES)
        if request.method == "POST"
        else LetterboxdImportForm()
    )
    import_error = ""

    if request.method == "POST" and form.is_valid():
        try:
            result = run_letterboxd_import(
                request.user,
                form.uploads_by_filename(),
            )
        except ImportProcessingError as error:
            import_error = str(error)
        else:
            messages.success(
                request,
                f"Import complete — {result.job.total_processed} movies processed.",
            )
            return redirect("core:home")
        finally:
            form.close_uploads()

    latest_job = ImportJob.objects.filter(user=request.user).first()

    return render(
        request,
        "imports/import.html",
        {
            "form": form,
            "import_error": import_error,
            "is_reimport": user_has_completed_import(request.user),
            "latest_job": latest_job,
            "zip_max_bytes": MAX_ZIP_BYTES,
        },
    )
