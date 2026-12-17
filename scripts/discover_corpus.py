
from __future__ import annotations

import json
import sys

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


# ---------------------------------------------------------
# 1. Project paths and API configuration
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]

SCOPE_PATH = PROJECT_ROOT / "docs" / "corpus" / "source-scope.json"

OUTPUT_PATH = (
    PROJECT_ROOT
    / "docs"
    / "corpus"
    / "discovery"
    / "inventory.json"
)

GITHUB_API_BASE = "https://api.github.com"

USER_AGENT = "OpsPilot-Documentation-Discovery/1.0"


# ---------------------------------------------------------
# 2. Load and validate the source configuration
# ---------------------------------------------------------

def load_scope() -> dict:
    """Read and validate source-scope.json."""

    if not SCOPE_PATH.is_file():
        raise FileNotFoundError(
            f"Source scope not found: {SCOPE_PATH}"
        )

    with SCOPE_PATH.open(encoding="utf-8") as file:
        scope = json.load(file)

    if not isinstance(scope, dict):
        raise ValueError("Source scope must be a JSON object.")

    repository = scope.get("repository")
    versions = scope.get("versions")
    discovery = scope.get("discovery")
    domains = scope.get("knowledge_domains")

    if not isinstance(repository, dict):
        raise ValueError("Missing repository configuration.")

    if not repository.get("owner") or not repository.get("name"):
        raise ValueError("Repository owner and name are required.")

    if not isinstance(versions, list) or not versions:
        raise ValueError("At least one Kubernetes version is required.")

    if not isinstance(discovery, dict):
        raise ValueError("Missing discovery configuration.")

    if not isinstance(domains, list) or not domains:
        raise ValueError("At least one knowledge domain is required.")

    content_root = discovery.get("content_root")

    if not isinstance(content_root, str) or not content_root.endswith("/"):
        raise ValueError("content_root must be a non-empty directory path.")

    extensions = discovery.get("included_extensions")

    if not isinstance(extensions, list) or ".md" not in extensions:
        raise ValueError("The discovery configuration must include .md.")

    seen_versions = set()

    for version in versions:
        kubernetes_version = version.get("kubernetes_version")
        git_ref = version.get("git_ref")

        if not kubernetes_version or not git_ref:
            raise ValueError("Every version needs kubernetes_version and git_ref.")

        if kubernetes_version in seen_versions:
            raise ValueError(
                f"Duplicate Kubernetes version: {kubernetes_version}"
            )

        expected_ref = f"snapshot-initial-v{kubernetes_version}"

        if git_ref != expected_ref:
            raise ValueError(
                f"Unexpected Git reference for version {kubernetes_version}: "
                f"{git_ref}"
            )

        seen_versions.add(kubernetes_version)

    seen_domains = set()

    for domain in domains:
        domain_id = domain.get("domain_id")
        prefixes = domain.get("path_prefixes")

        if not domain_id or not isinstance(prefixes, list):
            raise ValueError("Invalid knowledge domain configuration.")

        if domain_id in seen_domains:
            raise ValueError(f"Duplicate domain ID: {domain_id}")

        seen_domains.add(domain_id)

        for prefix in prefixes:
            if not isinstance(prefix, str):
                raise ValueError(f"Invalid path prefix in {domain_id}.")

            if not prefix.startswith(content_root):
                raise ValueError(
                    f"Domain prefix is outside content_root: {prefix}"
                )

    return scope


# ---------------------------------------------------------
# 3. Retrieve repository file metadata from GitHub
# ---------------------------------------------------------

def fetch_repository_tree(owner: str, repository: str, git_ref: str) -> dict:
    """Get a recursive file listing without downloading file contents."""

    encoded_ref = quote(git_ref, safe="")

    url = (
        f"{GITHUB_API_BASE}/repos/{owner}/{repository}"
        f"/git/trees/{encoded_ref}?recursive=1"
    )

    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2026-03-10"
        }
    )

    try:
        with urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))

    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")

        raise RuntimeError(
            f"GitHub returned HTTP {error.code}: {details[:500]}"
        ) from error

    except URLError as error:
        raise RuntimeError(
            f"Could not connect to GitHub: {error.reason}"
        ) from error

    if not isinstance(result, dict):
        raise ValueError("GitHub returned an invalid API response.")

    if result.get("truncated") is True:
        raise RuntimeError(
            f"The GitHub tree for {git_ref} is truncated. "
            "No partial inventory will be saved."
        )

    if not isinstance(result.get("tree"), list):
        raise ValueError("GitHub response does not contain a valid tree.")

    if not result.get("sha"):
        raise ValueError("GitHub response does not contain the tree SHA.")

    return result


# ---------------------------------------------------------
# 4. Match discovered files with knowledge domains
# ---------------------------------------------------------

def find_matching_domains(source_path: str, scope: dict) -> list[str]:
    """Return all knowledge domains matching one source path."""

    matching_domains = []

    for domain in scope["knowledge_domains"]:
        for prefix in domain["path_prefixes"]:
            if source_path.startswith(prefix):
                matching_domains.append(domain["domain_id"])
                break

    if not matching_domains:
        return [scope.get("unknown_domain", "general-kubernetes")]

    return sorted(matching_domains)


# ---------------------------------------------------------
# 5. Apply source filters
# ---------------------------------------------------------

def is_included_markdown(source_path: str, scope: dict) -> bool:
    """Check whether a repository file belongs in our inventory."""

    discovery = scope["discovery"]

    content_root = discovery["content_root"]
    extensions = discovery["included_extensions"]
    excluded_prefixes = discovery.get("excluded_path_prefixes", [])
    excluded_names = discovery.get("excluded_file_names", [])

    if not source_path.startswith(content_root):
        return False

    if not any(source_path.lower().endswith(ext.lower()) for ext in extensions):
        return False

    filename = source_path.rsplit("/", 1)[-1]

    if filename in excluded_names:
        return False

    if any(source_path.startswith(prefix) for prefix in excluded_prefixes):
        return False

    return True


# ---------------------------------------------------------
# 6. Convert GitHub metadata into an inventory record
# ---------------------------------------------------------

def build_document_record(
    entry: dict,
    version: dict,
    scope: dict
) -> dict:
    """Create a structured inventory record for one Markdown document."""

    repository = scope["repository"]
    discovery = scope["discovery"]

    source_path = entry["path"]
    kubernetes_version = version["kubernetes_version"]
    git_ref = version["git_ref"]

    content_root = discovery["content_root"]
    relative_path = source_path[len(content_root):]

    relative_without_extension = relative_path[:-3]

    document_slug = relative_without_extension.replace("/", "-").casefold()

    document_id = (
        f"kubernetes-v{kubernetes_version}-{document_slug}"
    )

    source_url = (
        f"https://raw.githubusercontent.com/"
        f"{repository['owner']}/{repository['name']}/"
        f"{git_ref}/{quote(source_path, safe='/')}"
    )

    local_path = (
        f"docs/corpus/raw/kubernetes/v{kubernetes_version}/"
        f"{relative_path}"
    )

    return {
        "document_id": document_id,
        "topic": relative_without_extension.split("/")[-1],
        "domain_ids": find_matching_domains(source_path, scope),
        "kubernetes_version": kubernetes_version,
        "language": "en",
        "format": "markdown",
        "source_repository": (
            f"{repository['owner']}/{repository['name']}"
        ),
        "source_ref": git_ref,
        "source_path": source_path,
        "source_url": source_url,
        "local_path": local_path,
        "git_blob_sha": entry.get("sha"),
        "size_bytes": entry.get("size"),
        "retrieved_at_utc": None,
        "sha256": None
    }


# ---------------------------------------------------------
# 7. Build the complete inventory
# ---------------------------------------------------------

def build_inventory(scope: dict) -> dict:
    """Discover Markdown documents for all configured versions."""

    repository = scope["repository"]
    discovery = scope["discovery"]

    documents = []
    version_metadata = []

    for version in scope["versions"]:
        version_number = version["kubernetes_version"]
        git_ref = version["git_ref"]

        print(f"\nDiscovering Kubernetes v{version_number}...")
        print(f"Git reference: {git_ref}")

        tree_result = fetch_repository_tree(
            repository["owner"],
            repository["name"],
            git_ref
        )

        version_count = 0

        for entry in tree_result["tree"]:
            if entry.get("type") != "blob":
                continue

            # Do not include symlinks.
            if entry.get("mode") not in {"100644", "100755"}:
                continue

            source_path = entry.get("path", "")

            if not is_included_markdown(source_path, scope):
                continue

            if not entry.get("sha"):
                raise ValueError(
                    f"Missing Git blob SHA: {source_path}"
                )

            record = build_document_record(
                entry,
                version,
                scope
            )

            documents.append(record)
            version_count += 1

        version_metadata.append({
            "kubernetes_version": version_number,
            "git_ref": git_ref,
            "repository_tree_sha": tree_result["sha"],
            "discovered_documents": version_count
        })

        print(f"Markdown documents discovered: {version_count}")

    # Check that identifiers and local paths are unique.
    document_ids = [
        document["document_id"]
        for document in documents
    ]

    local_paths = [
        document["local_path"]
        for document in documents
    ]

    if len(document_ids) != len(set(document_ids)):
        raise ValueError("Duplicate document IDs discovered.")

    if len(local_paths) != len(set(local_paths)):
        raise ValueError("Duplicate local paths discovered.")

    # Generate summary statistics.
    by_version = dict(Counter(
        document["kubernetes_version"]
        for document in documents
    ))

    domain_counts = Counter()

    for document in documents:
        for domain_id in document["domain_ids"]:
            domain_counts[domain_id] += 1

    documents.sort(
        key=lambda item: (
            item["kubernetes_version"],
            item["source_path"]
        )
    )

    return {
        "inventory_version": 1,
        "repository": (
            f"{repository['owner']}/{repository['name']}"
        ),
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(timespec="seconds"),
        "source_scope": "docs/corpus/source-scope.json",
        "discovery": {
            "content_root": discovery["content_root"],
            "included_extensions": discovery["included_extensions"]
        },
        "versions": version_metadata,
        "summary": {
            "total_documents": len(documents),
            "by_version": by_version,
            "by_domain": dict(sorted(domain_counts.items()))
        },
        "documents": documents
    }


# ---------------------------------------------------------
# 8. Save the inventory safely
# ---------------------------------------------------------

def save_inventory(inventory: dict) -> None:
    """Write the inventory JSON using a temporary file."""

    OUTPUT_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary_path = OUTPUT_PATH.with_name(
        OUTPUT_PATH.name + ".tmp"
    )

    temporary_path.write_text(
        json.dumps(
            inventory,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    temporary_path.replace(OUTPUT_PATH)


# ---------------------------------------------------------
# 9. Program entry point
# ---------------------------------------------------------

def main() -> int:
    """Run discovery and display a compact summary."""

    try:
        scope = load_scope()

        print("Source configuration validated.")
        print(
            f"Repository: "
            f"{scope['repository']['owner']}/"
            f"{scope['repository']['name']}"
        )

        inventory = build_inventory(scope)

        save_inventory(inventory)

        print("\nDiscovery completed successfully.")
        print(
            f"Total documents: "
            f"{inventory['summary']['total_documents']}"
        )

        print("\nDocuments by Kubernetes version:")

        for version, count in inventory["summary"]["by_version"].items():
            print(f"  v{version}: {count}")

        print("\nDocuments by knowledge domain:")

        for domain, count in inventory["summary"]["by_domain"].items():
            print(f"  {domain}: {count}")

        print(
            "\nInventory saved to: "
            f"{OUTPUT_PATH.relative_to(PROJECT_ROOT)}"
        )

        print("\nNo Markdown document contents were downloaded.")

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
