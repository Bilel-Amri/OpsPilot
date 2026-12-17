"""Focused tests for the deterministic Kubernetes Markdown parser."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.parse_corpus import (
    build_parsed_document,
    extract_front_matter,
    find_document_metadata,
    parse_markdown,
)


SAMPLE_MARKDOWN = '''---
title: Pod Lifecycle
content_type: concept
weight: 30
math: true
---

<!-- overview -->

This page describes the lifecycle of a Pod. A {{< glossary_tooltip term_id="node" >}} is important.

## Pod lifetime

The Pod has a lifecycle.

## Pods and fault recovery {#pod-fault-recovery}

{{% heading "whatsnext" %}}

```yaml
example: "{{< not_a_shortcode >}}"
```
'''


def test_extract_front_matter_returns_yaml_and_original_line_offset() -> None:
    front_matter, body, line_offset, line_range = extract_front_matter(SAMPLE_MARKDOWN)

    assert front_matter == {
        "title": "Pod Lifecycle",
        "content_type": "concept",
        "weight": 30,
        "math": True,
    }
    assert body.startswith("\n<!-- overview -->")
    assert line_offset == 6
    assert line_range == {"start_line": 1, "end_line": 6}


def test_text_without_front_matter_is_left_unchanged() -> None:
    source = "# A title\n\nA paragraph.\n"

    front_matter, body, line_offset, line_range = extract_front_matter(source)

    assert front_matter == {}
    assert body == source
    assert line_offset == 0
    assert line_range is None


def test_unclosed_front_matter_delimiter_is_not_removed() -> None:
    source = "---\nThis is a horizontal rule, not closed front matter.\n"

    front_matter, body, line_offset, line_range = extract_front_matter(source)

    assert front_matter == {}
    assert body == source
    assert line_offset == 0
    assert line_range is None


def test_invalid_yaml_front_matter_reports_an_error() -> None:
    source = "---\ntitle: [not closed\n---\n# Body\n"

    with pytest.raises(ValueError, match="Invalid YAML front matter"):
        extract_front_matter(source)


def test_front_matter_does_not_become_a_heading_and_title_is_correct(tmp_path: Path) -> None:
    source_path = tmp_path / "pod-lifecycle.md"
    source_path.write_text(SAMPLE_MARKDOWN, encoding="utf-8")
    metadata = {
        "document_id": "sample-pod-lifecycle",
        "topic": "pods",
        "kubernetes_version": "1.37",
        "source_url": "https://example.invalid/pod-lifecycle",
    }

    document = build_parsed_document(source_path, metadata)

    assert document["title"] == "Pod Lifecycle"
    assert document["front_matter"]["content_type"] == "concept"
    assert all("title: Pod Lifecycle" not in item["text"] for item in document["content"]["headings"])
    assert document["content"]["headings"][0]["text"] == "Pod lifetime"


def test_heading_anchor_is_separated_from_display_text() -> None:
    parsed = parse_markdown("## Pods and fault recovery {#pod-fault-recovery}\n")

    assert parsed["headings"] == [
        {
            "level": 2,
            "text": "Pods and fault recovery",
            "raw_text": "Pods and fault recovery {#pod-fault-recovery}",
            "heading_path": ["Pods and fault recovery"],
            "anchor_id": "pod-fault-recovery",
            "start_line": 1,
            "end_line": 1,
        }
    ]


def test_hugo_shortcodes_are_preserved_and_identified() -> None:
    parsed = parse_markdown(
        'A {{< glossary_tooltip term_id="node" >}} is a node.\n\n'
        '{{% heading "whatsnext" %}}\n'
    )
    shortcode_blocks = [block for block in parsed["blocks"] if block["type"] == "hugo_shortcode"]
    paragraph_blocks = [block for block in parsed["blocks"] if block["type"] == "paragraph"]

    assert len(shortcode_blocks) == 1
    assert shortcode_blocks[0]["text"] == '{{% heading "whatsnext" %}}'
    assert len(paragraph_blocks) == 1
    assert paragraph_blocks[0]["text"] == 'A {{< glossary_tooltip term_id="node" >}} is a node.'
    assert paragraph_blocks[0]["shortcodes"][0]["name"] == "glossary_tooltip"
    assert not any("whatsnext" in heading["text"] for heading in parsed["headings"])


def test_shortcode_like_text_inside_code_fence_is_not_parsed_as_shortcode() -> None:
    parsed = parse_markdown('```yaml\nexample: "{{< node >}}"\n```\n')

    assert len(parsed["blocks"]) == 1
    assert parsed["blocks"][0]["type"] == "code_block"
    assert "{{< node >}}" in parsed["blocks"][0]["text"]
    assert "shortcodes" not in parsed["blocks"][0]


def test_html_comments_are_preserved_as_comment_blocks() -> None:
    parsed = parse_markdown("<!-- overview -->\n\n# Content\n")

    comments = [block for block in parsed["blocks"] if block["type"] == "html_comment"]
    assert len(comments) == 1
    assert comments[0]["text"].strip() == "<!-- overview -->"


def test_source_line_numbers_include_removed_front_matter_lines() -> None:
    front_matter, body, line_offset, _ = extract_front_matter(SAMPLE_MARKDOWN)
    parsed = parse_markdown(body, line_offset=line_offset)

    heading = next(item for item in parsed["headings"] if item["text"] == "Pod lifetime")
    overview = next(item for item in parsed["blocks"] if item["type"] == "html_comment")

    assert heading["start_line"] == 12
    assert overview["start_line"] == 8
    assert overview["end_line"] == 8


def test_manifest_metadata_is_found_by_local_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Point the module's project root at a temporary project so this test is
    # independent of the user's Windows checkout location.
    import scripts.parse_corpus as parser_module

    root = tmp_path / "project"
    relative = Path("docs/corpus/raw/kubernetes/v1.37/example.md")
    actual_path = root / relative
    actual_path.parent.mkdir(parents=True)
    actual_path.write_text("# Example\n", encoding="utf-8")
    monkeypatch.setattr(parser_module, "PROJECT_ROOT", root)

    manifest_documents = [
        {
            "document_id": "example-doc",
            "local_path": "docs/corpus/raw/kubernetes/v1.37/example.md",
            "kubernetes_version": "1.37",
        }
    ]

    metadata = find_document_metadata(actual_path, manifest_documents)
    assert metadata["document_id"] == "example-doc"


def test_parsed_document_can_be_serialized_to_json(tmp_path: Path) -> None:
    source_path = tmp_path / "doc.md"
    source_path.write_text(SAMPLE_MARKDOWN, encoding="utf-8")
    document = build_parsed_document(source_path, {"document_id": "sample"})

    serialized = json.dumps(document, ensure_ascii=False)
    reloaded = json.loads(serialized)
    assert reloaded["title"] == "Pod Lifecycle"
    assert reloaded["front_matter"]["math"] is True



def test_blocks_keep_the_heading_context_active_at_their_location() -> None:
    parsed = parse_markdown(
        "# First section\n\nText in first section.\n\n"
        "## Nested section\n\nText in nested section.\n\n"
        "# Second section\n\nText in second section.\n"
    )
    paragraphs = [block for block in parsed["blocks"] if block["type"] == "paragraph"]

    assert paragraphs[0]["heading_path"] == ["First section"]
    assert paragraphs[1]["heading_path"] == ["First section", "Nested section"]
    assert paragraphs[2]["heading_path"] == ["Second section"]


def test_list_items_and_table_cells_are_classified() -> None:
    parsed = parse_markdown(
        "- First item\n- Second item\n\n"
        "| Name | State |\n| --- | --- |\n| api | Running |\n"
    )
    block_types = [block["type"] for block in parsed["blocks"]]

    assert "list_item" in block_types
    assert "table_cell" in block_types



def test_content_before_first_heading_has_an_empty_heading_path() -> None:
    parsed = parse_markdown(
        "<!-- overview -->\n\nIntroductory paragraph.\n\n"
        "## Main section\n\nSection paragraph.\n"
    )
    comment = next(block for block in parsed["blocks"] if block["type"] == "html_comment")
    intro = next(block for block in parsed["blocks"] if block["text"] == "Introductory paragraph.")
    section = next(block for block in parsed["blocks"] if block["text"] == "Section paragraph.")

    assert comment["heading_path"] == []
    assert intro["heading_path"] == []
    assert section["heading_path"] == ["Main section"]
