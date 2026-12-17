"""Tests for deterministic OpsPilot document chunking."""

from __future__ import annotations

from scripts.chunk_corpus import chunk_document, estimate_tokens


def _document(blocks: list[dict], **metadata) -> dict:
    return {
        "document_id": "sample-doc",
        "title": "Sample Kubernetes Document",
        "kubernetes_version": "1.37",
        "source_url": "https://example.invalid/sample",
        "source_path": "content/en/docs/sample.md",
        "local_path": "docs/corpus/raw/kubernetes/v1.37/sample.md",
        "sha256": "abc123",
        "topic": "sample",
        "domain_ids": ["nodes-and-cluster"],
        "priority": "high",
        "content": {"headings": [], "blocks": blocks},
        **metadata,
    }


def test_paragraphs_are_grouped_with_heading_context_and_metadata() -> None:
    document = _document([
        {"type": "paragraph", "text": "First explanation.", "heading_path": ["Pod lifecycle"], "start_line": 10, "end_line": 10},
        {"type": "paragraph", "text": "Second explanation.", "heading_path": ["Pod lifecycle"], "start_line": 12, "end_line": 12},
    ])

    chunks = chunk_document(document)

    assert len(chunks) == 1
    assert chunks[0]["chunk_type"] == "text"
    assert "Section: Pod lifecycle" in chunks[0]["text"]
    assert "First explanation." in chunks[0]["text"]
    assert "Second explanation." in chunks[0]["text"]
    assert chunks[0]["start_line"] == 10
    assert chunks[0]["end_line"] == 12
    assert chunks[0]["kubernetes_version"] == "1.37"
    assert chunks[0]["source_url"] == "https://example.invalid/sample"


def test_code_blocks_are_kept_as_separate_code_chunks() -> None:
    document = _document([
        {"type": "paragraph", "text": "Check the container state.", "heading_path": ["Debugging"], "start_line": 5, "end_line": 5},
        {"type": "code_block", "text": "kubectl describe pod demo", "info": "shell", "language": "shell", "heading_path": ["Debugging"], "start_line": 7, "end_line": 9},
    ])

    chunks = chunk_document(document)

    assert [chunk["chunk_type"] for chunk in chunks] == ["text", "code"]
    assert "```shell" in chunks[1]["text"]
    assert "kubectl describe pod demo" in chunks[1]["text"]


def test_table_cells_are_reconstructed_into_rows_with_header() -> None:
    document = _document([
        {"type": "table_cell", "text": "Path", "heading_path": ["Certificates"], "start_line": 20, "end_line": 20},
        {"type": "table_cell", "text": "Default CN", "heading_path": ["Certificates"], "start_line": 20, "end_line": 20},
        {"type": "table_cell", "text": "Description", "heading_path": ["Certificates"], "start_line": 20, "end_line": 20},
        {"type": "table_cell", "text": "ca.crt,key", "heading_path": ["Certificates"], "start_line": 22, "end_line": 22},
        {"type": "table_cell", "text": "kubernetes-ca", "heading_path": ["Certificates"], "start_line": 22, "end_line": 22},
        {"type": "table_cell", "text": "Kubernetes general CA", "heading_path": ["Certificates"], "start_line": 22, "end_line": 22},
    ])

    chunks = chunk_document(document)

    assert len(chunks) == 1
    table = chunks[0]
    assert table["chunk_type"] == "table"
    assert "| Path | Default CN | Description |" in table["text"]
    assert "| ca.crt,key | kubernetes-ca | Kubernetes general CA |" in table["text"]
    assert table["start_line"] == 20
    assert table["end_line"] == 22
    assert table["table_header_line"] == 20
    assert table["table_row_start_lines"] == [22]


def test_html_comments_are_excluded_but_shortcode_content_is_kept() -> None:
    document = _document([
        {"type": "html_comment", "text": "<!-- overview -->", "heading_path": [], "start_line": 1, "end_line": 1},
        {"type": "hugo_shortcode", "text": '{{< feature-state state="stable" >}}', "heading_path": ["Feature"], "start_line": 4, "end_line": 4},
    ])

    chunks = chunk_document(document)

    assert len(chunks) == 1
    assert "overview" not in chunks[0]["text"]
    assert "feature-state" in chunks[0]["text"]


def test_new_heading_context_starts_a_new_chunk() -> None:
    document = _document([
        {"type": "paragraph", "text": "Pod explanation.", "heading_path": ["Pods"], "start_line": 2, "end_line": 2},
        {"type": "paragraph", "text": "Container explanation.", "heading_path": ["Containers"], "start_line": 8, "end_line": 8},
    ])

    chunks = chunk_document(document)

    assert len(chunks) == 2
    assert chunks[0]["heading_path"] == ["Pods"]
    assert chunks[1]["heading_path"] == ["Containers"]


def test_large_text_is_split_with_overlap_and_unique_ids() -> None:
    text = " ".join([f"word{i}" for i in range(500)])
    document = _document([
        {"type": "paragraph", "text": text, "heading_path": ["Long section"], "start_line": 10, "end_line": 40}
    ])

    chunks = chunk_document(document, max_tokens=100, overlap_tokens=20)

    assert len(chunks) > 1
    assert len({chunk["chunk_id"] for chunk in chunks}) == len(chunks)
    assert all(chunk["token_count_estimate"] <= 120 for chunk in chunks)


def test_estimator_is_explicitly_approximate() -> None:
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("") == 0
