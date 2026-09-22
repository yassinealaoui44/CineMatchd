"""Synthetic Letterboxd import benchmark with no live TMDB requests.

Run from the repository root with, for example::

    python benchmarks/benchmark_letterboxd_import.py --latency-ms 10

The benchmark intentionally uses a fixed vocabulary and mocked TMDB results so
before/after runs are comparable and cannot mutate production artifacts.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter, sleep
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.sparse import vstack as scipy_vstack
from sklearn.feature_extraction.text import TfidfVectorizer


ROOT = Path(os.getenv("CINEMATCHD_BENCHMARK_ROOT", Path(__file__).resolve().parents[1]))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.artifacts.loader import RecommenderArtifacts
from src.artifacts.store import save_catalog_snapshot as real_save_catalog_snapshot
from src.importers.letterboxd import match_interactions_to_catalog
from src.services.import_service import resolve_unmatched_movies


SCENARIOS = {
    "mostly_cataloged": 0.02,
    "moderate_unmatched": 0.20,
    "many_unmatched": 0.75,
}


@dataclass
class BenchmarkResult:
    movies: int
    scenario: str
    unmatched: int
    normalization_seconds: float
    catalog_matching_seconds: float
    tmdb_request_seconds: float
    feature_generation_seconds: float
    metadata_vectorization_seconds: float
    contextual_vectorization_seconds: float
    sparse_vstack_seconds: float
    snapshot_creation_seconds: float
    resolution_and_publication_seconds: float
    total_seconds: float
    tmdb_calls: int
    snapshot_publications: int
    sparse_vstack_calls: int


class MockTMDBClient:
    def __init__(self, latency_seconds: float):
        self.latency_seconds = latency_seconds
        self.calls = 0
        self.request_seconds = 0.0
        self._lock = Lock()

    def resolve_and_fetch(self, title, year=None):
        started = perf_counter()
        with self._lock:
            self.calls += 1
        if self.latency_seconds:
            sleep(self.latency_seconds)
        number = int(str(title).rsplit(" ", 1)[-1])
        result = {
            "tmdb_id": 1_000_000 + number,
            "title": str(title),
            "year": int(year) if year is not None else None,
            "genres": ["Drama"],
            "keywords": ["Family"],
            "directors": [],
            "cast": [],
            "catalog_source": "tmdb_dynamic",
        }
        with self._lock:
            self.request_seconds += perf_counter() - started
        return result


def build_artifacts(catalog_size: int) -> RecommenderArtifacts:
    vectorizer = TfidfVectorizer(
        tokenizer=str.split,
        preprocessor=None,
        token_pattern=None,
        lowercase=False,
    )
    seed_soups = [
        "genre_drama keyword_family",
        "genre_crime keyword_mafia",
    ]
    vectorizer.fit(seed_soups)
    soups = [seed_soups[index % len(seed_soups)] for index in range(catalog_size)]
    metadata = vectorizer.transform(soups).tocsr()
    movies = pd.DataFrame(
        {
            "catalog_index": np.arange(catalog_size),
            "tmdb_id": np.arange(1, catalog_size + 1),
            "title": [f"Catalog Film {index}" for index in range(catalog_size)],
            "year": [2000 + index % 20 for index in range(catalog_size)],
        }
    )
    return RecommenderArtifacts(
        movies=movies,
        metadata_matrix=metadata,
        contextual_matrix=metadata.copy(),
        vectorizer=vectorizer,
        feature_names=vectorizer.get_feature_names_out(),
        source="benchmark",
        snapshot_id=None,
    )


def build_interactions(movie_count: int, unmatched_fraction: float) -> pd.DataFrame:
    unmatched_count = round(movie_count * unmatched_fraction)
    existing_count = movie_count - unmatched_count
    rows = [
        {
            "movie_key": f"catalogfilm{index}_{2000 + index % 20}",
            "title": f"Catalog Film {index}",
            "year": 2000 + index % 20,
            "rating": 4.0,
            "has_rating": True,
            "watched": True,
            "in_watchlist": False,
        }
        for index in range(existing_count)
    ]
    rows.extend(
        {
            "movie_key": f"newfilm{index}_2024",
            "title": f"New Film {index}",
            "year": 2024,
            "rating": np.nan,
            "has_rating": False,
            "watched": True,
            "in_watchlist": False,
        }
        for index in range(unmatched_count)
    )
    return pd.DataFrame(rows)


def run_case(movie_count: int, scenario: str, latency_seconds: float) -> BenchmarkResult:
    unmatched_fraction = SCENARIOS[scenario]
    catalog_size = max(2_100, movie_count)
    artifacts = build_artifacts(catalog_size)
    interactions = build_interactions(movie_count, unmatched_fraction)
    client = MockTMDBClient(latency_seconds)
    counters = {
        "snapshot": 0, "vstack": 0, "normalization": 0.0,
        "feature_generation": 0.0, "metadata_vectorization": 0.0,
        "contextual_vectorization": 0.0, "vstack_seconds": 0.0,
        "snapshot_seconds": 0.0,
    }

    started = perf_counter()
    from src.importers import letterboxd as letterboxd_module
    original_key = letterboxd_module.build_movie_key

    def counting_key(*args, **kwargs):
        key_started = perf_counter()
        try:
            return original_key(*args, **kwargs)
        finally:
            counters["normalization"] += perf_counter() - key_started

    matched_started = perf_counter()
    with patch.object(letterboxd_module, "build_movie_key", side_effect=counting_key):
        user_history, unmatched = match_interactions_to_catalog(interactions, artifacts.movies)
    matching_seconds = perf_counter() - matched_started

    def counting_snapshot(*args, **kwargs):
        counters["snapshot"] += 1
        snapshot_started = perf_counter()
        try:
            return real_save_catalog_snapshot(*args, **kwargs)
        finally:
            counters["snapshot_seconds"] += perf_counter() - snapshot_started

    def counting_vstack(*args, **kwargs):
        counters["vstack"] += 1
        stack_started = perf_counter()
        try:
            return scipy_vstack(*args, **kwargs)
        finally:
            counters["vstack_seconds"] += perf_counter() - stack_started

    original_transform = artifacts.vectorizer.transform

    def counting_transform(*args, **kwargs):
        vector_started = perf_counter()
        try:
            return original_transform(*args, **kwargs)
        finally:
            counters["metadata_vectorization"] += perf_counter() - vector_started

    artifacts.vectorizer.transform = counting_transform

    import src.catalog.expansion as expansion_module
    import src.features.metadata as metadata_module
    soup_target = expansion_module if hasattr(expansion_module, "build_metadata_soup") else metadata_module
    original_soup = soup_target.build_metadata_soup

    def counting_soup(*args, **kwargs):
        feature_started = perf_counter()
        try:
            return original_soup(*args, **kwargs)
        finally:
            counters["feature_generation"] += perf_counter() - feature_started

    original_contextual = getattr(metadata_module, "build_contextual_vector", None)

    def counting_contextual(*args, **kwargs):
        contextual_started = perf_counter()
        try:
            return original_contextual(*args, **kwargs)
        finally:
            counters["contextual_vectorization"] += perf_counter() - contextual_started

    with TemporaryDirectory(prefix="cinematchd-benchmark-") as directory:
        resolution_started = perf_counter()
        with ExitStack() as stack:
            stack.enter_context(patch(
                "src.services.import_service.save_catalog_snapshot",
                side_effect=counting_snapshot,
            ))
            stack.enter_context(patch(
                "src.catalog.expansion.vstack", side_effect=counting_vstack,
            ))
            stack.enter_context(patch.object(
                soup_target, "build_metadata_soup", side_effect=counting_soup,
            ))
            if soup_target is expansion_module:
                # The pre-batch implementation resolves this name in metadata.py.
                stack.enter_context(patch.object(
                    metadata_module, "build_metadata_soup", side_effect=counting_soup,
                ))
            if original_contextual is not None:
                stack.enter_context(patch.object(
                    metadata_module, "build_contextual_vector",
                    side_effect=counting_contextual,
                ))
            result = resolve_unmatched_movies(
                user_history=user_history,
                unmatched_movies=unmatched,
                artifacts=artifacts,
                tmdb_client=client,
                snapshot_root=Path(directory),
            )
        resolution_seconds = perf_counter() - resolution_started

    assert len(result.user_history) == movie_count
    performance = getattr(result, "performance", None)
    stage_durations = performance.durations if performance else {}
    return BenchmarkResult(
        movies=movie_count,
        scenario=scenario,
        unmatched=len(unmatched),
        normalization_seconds=counters["normalization"],
        catalog_matching_seconds=max(matching_seconds - counters["normalization"], 0),
        tmdb_request_seconds=stage_durations.get("tmdb_requests", client.request_seconds),
        feature_generation_seconds=stage_durations.get(
            "feature_generation", counters["feature_generation"],
        ),
        metadata_vectorization_seconds=stage_durations.get(
            "metadata_vectorization", counters["metadata_vectorization"],
        ),
        contextual_vectorization_seconds=stage_durations.get(
            "contextual_vectorization", counters["contextual_vectorization"],
        ),
        sparse_vstack_seconds=stage_durations.get(
            "sparse_matrix_append", counters["vstack_seconds"],
        ),
        snapshot_creation_seconds=stage_durations.get(
            "artifact_snapshot_creation", counters["snapshot_seconds"],
        ),
        resolution_and_publication_seconds=resolution_seconds,
        total_seconds=perf_counter() - started,
        tmdb_calls=client.calls,
        snapshot_publications=counters["snapshot"],
        sparse_vstack_calls=counters["vstack"],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 500, 1000, 2000])
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=list(SCENARIOS))
    parser.add_argument("--latency-ms", type=float, default=10.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    results = []
    for size in args.sizes:
        for scenario in args.scenarios:
            result = run_case(size, scenario, args.latency_ms / 1000.0)
            results.append(asdict(result))
            print(json.dumps(results[-1], sort_keys=True), flush=True)

    payload = {
        "mock_tmdb_latency_ms": args.latency_ms,
        "results": results,
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
