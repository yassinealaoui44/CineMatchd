from imports.access import user_has_completed_import


def v1_state(request):
    return {
        "v1_ready": user_has_completed_import(request.user),
    }
