
import hashlib
import json
import re

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse


PROJECT_ROOT = Path(__file__).resolve().parents[2]

MANIFEST_PATH = (
    PROJECT_ROOT / "docs" / "corpus" / "manifest.json"
)

EXPECTED_VERSIONS = {"1.36", "1.37"}

REQUIRED_FIELDS = {
    "document_id",
    "title",
    "topic",
    "kubernetes_version",
    "language",
    "format",
    "source_repository",
    "source_ref",
    "source_path",
    "source_url",
    "local_path",
    "license",
    "license_url",
    "retrieved_at_utc",
    "sha256",
}


def load_manifest():
    with MANIFEST_PATH.open(encoding="utf-8") as file:
        return json.load(file)


def test_manifest_is_valid_json():
    manifest = load_manifest()

    assert isinstance(manifest, dict)
    assert manifest["corpus_id"] == "opspilot-kubernetes-docs"
    assert manifest["manifest_version"] == 1
    assert isinstance(manifest["documents"], list)


def test_documents_have_required_fields():
    manifest = load_manifest()

    for document in manifest["documents"]:
        missing = REQUIRED_FIELDS - document.keys()

        assert not missing, (
            f"{document.get('document_id')}: "
            f"missing fields {missing}"
        )


def test_document_ids_are_unique():
    documents = load_manifest()["documents"]

    document_ids = [
        document["document_id"]
        for document in documents
    ]

    assert len(document_ids) == len(set(document_ids))


def test_only_expected_kubernetes_versions_are_present():
    documents = load_manifest()["documents"]

    versions = {
        document["kubernetes_version"]
        for document in documents
    }

    assert versions <= EXPECTED_VERSIONS
    assert versions == EXPECTED_VERSIONS


def test_source_urls_match_official_versioned_repository():
    documents = load_manifest()["documents"]

    for document in documents:
        version = document["kubernetes_version"]
        source_ref = document["source_ref"]

        parsed = urlparse(document["source_url"])

        assert parsed.scheme == "https"
        assert parsed.hostname == "raw.githubusercontent.com"

        assert document["source_repository"] == "kubernetes/website"

        assert source_ref == f"snapshot-initial-v{version}"

        expected_path = (
            f"/kubernetes/website/"
            f"{source_ref}/"
            f"{document['source_path']}"
        )

        assert parsed.path == expected_path


def test_each_topic_has_both_versions():
    documents = load_manifest()["documents"]

    topics = defaultdict(set)

    for document in documents:
        topics[document["topic"]].add(
            document["kubernetes_version"]
        )

    assert topics, "The corpus must not be empty."

    for topic, versions in topics.items():
        assert versions == EXPECTED_VERSIONS, (
            f"{topic} does not contain both versions: {versions}"
        )


def test_document_paths_are_inside_the_corpus():
    documents = load_manifest()["documents"]

    for document in documents:
        local_path = Path(document["local_path"])

        assert not local_path.is_absolute()
        assert ".." not in local_path.parts
        assert local_path.suffix.lower() == ".md"

        expected_parent = (
            Path("docs")
            / "corpus"
            / "raw"
            / "kubernetes"
            / f"v{document['kubernetes_version']}"
        )

        assert local_path.parent == expected_parent


def test_downloaded_files_exist_and_are_valid_markdown():
    documents = load_manifest()["documents"]

    for document in documents:
        path = PROJECT_ROOT / document["local_path"]

        assert path.is_file(), f"Missing file: {path}"
        assert path.stat().st_size > 0

        content = path.read_bytes()

        # The official Markdown source must be valid UTF-8.
        text = content.decode("utf-8")

        # Kubernetes documentation normally begins with YAML front matter.
        assert text.lstrip().startswith("---")


def test_sha256_hash_matches_downloaded_file():
    documents = load_manifest()["documents"]

    for document in documents:
        path = PROJECT_ROOT / document["local_path"]
        content = path.read_bytes()

        actual_hash = hashlib.sha256(content).hexdigest()

        expected_hash = document["sha256"]

        assert expected_hash is not None
        assert re.fullmatch(r"[0-9a-f]{64}", expected_hash)
        assert actual_hash == expected_hash


def test_retrieval_timestamp_is_valid():
    documents = load_manifest()["documents"]

    for document in documents:
        timestamp = document["retrieved_at_utc"]

        assert timestamp is not None

        parsed = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )

        assert parsed.tzinfo is not None
        assert parsed.utcoffset().total_seconds() == 0
