"""Privacy-safe local regression benchmark for real Letterboxd ZIP exports.

The ZIP paths and movie histories are never printed or committed. TMDB is
replaced with deterministic represented metadata so this benchmark is isolated,
repeatable, and does not contact external services.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


ROOT = Path(os.getenv("CINEMATCHD_BENCHMARK_ROOT", Path(__file__).resolve().parents[1]))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from django.core.files.uploadedfile import SimpleUploadedFile

from imports.zip_upload import read_letterboxd_zip
from src.artifacts.loader import _load_local_artifacts
from src.importers.letterboxd import build_movie_key, import_letterboxd_user
from src.services.import_service import resolve_unmatched_movies


class IsolatedTMDB:
    def __init__(self, first_tmdb_id):
        self.first_tmdb_id = first_tmdb_id
        self.cache = {}
        self.calls = 0

    def resolve_and_fetch(self, title, year=None):
        self.calls += 1
        key = build_movie_key(title, year)
        if key not in self.cache:
            self.cache[key] = {
                "tmdb_id": self.first_tmdb_id + len(self.cache),
                "title": str(title),
                "year": year,
                "genres": ["Drama"],
                "keywords": [],
                "directors": [],
                "cast": [],
                "catalog_source": "benchmark",
            }
        return self.cache[key]


def run_export(path, label, artifacts):
    total_started = perf_counter()
    payload = path.read_bytes()
    upload = SimpleUploadedFile(path.name, payload, content_type="application/zip")
    zip_started = perf_counter()
    uploads = read_letterboxd_zip(upload)
    zip_seconds = perf_counter() - zip_started
    try:
        with TemporaryDirectory(prefix="cinematchd-real-export-") as directory, \
             TemporaryDirectory(prefix="cinematchd-real-snapshot-") as snapshots:
            for name, csv_upload in uploads.items():
                (Path(directory) / name).write_bytes(csv_upload.read())
            import_started = perf_counter()
            history, unmatched = import_letterboxd_user(directory, artifacts.movies)
            parse_match_seconds = perf_counter() - import_started
            existing_ids = artifacts.movies.get("tmdb_id")
            maximum_id = int(existing_ids.dropna().max()) if existing_ids is not None else 1_000_000
            client = IsolatedTMDB(maximum_id + 1)
            resolution_started = perf_counter()
            result = resolve_unmatched_movies(
                history, unmatched, artifacts, client, Path(snapshots),
            )
            resolution_seconds = perf_counter() - resolution_started
    finally:
        for csv_upload in uploads.values():
            csv_upload.close()
        upload.close()
    return {
        "label": label,
        "zip_open_and_validation_seconds": zip_seconds,
        "csv_normalization_and_matching_seconds": parse_match_seconds,
        "resolution_and_snapshot_seconds": resolution_seconds,
        "total_seconds": perf_counter() - total_started,
        "unique_interactions": len(result.user_history),
        "unmatched_before_resolution": len(unmatched),
        "expanded": len(result.expanded_movies),
        "unresolved": len(result.unresolved_movies),
        "tmdb_calls": client.calls,
        "snapshot_publications": 1 if len(result.expanded_movies) else 0,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exports", nargs="+", type=Path)
    parser.add_argument("--artifact-root", type=Path, default=ROOT / "Data" / "processed")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    artifacts = _load_local_artifacts(
        movies_path=args.artifact_root / "movies_expanded_features.pkl",
        metadata_matrix_path=args.artifact_root / "metadata_matrix_expanded.npz",
        contextual_matrix_path=args.artifact_root / "context_metadata_matrix_expanded.npz",
        feature_names_path=args.artifact_root / "metadata_feature_names_expanded.npy",
        vectorizer_path=args.artifact_root / "metadata_vectorizer_expanded.joblib",
        snapshot_root=Path("__no_active_benchmark_snapshot__"),
    )
    results = []
    for index, path in enumerate(args.exports, 1):
        result = run_export(path, f"export_{index}", artifacts)
        results.append(result)
        print(json.dumps(result, sort_keys=True), flush=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
