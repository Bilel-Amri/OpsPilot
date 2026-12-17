
import copy
import sys

from collections import Counter
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from scripts import download_corpus


@pytest.fixture
def source_data():
    """Load the real inventory and source configuration."""

    return download_corpus.load_inputs()


def test_selects_expected_document_count(source_data):
    inventory, scope = source_data

    documents = download_corpus.select_documents(inventory, scope)

    assert len(documents) == 795


def test_selects_expected_documents_per_version(source_data):
    inventory, scope = source_data

    documents = download_corpus.select_documents(inventory, scope)

    counts = Counter(
        document["kubernetes_version"]
        for document in documents
    )

    assert counts == {
        "1.36": 392,
        "1.37": 403
    }


def test_all_four_source_groups_are_selected(source_data):
    inventory, scope = source_data

    documents = download_corpus.select_documents(inventory, scope)

    counts = Counter(
        document["source_group"]
        for document in documents
    )

    assert counts == {
        "core-concepts": 315,
        "operational-tasks": 390,
        "supplementary-tutorials": 58,
        "supplementary-setup": 32
    }


def test_navigation_pages_are_excluded(source_data):
    inventory, scope = source_data

    documents = download_corpus.select_documents(inventory, scope)

    assert all(
        Path(document["source_path"]).name != "_index.md"
        for document in documents
    )


def test_local_paths_preserve_version_and_folder_structure(source_data):
    inventory, scope = source_data

    documents = download_corpus.select_documents(inventory, scope)

    for document in documents:
        version = document["kubernetes_version"]

        relative_path = document["source_path"].removeprefix(
            "content/en/docs/"
        )

        expected_path = (
            f"docs/corpus/raw/kubernetes/v{version}/{relative_path}"
        )

        assert document["local_path"] == expected_path


def test_git_blob_sha_calculation():
    content = b"OpsPilot test document\n"

    expected = download_corpus.hashlib.sha1(
        b"blob " + str(len(content)).encode("ascii") + b"\0" + content
    ).hexdigest()

    assert download_corpus.calculate_git_blob_sha(content) == expected


def test_untrusted_source_url_is_rejected(source_data):
    inventory, scope = source_data

    modified_inventory = copy.deepcopy(inventory)

    target = next(
        document
        for document in modified_inventory["documents"]
        if document["source_path"].startswith(
            "content/en/docs/concepts/"
        )
        and not document["source_path"].endswith("/_index.md")
    )

    target["source_url"] = (
        "https://example.com/fake-kubernetes-document.md"
    )

    with pytest.raises(ValueError):
        download_corpus.select_documents(
            modified_inventory,
            scope
        )


def test_duplicate_document_id_is_rejected(source_data):
    inventory, scope = source_data

    modified_inventory = copy.deepcopy(inventory)

    target = next(
        document
        for document in modified_inventory["documents"]
        if document["source_path"].startswith(
            "content/en/docs/concepts/"
        )
        and not document["source_path"].endswith("/_index.md")
    )

    modified_inventory["documents"].append(copy.deepcopy(target))

    with pytest.raises(ValueError):
        download_corpus.select_documents(
            modified_inventory,
            scope
        )
