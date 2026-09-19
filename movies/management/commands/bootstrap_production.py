from django.core.management.base import BaseCommand, CommandError

from movies.catalog import CatalogConsistencyError, bootstrap_catalog
from src.artifacts.storage import ArtifactStorageError


class Command(BaseCommand):
    help = "Load and validate CURRENT; populate an empty database or verify existing alignment."

    def add_arguments(self, parser):
        parser.add_argument("--recover-append-only", action="store_true", help=(
            "After inspecting a failed publication, append only a missing suffix. "
            "Every existing row must match the artifact catalog."
        ))

    def handle(self, *args, **options):
        try:
            count = bootstrap_catalog(recover_append_only=options["recover_append_only"])
        except Exception as error:
            message = str(error) if isinstance(error, (CatalogConsistencyError, ArtifactStorageError)) else type(error).__name__
            raise CommandError(f"Production bootstrap failed: {message}") from None
        self.stdout.write(self.style.SUCCESS(f"Catalog verified: {count} movies."))
