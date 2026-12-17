
import hashlib
import json

from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import quote


PROJECT_ROOT = Path(__file__).resolve().parents[1]

MANIFEST_PATH = (
    PROJECT_ROOT / "docs" / "corpus" / "manifest.full.json"
)

EXPECTED_VERSIONS = {
    "1.36": 392,
    "1.37": 403
}

EXPECTED_GROUPS = {
    "core-concepts": 315,
    "operational-tasks": 390,
    "supplementary-tutorials": 58,
    "supplementary-setup": 32
}


def load_manifest():
    """Read the complete corpus manifest."""

    with MANIFEST_PATH.open(encoding="utf-8") as file:
        return json.load(file)


def calculate_sha256(content):
    """Calculate the SHA-256 fingerprint of a document."""

    return hashlib.sha256(content).hexdigest()


def calculate_git_blob_sha(content):
    """Calculate the Git blob identifier of the original file."""

    header = f"blob {len(content)}\0".encode("ascii")

    return hashlib.sha1(header + content).hexdigest()


def verify_document(document):
    """Verify one document and return any detected errors."""

    errors = []

    relative_path = Path(document["local_path"])

    if relative_path.is_absolute() or ".." in relative_path.parts:
        return ["Unsafe local path"]

    path = (PROJECT_ROOT / relative_path).resolve()

    try:
        path.relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        return ["Document is outside the project directory"]

    if not path.is_file():
        return ["File is missing"]

    content = path.read_bytes()

    if not content:
        return ["File is empty"]

    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        errors.append("Invalid UTF-8 content")

    if calculate_sha256(content) != document.get("sha256"):
        errors.append("SHA-256 mismatch")

    if calculate_git_blob_sha(content) != document.get("git_blob_sha"):
        errors.append("Git blob SHA mismatch")

    expected_size = document.get("size_bytes")

    if expected_size is not None and len(content) != expected_size:
        errors.append("File size mismatch")

    expected_url = (
        "https://raw.githubusercontent.com/kubernetes/website/"
        f"{document['source_ref']}/"
        f"{quote(document['source_path'], safe='/')}"
    )

    if document["source_url"] != expected_url:
        errors.append("Source URL mismatch")

    timestamp = document.get("retrieved_at_utc")

    try:
        parsed = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )

        if parsed.utcoffset().total_seconds() != 0:
            errors.append("Timestamp is not UTC")

    except (ValueError, AttributeError, TypeError):
        errors.append("Invalid retrieval timestamp")

    return errors


def main():
    """Verify the entire downloaded corpus."""

    manifest = load_manifest()
    documents = manifest["documents"]

    print("Verifying Kubernetes documentation corpus...")
    print(f"Manifest documents: {len(documents)}")

    ids = [doc["document_id"] for doc in documents]
    paths = [doc["local_path"] for doc in documents]

    if len(ids) != len(set(ids)):
        print("ERROR: Duplicate document IDs")
        return 1

    if len(paths) != len(set(paths)):
        print("ERROR: Duplicate local paths")
        return 1

    version_counts = Counter(
        doc["kubernetes_version"] for doc in documents
    )

    group_counts = Counter(
        doc["source_group"] for doc in documents
    )

    print("\nDocuments by version:", dict(version_counts))
    print("Documents by group:", dict(group_counts))

    if dict(version_counts) != EXPECTED_VERSIONS:
        print("ERROR: Unexpected version counts")
        return 1

    if dict(group_counts) != EXPECTED_GROUPS:
        print("ERROR: Unexpected source group counts")
        return 1

    errors = []
    total_bytes = 0

    for index, document in enumerate(documents, start=1):
        document_errors = verify_document(document)

        if document_errors:
            errors.append((document["document_id"], document_errors))

        else:
            path = PROJECT_ROOT / document["local_path"]
            total_bytes += path.stat().st_size

        if index % 100 == 0 or index == len(documents):
            print(f"Checked: {index}/{len(documents)}")

    print("\nVerification summary")
    print(f"Total documents: {len(documents)}")
    print(f"Successful documents: {len(documents) - len(errors)}")
    print(f"Failed documents: {len(errors)}")
    print(f"Total verified size: {total_bytes / 1024 / 1024:.2f} MB")

    if errors:
        print("\nFirst errors:")

        for document_id, problems in errors[:20]:
            print(document_id, ":", ", ".join(problems))

        return 1

    print("\nSUCCESS: All corpus documents passed verification.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
