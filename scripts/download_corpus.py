
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen


# ---------------------------------------------------------
# 1. Paths and acquisition configuration
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]

INVENTORY_PATH = (
    PROJECT_ROOT / "docs" / "corpus" / "discovery" / "inventory.json"
)

SCOPE_PATH = (
    PROJECT_ROOT / "docs" / "corpus" / "source-scope.json"
)

SELECTED_INVENTORY_PATH = (
    PROJECT_ROOT / "docs" / "corpus"
    / "discovery" / "selected-inventory.json"
)

MANIFEST_PATH = (
    PROJECT_ROOT / "docs" / "corpus" / "manifest.full.json"
)

# These are directory categories, not individual document URLs.
SOURCE_GROUPS = [
    {"group_id": "core-concepts", "folder": "concepts", "priority": "high"},
    {"group_id": "operational-tasks", "folder": "tasks", "priority": "high"},
    {"group_id": "supplementary-tutorials", "folder": "tutorials", "priority": "supplementary"},
    {"group_id": "supplementary-setup", "folder": "setup", "priority": "supplementary"},
]

EXCLUDED_FILE_NAMES = {"_index.md"}
ALLOWED_HOST = "raw.githubusercontent.com"
USER_AGENT = "OpsPilot-Kubernetes-Corpus/1.0"


# ---------------------------------------------------------
# 2. Read JSON configuration and inventory
# ---------------------------------------------------------

def load_json(path: Path) -> dict:
    """Read a JSON file and return its contents as a dictionary."""

    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def load_inputs() -> tuple[dict, dict]:
    """Load the discovered inventory and source configuration."""

    inventory = load_json(INVENTORY_PATH)
    scope = load_json(SCOPE_PATH)

    if not isinstance(inventory.get("documents"), list):
        raise ValueError("Inventory must contain a documents array.")

    if not isinstance(scope.get("versions"), list):
        raise ValueError("Source scope must contain a versions array.")

    return inventory, scope


# ---------------------------------------------------------
# 3. Select documents using directory categories
# ---------------------------------------------------------

def select_documents(inventory: dict, scope: dict) -> list[dict]:
    """Select Markdown documents from the four approved directories."""

    repository = scope["repository"]
    content_root = scope["discovery"]["content_root"]

    owner = repository["owner"]
    repo_name = repository["name"]

    version_refs = {
        version["kubernetes_version"]: version["git_ref"]
        for version in scope["versions"]
    }

    selected = []

    for source in inventory["documents"]:
        version = source.get("kubernetes_version")
        source_path = source.get("source_path", "")

        # Ignore versions not configured in source-scope.json.
        if version not in version_refs:
            continue

        # Ignore files outside the official English documentation root.
        if not source_path.startswith(content_root):
            continue

        filename = source_path.rsplit("/", 1)[-1]

        # Navigation files are not part of the main document corpus.
        if filename in EXCLUDED_FILE_NAMES:
            continue

        if not filename.lower().endswith(".md"):
            continue

        # Identify which approved source group contains the document.
        relative_path = source_path[len(content_root):]

        if not relative_path or ".." in PurePosixPath(relative_path).parts:
            raise ValueError(f"Unsafe source path: {source_path}")

        first_folder = relative_path.split("/", 1)[0]

        group = next(
            (
                item for item in SOURCE_GROUPS
                if item["folder"] == first_folder
            ),
            None
        )

        if group is None:
            continue

        expected_ref = version_refs[version]

        if source.get("source_ref") != expected_ref:
            raise ValueError(
                f"Wrong Git reference for {source_path}, version {version}."
            )

        # Build the only acceptable official raw source URL.
        expected_url = (
            f"https://{ALLOWED_HOST}/{owner}/{repo_name}/"
            f"{expected_ref}/{quote(source_path, safe='/')}"
        )

        if source.get("source_url") != expected_url:
            raise ValueError(
                f"Source URL does not match repository and version: "
                f"{source_path}"
            )

        parsed_url = urlparse(source["source_url"])

        if parsed_url.scheme != "https" or parsed_url.hostname != ALLOWED_HOST:
            raise ValueError(f"Untrusted source URL: {source['source_url']}")

        git_sha = source.get("git_blob_sha")

        if not isinstance(git_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", git_sha):
            raise ValueError(f"Invalid Git blob SHA for {source_path}")

        local_path = (
            f"docs/corpus/raw/kubernetes/v{version}/{relative_path}"
        )

        selected.append({
            "document_id": source["document_id"],
            "topic": source.get("topic"),
            "domain_ids": source.get("domain_ids", []),
            "source_group": group["group_id"],
            "priority": group["priority"],
            "kubernetes_version": version,
            "language": "en",
            "format": "markdown",
            "source_repository": f"{owner}/{repo_name}",
            "source_ref": expected_ref,
            "source_path": source_path,
            "source_url": source["source_url"],
            "local_path": local_path,
            "git_blob_sha": git_sha,
            "size_bytes": source.get("size_bytes"),
            "retrieved_at_utc": None,
            "sha256": None
        })

    # A document must never have two IDs or two destination paths.
    ids = [item["document_id"] for item in selected]
    paths = [item["local_path"] for item in selected]

    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate document IDs in selected corpus.")

    if len(paths) != len(set(paths)):
        raise ValueError("Duplicate local paths in selected corpus.")

    selected.sort(
        key=lambda item: (
            item["kubernetes_version"],
            item["source_path"]
        )
    )

    return selected


# ---------------------------------------------------------
# 4. Create and display the selected inventory
# ---------------------------------------------------------

def build_selection_summary(documents: list[dict]) -> dict:
    """Count selected documents by version and source group."""

    by_version = Counter(
        document["kubernetes_version"]
        for document in documents
    )

    by_group = Counter(
        document["source_group"]
        for document in documents
    )

    return {
        "total_documents": len(documents),
        "by_version": dict(sorted(by_version.items())),
        "by_source_group": dict(sorted(by_group.items()))
    }


# ---------------------------------------------------------
# 5. Calculate file hashes
# ---------------------------------------------------------

def calculate_sha256(content: bytes) -> str:
    """Calculate SHA-256 for the downloaded file bytes."""

    return hashlib.sha256(content).hexdigest()


def calculate_git_blob_sha(content: bytes) -> str:
    """Calculate Git's SHA-1 blob identifier for these file bytes."""

    header = f"blob {len(content)}\0".encode("ascii")

    return hashlib.sha1(header + content).hexdigest()


# ---------------------------------------------------------
# 6. Download and verify one document
# ---------------------------------------------------------

def fetch_content(url: str) -> bytes:
    """Download a document, retrying temporary network failures."""

    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/plain"
        }
    )

    for attempt in range(3):
        try:
            with urlopen(request, timeout=45) as response:
                content = response.read()

            if not content:
                raise ValueError(f"Empty document received from {url}")

            # Kubernetes Markdown source should be readable as UTF-8.
            content.decode("utf-8")

            return content

        except HTTPError as error:
            temporary_error = error.code == 429 or error.code >= 500

            if not temporary_error or attempt == 2:
                raise RuntimeError(
                    f"HTTP {error.code} while downloading {url}"
                ) from error

        except URLError as error:
            if attempt == 2:
                raise RuntimeError(
                    f"Network error while downloading {url}: {error.reason}"
                ) from error

        time.sleep(2 ** attempt)

    raise RuntimeError(f"Download failed after retries: {url}")


def save_bytes(destination: Path, content: bytes) -> None:
    """Save content through a temporary file to avoid partial files."""

    destination.parent.mkdir(parents=True, exist_ok=True)

    temporary_path = destination.with_name(destination.name + ".tmp")

    temporary_path.write_bytes(content)
    temporary_path.replace(destination)


def download_one(
    document: dict,
    force: bool = False
) -> tuple[dict, bool]:
    """Download or verify one document and return updated metadata."""

    destination = (PROJECT_ROOT / document["local_path"]).resolve()

    try:
        destination.relative_to(PROJECT_ROOT.resolve())
    except ValueError as error:
        raise ValueError(
            f"Destination is outside the project: {destination}"
        ) from error

    was_downloaded = False

    if destination.is_file() and not force:
        content = destination.read_bytes()
    else:
        content = fetch_content(document["source_url"])
        was_downloaded = True

    actual_git_sha = calculate_git_blob_sha(content)

    if actual_git_sha != document["git_blob_sha"]:
        raise ValueError(
            f"Git source verification failed: {document['source_path']}"
        )

    # Do not save unverified content.
    if was_downloaded:
        save_bytes(destination, content)

    updated = dict(document)
    updated["sha256"] = calculate_sha256(content)

    if not updated.get("retrieved_at_utc"):
        updated["retrieved_at_utc"] = datetime.now(
            timezone.utc
        ).isoformat(timespec="seconds")

    return updated, was_downloaded


# ---------------------------------------------------------
# 7. Save the full corpus manifest
# ---------------------------------------------------------

def save_manifest(documents: list[dict], scope: dict) -> None:
    """Save the manifest atomically."""

    manifest = {
        "corpus_id": "opspilot-kubernetes-docs",
        "manifest_version": 2,
        "source_repository": (
            f"{scope['repository']['owner']}/"
            f"{scope['repository']['name']}"
        ),
        "supported_versions": [
            version["kubernetes_version"]
            for version in scope["versions"]
        ],
        "document_count": len(documents),
        "documents": documents
    }

    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)

    temporary_path = MANIFEST_PATH.with_name(
        MANIFEST_PATH.name + ".tmp"
    )

    temporary_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8"
    )

    temporary_path.replace(MANIFEST_PATH)


def load_previous_metadata() -> dict:
    """Read previous download metadata to support safe resuming."""

    if not MANIFEST_PATH.is_file():
        return {}

    previous = load_json(MANIFEST_PATH)

    return {
        document["document_id"]: document
        for document in previous.get("documents", [])
    }


# ---------------------------------------------------------
# 8. Download the selected corpus
# ---------------------------------------------------------

def download_documents(
    documents: list[dict],
    scope: dict,
    force: bool = False
) -> None:
    """Download all selected documents and save progress in batches."""

    previous = load_previous_metadata()

    # Reuse timestamps only when the source and destination still match.
    for document in documents:
        old = previous.get(document["document_id"])

        if old and (
            old.get("git_blob_sha") == document["git_blob_sha"]
            and old.get("local_path") == document["local_path"]
        ):
            document["retrieved_at_utc"] = old.get("retrieved_at_utc")

    # Save the complete list first, so interrupted work can be resumed.
    save_manifest(documents, scope)

    downloaded_count = 0
    verified_existing_count = 0
    total = len(documents)

    for index, document in enumerate(documents, start=1):
        try:
            updated, was_downloaded = download_one(
                document,
                force=force
            )

        except Exception as error:
            save_manifest(documents, scope)

            raise RuntimeError(
                f"Failed at document {index}/{total}: "
                f"{document['source_path']}: {error}"
            ) from error

        documents[index - 1] = updated

        if was_downloaded:
            downloaded_count += 1
        else:
            verified_existing_count += 1

        # Save every 25 documents and at the end.
        if index % 25 == 0 or index == total:
            save_manifest(documents, scope)

            print(
                f"Progress: {index}/{total} | "
                f"Downloaded: {downloaded_count} | "
                f"Already verified: {verified_existing_count}"
            )

    print("\nCorpus acquisition completed.")
    print(f"New downloads: {downloaded_count}")
    print(f"Existing files verified: {verified_existing_count}")
    print(f"Manifest: {MANIFEST_PATH.relative_to(PROJECT_ROOT)}")


# ---------------------------------------------------------
# 9. Command-line entry point
# ---------------------------------------------------------

def main() -> int:
    """Select documents, preview them or download them."""

    parser = argparse.ArgumentParser(
        description="Acquire selected official Kubernetes Markdown files."
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the selection without downloading document contents."
    )

    parser.add_argument(
        "--limit",
        type=int,
        help="Download only the first N selected documents."
    )

    parser.add_argument(
        "--force",
        action="store_true",
        help="Download again even when a local file already exists."
    )

    args = parser.parse_args()

    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be a positive number.")

    try:
        inventory, scope = load_inputs()
        documents = select_documents(inventory, scope)

        # The selection report contains metadata, not Markdown contents.
        selected_inventory = {
            "summary": build_selection_summary(documents),
            "documents": documents
        }

        SELECTED_INVENTORY_PATH.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        SELECTED_INVENTORY_PATH.write_text(
            json.dumps(
                selected_inventory,
                indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )

        summary = selected_inventory["summary"]

        print("Selected corpus summary")
        print(f"Total documents: {summary['total_documents']}")

        print("\nBy Kubernetes version:")
        for version, count in summary["by_version"].items():
            print(f"  v{version}: {count}")

        print("\nBy source group:")
        for group, count in summary["by_source_group"].items():
            print(f"  {group}: {count}")

        print("\nFirst five selected documents:")
        for document in documents[:5]:
            print(f"  {document['local_path']}")

        print(
            "\nSelected inventory saved to: "
            f"{SELECTED_INVENTORY_PATH.relative_to(PROJECT_ROOT)}"
        )

        if args.dry_run:
            print("\nDry run completed. No Markdown files were downloaded.")
            return 0

        work_documents = documents

        if args.limit is not None:
            work_documents = documents[:args.limit]
            print(
                f"\nDownload limit enabled: "
                f"{len(work_documents)} of {len(documents)} documents."
            )

        download_documents(
            work_documents,
            scope,
            force=args.force
        )

        return 0

    except (
        OSError,
        ValueError,
        RuntimeError,
        json.JSONDecodeError
    ) as error:
        print(f"\nERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
