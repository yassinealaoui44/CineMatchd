from django.core.management.base import BaseCommand, CommandError

from src.artifacts.loader import load_recommender_artifacts
from src.artifacts.storage import ArtifactStorageError, get_r2_store


class Command(BaseCommand):
    help = "Validate the local catalog and publish it to an uninitialized private R2 bucket."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Validate locally without contacting R2 or PostgreSQL.")

    def handle(self, *args, **options):
        try:
            artifacts = load_recommender_artifacts(storage_backend="local")
            self.stdout.write(f"Valid local {artifacts.source}: {len(artifacts.movies)} movies.")
            if options["dry_run"]:
                self.stdout.write("Dry run: no R2 or database access; no files uploaded.")
                return
            snapshot_id = get_r2_store().publish(artifacts, expected_snapshot_id=None)
        except Exception as error:
            message = str(error) if isinstance(error, ArtifactStorageError) else type(error).__name__
            raise CommandError(f"Artifact upload refused/failed: {message}") from None
        self.stdout.write(self.style.SUCCESS(f"Published R2 CURRENT: {snapshot_id}"))
