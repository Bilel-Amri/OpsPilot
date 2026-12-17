
from collections import Counter, defaultdict
import json

from pathlib import Path


# Project paths
PROJECT_ROOT = Path(__file__).resolve().parents[1]

INVENTORY_PATH = (
    PROJECT_ROOT
    / "docs"
    / "corpus"
    / "discovery"
    / "inventory.json"
)

SCOPE_PATH = (
    PROJECT_ROOT
    / "docs"
    / "corpus"
    / "source-scope.json"
)


def load_json(path: Path) -> dict:
    """Load a JSON file and return its Python dictionary."""

    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    with path.open(encoding="utf-8") as file:
        return json.load(file)


def get_top_level_section(source_path: str, content_root: str) -> str:
    """Get the first directory under the documentation root."""

    relative_path = source_path[len(content_root):]
    parts = relative_path.split("/")

    if len(parts) == 1:
        return "(root)"

    return parts[0]


def print_version_differences(documents: list) -> None:
    """Compare source paths between Kubernetes versions."""

    paths_by_version = defaultdict(set)

    for document in documents:
        version = document["kubernetes_version"]
        paths_by_version[version].add(document["source_path"])

    if "1.36" not in paths_by_version or "1.37" not in paths_by_version:
        print("\nCannot compare versions: expected versions are missing.")
        return

    version_136 = paths_by_version["1.36"]
    version_137 = paths_by_version["1.37"]

    common = version_136 & version_137
    only_136 = version_136 - version_137
    only_137 = version_137 - version_136

    print("\n--- VERSION COMPARISON ---")
    print(f"Paths in both versions: {len(common)}")
    print(f"Only in v1.36: {len(only_136)}")
    print(f"Only in v1.37: {len(only_137)}")

    print("\nExamples only in v1.36:")
    for path in sorted(only_136)[:10]:
        print(f"  {path}")

    print("\nExamples only in v1.37:")
    for path in sorted(only_137)[:10]:
        print(f"  {path}")


def main() -> None:
    """Inspect the discovered documentation inventory."""

    inventory = load_json(INVENTORY_PATH)
    scope = load_json(SCOPE_PATH)

    documents = inventory["documents"]

    content_root = scope["discovery"]["content_root"]
    unknown_domain = scope["unknown_domain"]

    unclassified = [
        document
        for document in documents
        if document["domain_ids"] == [unknown_domain]
    ]

    section_counts = Counter(
        get_top_level_section(
            document["source_path"],
            content_root
        )
        for document in unclassified
    )

    index_pages = [
        document
        for document in documents
        if document["source_path"].rsplit("/", 1)[-1] == "_index.md"
    ]

    estimated_bytes = sum(
        document.get("size_bytes") or 0
        for document in documents
    )

    print("--- INVENTORY OVERVIEW ---")
    print(f"Total documents: {len(documents)}")
    print(f"Unclassified documents: {len(unclassified)}")
    print(f"Index pages: {len(index_pages)}")
    print(f"Estimated total source size: {estimated_bytes / 1024 / 1024:.2f} MB")

    print("\n--- UNCLASSIFIED FILES BY DIRECTORY ---")

    for section, count in section_counts.most_common():
        print(f"{section}: {count}")

    print("\n--- EXAMPLES OF UNCLASSIFIED DOCUMENTS ---")

    for document in unclassified[:20]:
        print(f"{document['kubernetes_version']} | {document['source_path']}")

    print("\n--- EXAMPLES OF INDEX PAGES ---")

    for document in index_pages[:10]:
        print(f"{document['kubernetes_version']} | {document['source_path']}")

    print_version_differences(documents)


if __name__ == "__main__":
    main()
