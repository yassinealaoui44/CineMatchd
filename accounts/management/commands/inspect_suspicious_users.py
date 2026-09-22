from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count


class Command(BaseCommand):
    help = "Inspect explicitly selected synthetic-looking users without exposing credentials."

    def add_arguments(self, parser):
        parser.add_argument("--prefix", required=True, help="Exact username prefix to inspect.")
        parser.add_argument(
            "--delete",
            action="store_true",
            help="Delete the matching users with Django ORM cascades.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="With --delete, show what would be deleted without changing data.",
        )

    def handle(self, *args, **options):
        prefix = options["prefix"]
        if len(prefix) < 3:
            raise CommandError("--prefix must contain at least three characters.")

        User = get_user_model()
        users = list(
            User.objects.filter(username__startswith=prefix)
            .annotate(
                import_job_count=Count("import_jobs", distinct=True),
                user_movie_count=Count("movie_interactions", distinct=True),
            )
            .order_by("date_joined", "username")
        )

        self.stdout.write("username\tdate_joined\tlast_login\timport_jobs\tuser_movies")
        for user in users:
            self.stdout.write(
                f"{user.username!r}\t{user.date_joined.isoformat()}\t"
                f"{user.last_login.isoformat() if user.last_login else '-'}\t"
                f"{user.import_job_count}\t{user.user_movie_count}"
            )
        self.stdout.write(f"Matched users: {len(users)}")

        if not options["delete"]:
            self.stdout.write("Inspection only; no users were deleted.")
            return
        if options["dry_run"]:
            self.stdout.write("DRY RUN: no users were deleted.")
            return

        user_ids = [user.pk for user in users]
        with transaction.atomic():
            deleted_users = User.objects.filter(pk__in=user_ids).count()
            User.objects.filter(pk__in=user_ids).delete()
        self.stdout.write(self.style.WARNING(f"Deleted users: {deleted_users}"))
