"""R2 persistence around the existing filesystem snapshots and artifact loader.

Only trusted, private buckets may hold pickle/joblib artifacts. SHA-256 protects
integrity, not authenticity. CURRENT is the sole remote source of truth.
"""
from functools import lru_cache
from contextlib import nullcontext
import hashlib
import json
import logging
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import RLock

from botocore.exceptions import ClientError
import joblib
import numpy as np

logger = logging.getLogger(__name__)
SNAPSHOT_FILES = (
    "movies.pkl", "metadata_matrix.npz", "contextual_matrix.npz",
    "vectorizer.joblib", "feature_names.npy",
)


class ArtifactStorageError(RuntimeError):
    pass


def backend_name():
    name = os.getenv("ARTIFACT_STORAGE_BACKEND", "local").strip().lower()
    if name not in {"local", "r2"}:
        raise ArtifactStorageError("ARTIFACT_STORAGE_BACKEND must be local or r2.")
    return name


def validate_snapshot_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value):
        raise ArtifactStorageError("CURRENT contains an invalid snapshot ID.")
    return value


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_body(response):
    body = response["Body"]
    try:
        return body.read()
    finally:
        body.close()


class R2ArtifactStore:
    prefix = "catalog_snapshots"

    def __init__(self, client, bucket, cache_parent=None):
        self.client = client
        self.bucket = bucket
        if cache_parent:
            Path(cache_parent).mkdir(parents=True, exist_ok=True)
        self._directory = TemporaryDirectory(prefix="cinematchd-artifacts-", dir=cache_parent)
        self.cache = Path(self._directory.name)
        self._artifacts = None
        self._lock = RLock()

    def _key(self, suffix):
        return f"{self.prefix}/{suffix}"

    def current(self, *, allow_missing=False):
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self._key("CURRENT"))
            snapshot_id = validate_snapshot_id(_read_body(response).decode("utf-8").strip())
            return snapshot_id, response["ETag"]
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code in {"NoSuchKey", "404"}:
                if allow_missing:
                    return None, None
                raise ArtifactStorageError("R2 CURRENT is missing; upload initial artifacts first.") from None
            raise ArtifactStorageError("Cannot read R2 CURRENT; check bucket access and R2 credentials.") from None
        except ArtifactStorageError:
            raise
        except Exception:
            raise ArtifactStorageError("Cannot resolve R2 CURRENT; check connectivity and pointer format.") from None

    def _download(self, key, destination, expected_hash=None):
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        digest = hashlib.sha256()
        try:
            with destination.open("wb") as stream:
                while chunk := body.read(1024 * 1024):
                    stream.write(chunk)
                    digest.update(chunk)
        finally:
            body.close()
        if expected_hash and digest.hexdigest() != expected_hash:
            raise ArtifactStorageError(f"R2 snapshot checksum mismatch: {destination.name}.")

    def load(self):
        from src.artifacts.loader import _load_local_artifacts

        with self._lock:
            snapshot_id, _ = self.current()
            if self._artifacts is not None and self._artifacts.snapshot_id == snapshot_id:
                return self._artifacts
            # Only one in-memory snapshot is retained. A new process always reads R2.
            self._artifacts = None
            try:
                with TemporaryDirectory(dir=self.cache) as staging:
                    directory = Path(staging)
                    self._download(self._key(f"{snapshot_id}/manifest.json"), directory / "manifest.json")
                    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
                    if manifest.get("snapshot_id") != snapshot_id or set(manifest.get("files", {})) != set(SNAPSHOT_FILES):
                        raise ArtifactStorageError("R2 snapshot manifest is incomplete or has the wrong ID.")
                    for name in SNAPSHOT_FILES:
                        checksum = manifest["files"][name]
                        if not re.fullmatch(r"[a-f0-9]{64}", str(checksum)):
                            raise ArtifactStorageError("R2 manifest has an invalid checksum.")
                        self._download(self._key(f"{snapshot_id}/{name}"), directory / name, checksum)
                    artifacts = _load_local_artifacts(
                        movies_path=directory / "movies.pkl",
                        metadata_matrix_path=directory / "metadata_matrix.npz",
                        contextual_matrix_path=directory / "contextual_matrix.npz",
                        feature_names_path=directory / "feature_names.npy",
                        vectorizer_path=directory / "vectorizer.joblib",
                        snapshot_root=directory / "unused",
                    )
                    if (len(artifacts.movies) != manifest.get("movie_count") or
                            artifacts.metadata_matrix.shape[1] != manifest.get("feature_count")):
                        raise ArtifactStorageError("R2 manifest dimensions do not match the snapshot.")
                    artifacts.source = "r2"
                    artifacts.snapshot_id = snapshot_id
                    self._artifacts = artifacts
                    logger.info("Loaded R2 snapshot %s (%s movies)", snapshot_id, len(artifacts.movies))
                    return artifacts
            except ArtifactStorageError:
                raise
            except Exception as error:
                logger.error("R2 snapshot download/validation failed (%s)", type(error).__name__)
                raise ArtifactStorageError("R2 snapshot download/validation failed; check access and snapshot integrity.") from None

    def publish(self, artifacts, *, expected_snapshot_id, performance=None):
        """Write a new immutable bundle; verify every remote byte before CAS CURRENT."""
        from src.artifacts.store import save_catalog_snapshot
        from src.artifacts.loader import validate_runtime_artifacts

        current_id, etag = self.current(allow_missing=True)
        if current_id != expected_snapshot_id:
            raise ArtifactStorageError("R2 CURRENT changed or already exists; refusing to overwrite it.")
        try:
            validate_runtime_artifacts(artifacts)
            with TemporaryDirectory(dir=self.cache) as staging:
                root = Path(staging)
                snapshot_timer = (
                    performance.stage("artifact_snapshot_creation")
                    if performance else nullcontext()
                )
                with snapshot_timer:
                    snapshot_id = save_catalog_snapshot(
                        artifacts.movies, artifacts.metadata_matrix, artifacts.contextual_matrix,
                        feature_names=artifacts.feature_names, snapshot_root=root,
                    )
                    directory = root / snapshot_id
                    joblib.dump(artifacts.vectorizer, directory / "vectorizer.joblib")
                    np.save(directory / "feature_names.npy", artifacts.feature_names)
                    # Validate the serialized vectorizer and its feature order as well.
                    vectorizer = joblib.load(directory / "vectorizer.joblib")
                    names = np.load(directory / "feature_names.npy", allow_pickle=True)
                    if not np.array_equal(vectorizer.get_feature_names_out(), names):
                        raise ArtifactStorageError("Vectorizer vocabulary differs from feature-name order.")
                    manifest_path = directory / "manifest.json"
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    manifest["files"] = {name: file_digest(directory / name) for name in SNAPSHOT_FILES}
                    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
                publication_timer = (
                    performance.stage("r2_publication") if performance else nullcontext()
                )
                with publication_timer:
                    for name in (*SNAPSHOT_FILES, "manifest.json"):
                        key = self._key(f"{snapshot_id}/{name}")
                        with (directory / name).open("rb") as stream:
                            self.client.put_object(Bucket=self.bucket, Key=key, Body=stream, IfNoneMatch="*")
                        # Stream the remote object back: ETag alone is not a content hash.
                        self._download(key, root / "verify", file_digest(directory / name))
                    condition = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
                    self.client.put_object(
                        Bucket=self.bucket, Key=self._key("CURRENT"),
                        Body=snapshot_id.encode("utf-8"), ContentType="text/plain",
                        **condition,
                    )
                if performance:
                    performance.increment("snapshot_publications")
                self._artifacts = None
                logger.info("Published complete R2 snapshot %s", snapshot_id)
                return snapshot_id
        except Exception as error:
            # Do not roll back CURRENT: the request may have succeeded before a
            # connection timeout, and another reader may already have observed it.
            logger.error("R2 publication failed (%s); database must not advance", type(error).__name__)
            raise ArtifactStorageError(
                "R2 publication failed; no database rows were committed. "
                "Run bootstrap_production to verify CURRENT before retrying."
            ) from None


@lru_cache(maxsize=1)
def get_r2_store():
    import boto3
    from botocore.config import Config

    required = ("R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME")
    for name in required:
        if not os.getenv(name, "").strip():
            raise ArtifactStorageError(f"{name} is required for R2 artifact storage.")
    if not os.environ["R2_ENDPOINT_URL"].startswith("https://"):
        raise ArtifactStorageError("R2_ENDPOINT_URL must use HTTPS.")
    client = boto3.client(
        "s3", endpoint_url=os.environ["R2_ENDPOINT_URL"], region_name="auto",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        config=Config(
            signature_version="s3v4", connect_timeout=10, read_timeout=30,
            retries={"max_attempts": 2, "mode": "standard"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    return R2ArtifactStore(client, os.environ["R2_BUCKET_NAME"], os.getenv("ARTIFACT_CACHE_DIR"))
