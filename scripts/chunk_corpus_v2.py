"""Create BGE-tokenizer-validated, provenance-aware OpsPilot chunks.

V2 keeps the parsed-document contract produced by scripts/parse_corpus.py.
It does not modify raw documents or parsed JSON. The V1 chunker remains intact.

Supported content types:
- text-like blocks: RecursiveCharacterTextSplitter using the selected HF tokenizer
- code blocks: complete-line grouping, with lossless splitting of overlong lines
- Markdown tables: rows reconstructed from parser table_cell blocks
- HTML tables: BeautifulSoup extraction, header/context repetition, row grouping

Every final chunk is counted with the Hugging Face tokenizer including special
 tokens. A chunk above target_tokens is rejected instead of being silently
 truncated or written to the corpus.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml
from bs4 import BeautifulSoup, NavigableString, Tag
from langchain_text_splitters import RecursiveCharacterTextSplitter
from transformers import AutoTokenizer


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PARSED_ROOT = PROJECT_ROOT / "docs" / "corpus" / "parsed" / "kubernetes"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "docs" / "corpus" / "chunks_v2"
DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "chunking.yaml"
TEXT_BLOCK_TYPES = {"paragraph", "list_item", "hugo_shortcode"}
DOCUMENT_METADATA_KEYS = (
    "document_id",
    "title",
    "kubernetes_version",
    "source_repository",
    "source_ref",
    "source_path",
    "source_url",
    "local_path",
    "sha256",
    "topic",
    "domain_ids",
    "source_group",
    "priority",
    "language",
)


class ChunkingError(ValueError):
    """Raised when content cannot safely fit within the configured token target."""


def load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Chunking config not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        config = yaml.safe_load(handle)
    if not isinstance(config, dict):
        raise ValueError("Chunking config root must be a YAML mapping")

    limits = config.get("limits", {})
    text_config = config.get("text", {})
    target = limits.get("target_tokens")
    hard_limit = limits.get("hard_model_limit")
    overlap = text_config.get("overlap_tokens")
    if not isinstance(target, int) or target < 32:
        raise ValueError("limits.target_tokens must be an integer >= 32")
    if not isinstance(hard_limit, int) or hard_limit < target:
        raise ValueError("limits.hard_model_limit must be >= target_tokens")
    if not isinstance(overlap, int) or overlap < 0 or overlap >= target:
        raise ValueError("text.overlap_tokens must be >= 0 and < target_tokens")
    if not isinstance(config.get("tokenizer", {}).get("model_name"), str):
        raise ValueError("tokenizer.model_name is required")
    separators = text_config.get("separators")
    if not isinstance(separators, list) or not separators or not all(
        isinstance(item, str) for item in separators
    ):
        raise ValueError("text.separators must be a non-empty list of strings")
    return config


def count_tokens(tokenizer: Any, text: str) -> int:
    """Count complete model input tokens without truncation or max-length warnings."""
    backend = getattr(tokenizer, "backend_tokenizer", None)
    if backend is not None and hasattr(backend, "encode"):
        encoded = backend.encode(text, add_special_tokens=True)
        return len(encoded.ids)

    # Fallback supports slow tokenizers and the lightweight fake tokenizer in tests.
    encoded = tokenizer(text, add_special_tokens=True, truncation=False)
    return len(encoded["input_ids"])


def _heading_path(block: dict[str, Any]) -> list[str]:
    value = block.get("heading_path", [])
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if item is not None and str(item).strip()]


def _valid_line(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def _make_source_range(
    start_line: int | None,
    end_line: int | None,
    source_kind: str,
    **extra: Any,
) -> dict[str, Any] | None:
    if start_line is None and end_line is None:
        return None
    result: dict[str, Any] = {"source_kind": source_kind}
    if start_line is not None:
        result["start_line"] = start_line
    if end_line is not None:
        result["end_line"] = end_line
    result.update(extra)
    return result


def _normalize_source_ranges(ranges: list[dict[str, Any] | None]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in ranges:
        if not item:
            continue
        key = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            result.append(item)
            seen.add(key)
    return result


def _context_prefix(document: dict[str, Any], heading_path: list[str]) -> str:
    title = str(
        document.get("title")
        or document.get("topic")
        or document.get("document_id", "Unknown document")
    )
    version = str(document.get("kubernetes_version", "unknown"))
    section = " > ".join(heading_path) if heading_path else "Introduction"
    return (
        f"Document: {title}\n"
        f"Kubernetes version: {version}\n"
        f"Section: {section}"
    )


def _base_chunk(
    document: dict[str, Any],
    chunk_index: int,
    chunk_type: str,
    body: str,
    heading_path: list[str],
    tokenizer: Any,
    target_tokens: int,
    source_ranges: list[dict[str, Any] | None],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prefix = _context_prefix(document, heading_path)
    complete_text = f"{prefix}\n\n{body}".strip()
    token_count = count_tokens(tokenizer, complete_text)
    if token_count > target_tokens:
        raise ChunkingError(
            f"Chunk exceeds target: {token_count} > {target_tokens} tokens "
            f"({document.get('document_id', 'unknown')} / {chunk_type})"
        )

    metadata = {
        key: document[key]
        for key in DOCUMENT_METADATA_KEYS
        if key in document
    }
    normalized_ranges = _normalize_source_ranges(source_ranges)
    starts = [item["start_line"] for item in normalized_ranges if isinstance(item.get("start_line"), int)]
    ends = [item["end_line"] for item in normalized_ranges if isinstance(item.get("end_line"), int)]

    chunk: dict[str, Any] = {
        **metadata,
        "chunk_id": f"{document.get('document_id', 'unknown')}::chunk-{chunk_index:05d}",
        "chunk_index": chunk_index,
        "chunk_type": chunk_type,
        "text": complete_text,
        "heading_path": heading_path,
        "start_line": min(starts) if starts else None,
        "end_line": max(ends) if ends else None,
        "source_ranges": normalized_ranges,
        "token_count": token_count,
        "token_count_method": "huggingface_tokenizer_with_special_tokens",
        "tokenizer_model": getattr(tokenizer, "name_or_path", "configured-tokenizer"),
        "content_sha256": hashlib.sha256(complete_text.encode("utf-8")).hexdigest(),
    }
    if extra:
        chunk.update(extra)
    return chunk


def _text_for_block(block: dict[str, Any]) -> str:
    text = str(block.get("text", "")).strip()
    if not text:
        return ""
    if block.get("type") == "list_item":
        return f"- {text}"
    return text


def _splitter(
    tokenizer: Any,
    chunk_size: int,
    chunk_overlap: int,
    config: dict[str, Any],
) -> RecursiveCharacterTextSplitter:
    separators = config["text"]["separators"]
    keep_separator = config["text"].get("keep_separator", "end")
    return RecursiveCharacterTextSplitter.from_huggingface_tokenizer(
        tokenizer,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=separators,
        keep_separator=keep_separator,
        add_start_index=True,
        strip_whitespace=False,
    )


def _text_source_ranges_for_span(
    segments: list[tuple[int, int, dict[str, Any]]],
    start: int,
    end: int,
) -> list[dict[str, Any] | None]:
    ranges: list[dict[str, Any] | None] = []
    for segment_start, segment_end, block in segments:
        if segment_end > start and segment_start < end:
            ranges.append(
                _make_source_range(
                    _valid_line(block.get("start_line")),
                    _valid_line(block.get("end_line")),
                    str(block.get("type", "text_block")),
                    source_block_range=True,
                )
            )
    return ranges


def _chunk_text_run(
    document: dict[str, Any],
    elements: list[dict[str, Any]],
    start_index: int,
    tokenizer: Any,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    if not elements:
        return []

    heading_path = elements[0]["heading_path"]
    prefix = _context_prefix(document, heading_path) + "\n\n"
    target = config["limits"]["target_tokens"]
    configured_overlap = config["text"]["overlap_tokens"]
    prefix_body_tokens = len(tokenizer.tokenize(prefix))
    budget = target - prefix_body_tokens - 4
    if budget <= 1:
        raise ChunkingError("Document/section context leaves no usable text token budget")

    combined_parts: list[str] = []
    segments: list[tuple[int, int, dict[str, Any]]] = []
    cursor = 0
    for element in elements:
        value = element["text"]
        if combined_parts:
            combined_parts.append("\n\n")
            cursor += 2
        segment_start = cursor
        combined_parts.append(value)
        cursor += len(value)
        segments.append((segment_start, cursor, element))
    combined_text = "".join(combined_parts)

    # The small retry loop handles token-boundary differences between the body
    # and the final document/version/section-prefixed chunk.
    while budget >= 16:
        overlap = min(configured_overlap, max(0, budget - 1))
        splitter = _splitter(tokenizer, budget, overlap, config)
        documents = splitter.create_documents([combined_text])
        generated: list[dict[str, Any]] = []
        all_valid = True

        for item in documents:
            body = item.page_content
            begin = item.metadata.get("start_index")
            if not isinstance(begin, int) or begin < 0:
                begin = combined_text.find(body)
            if begin < 0:
                begin = 0
            finish = begin + len(body)
            ranges = _text_source_ranges_for_span(segments, begin, finish)
            extra = {
                "overlap_tokens_configured": configured_overlap,
                "source_mapping_granularity": "parsed_block_range",
            }
            try:
                chunk = _base_chunk(
                    document,
                    start_index + len(generated),
                    "text",
                    body,
                    heading_path,
                    tokenizer,
                    target,
                    ranges,
                    extra,
                )
            except ChunkingError:
                all_valid = False
                break
            generated.append(chunk)

        if all_valid:
            return generated
        budget -= max(8, budget // 12)

    raise ChunkingError(
        f"Could not split text into chunks <= {target} tokens for "
        f"{document.get('document_id', 'unknown')}"
    )


def _format_code_body(language: str, lines: list[str]) -> str:
    fence = f"```{language}" if language else "```"
    return fence + "\n" + "\n".join(lines) + "\n```"


def _split_oversized_string(
    text: str,
    tokenizer: Any,
    prefix: str,
    language: str,
    target: int,
) -> list[str]:
    """Split one overlong source line losslessly; no overlap is introduced."""
    parts: list[str] = []
    cursor = 0
    while cursor < len(text):
        low = cursor + 1
        high = len(text)
        best = cursor
        while low <= high:
            middle = (low + high) // 2
            candidate = text[cursor:middle]
            complete = f"{prefix}\n\n{_format_code_body(language, [candidate])}"
            if count_tokens(tokenizer, complete) <= target:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        if best == cursor:
            raise ChunkingError("A single character cannot fit in the configured code chunk")

        # Prefer a whitespace boundary, but include the whitespace in the part
        # so that concatenating all fragments reconstructs the original line.
        if best < len(text):
            boundary = text.rfind(" ", cursor, best)
            if boundary > cursor:
                best = boundary + 1
        parts.append(text[cursor:best])
        cursor = best
    return parts or [""]


def _chunk_code_block(
    document: dict[str, Any],
    block: dict[str, Any],
    start_index: int,
    tokenizer: Any,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    target = config["limits"]["target_tokens"]
    heading_path = _heading_path(block)
    prefix = _context_prefix(document, heading_path)
    info = str(block.get("info") or block.get("language") or "").strip()
    language = info.split(maxsplit=1)[0] if info else ""
    source_block_start = _valid_line(block.get("start_line"))
    raw_lines = str(block.get("text", "")).splitlines()
    if not raw_lines:
        raw_lines = [""]

    content_start_line = source_block_start + 1 if source_block_start is not None else None
    output: list[dict[str, Any]] = []
    current_lines: list[str] = []
    current_line_numbers: list[int] = []

    def emit(
        lines_to_emit: list[str],
        line_numbers: list[int],
        fragmented: bool = False,
        fragment_index: int | None = None,
    ) -> None:
        chunk_number = start_index + len(output)
        body = _format_code_body(language, lines_to_emit)
        if line_numbers:
            source_range = _make_source_range(
                min(line_numbers),
                max(line_numbers),
                "code_block_content",
                line_fragmented=fragmented,
            )
        else:
            source_range = _make_source_range(
                source_block_start,
                _valid_line(block.get("end_line")),
                "code_block",
            )
        extra: dict[str, Any] = {
            "source_block_start_line": source_block_start,
            "source_block_end_line": _valid_line(block.get("end_line")),
            "line_overlap": 0,
        }
        if fragmented:
            extra["source_line_fragmented"] = True
            extra["source_line_fragment_index"] = fragment_index
        output.append(
            _base_chunk(
                document,
                chunk_number,
                "code",
                body,
                heading_path,
                tokenizer,
                target,
                [source_range],
                extra,
            )
        )

    for index, line in enumerate(raw_lines):
        line_number = content_start_line + index if content_start_line is not None else None
        candidate_lines = current_lines + [line]
        candidate_body = _format_code_body(language, candidate_lines)
        candidate_text = f"{prefix}\n\n{candidate_body}"

        if count_tokens(tokenizer, candidate_text) <= target:
            current_lines.append(line)
            if line_number is not None:
                current_line_numbers.append(line_number)
            continue

        if current_lines:
            emit(current_lines, current_line_numbers)
            current_lines = []
            current_line_numbers = []

        single_body = _format_code_body(language, [line])
        if count_tokens(tokenizer, f"{prefix}\n\n{single_body}") <= target:
            current_lines = [line]
            if line_number is not None:
                current_line_numbers = [line_number]
            continue

        if not config.get("code", {}).get("split_oversized_single_lines", True):
            raise ChunkingError(
                f"Code line {line_number} exceeds {target} tokens and line splitting is disabled"
            )
        fragments = _split_oversized_string(line, tokenizer, prefix, language, target)
        if "".join(fragments) != line:
            raise ChunkingError("Internal error: code line fragments did not reconstruct source line")
        for fragment_index, fragment in enumerate(fragments, start=1):
            emit([fragment], [line_number] if line_number is not None else [], True, fragment_index)

    if current_lines:
        emit(current_lines, current_line_numbers)

    return output


def _split_markdown_table_runs(blocks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    runs: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    distinct_rows = 0
    previous_line: int | None = None
    for block in blocks:
        line = _valid_line(block.get("start_line"))
        if line is not None and previous_line is not None and line != previous_line:
            if line - previous_line > 1 and distinct_rows >= 2:
                if current:
                    runs.append(current)
                current = []
                distinct_rows = 0
                previous_line = None
        if line is not None and line != previous_line:
            distinct_rows += 1
            previous_line = line
        current.append(block)
    if current:
        runs.append(current)
    return runs


def _group_markdown_rows(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for block in blocks:
        line = _valid_line(block.get("start_line"))
        if line is None:
            raise ChunkingError(
                "Markdown table cell is missing a source line; refusing to merge "
                "cells into an ambiguous row"
            )
        if not rows or rows[-1]["line"] != line:
            rows.append({"line": line, "cells": []})
        rows[-1]["cells"].append(str(block.get("text", "")).strip())
    return rows


def _render_markdown_row(cells: list[str]) -> str:
    escaped = [cell.replace("|", "\\|").replace("\n", " ") for cell in cells]
    return "| " + " | ".join(escaped) + " |"


def _chunk_markdown_table(
    document: dict[str, Any],
    blocks: list[dict[str, Any]],
    start_index: int,
    tokenizer: Any,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    rows = _group_markdown_rows(blocks)
    if not rows:
        return []
    target = config["limits"]["target_tokens"]
    heading_path = _heading_path(blocks[0])
    header = rows[0]["cells"]
    header_line = rows[0]["line"]
    rendered_header = _render_markdown_row(header)
    separator = _render_markdown_row(["---"] * len(header))
    data_rows = rows[1:]
    prefix = _context_prefix(document, heading_path)
    output: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def render(rows_to_render: list[dict[str, Any]]) -> str:
        body_lines = [rendered_header, separator]
        body_lines.extend(_render_markdown_row(item["cells"]) for item in rows_to_render)
        return "\n".join(body_lines)

    def emit(rows_to_emit: list[dict[str, Any]]) -> None:
        chunk_number = start_index + len(output)
        source_ranges: list[dict[str, Any] | None] = [
            _make_source_range(header_line, header_line, "markdown_table_header")
        ]
        source_ranges.extend(
            _make_source_range(item["line"], item["line"], "markdown_table_row")
            for item in rows_to_emit
        )
        output.append(
            _base_chunk(
                document,
                chunk_number,
                "markdown_table",
                render(rows_to_emit),
                heading_path,
                tokenizer,
                target,
                source_ranges,
                {
                    "table_header_line": header_line,
                    "table_row_start_lines": [item["line"] for item in rows_to_emit],
                    "table_header_repeated": bool(output),
                },
            )
        )

    if not data_rows:
        emit([])
        return output

    for row in data_rows:
        candidate = current + [row]
        candidate_body = render(candidate)
        if count_tokens(tokenizer, f"{prefix}\n\n{candidate_body}") <= target:
            current.append(row)
            continue
        if current:
            emit(current)
            current = []
        single_body = render([row])
        if count_tokens(tokenizer, f"{prefix}\n\n{single_body}") > target:
            raise ChunkingError(
                f"Markdown table row at source line {row['line']} exceeds {target} tokens"
            )
        current = [row]
    if current:
        emit(current)
    return output


def _render_html_inline(node: Any) -> str:
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag):
        return ""
    name = (node.name or "").lower()
    if name == "br":
        return "\n"
    if name == "code":
        content = "".join(_render_html_inline(child) for child in node.children).strip()
        return f"`{content}`"
    if name in {"strong", "b"}:
        content = "".join(_render_html_inline(child) for child in node.children).strip()
        return f"**{content}**" if content else ""
    if name in {"em", "i"}:
        content = "".join(_render_html_inline(child) for child in node.children).strip()
        return f"*{content}*" if content else ""
    if name in {"ul", "ol"}:
        items = node.find_all("li", recursive=False)
        return "\n".join(
            f"- {_render_html_inline(item).strip()}" for item in items
        )
    if name == "li":
        return "".join(_render_html_inline(child) for child in node.children).strip()
    if name in {"p", "div"}:
        content = "".join(_render_html_inline(child) for child in node.children).strip()
        return content
    return "".join(_render_html_inline(child) for child in node.children)


def _render_html_cell(cell: Tag) -> str:
    parts: list[str] = []
    for child in cell.children:
        if isinstance(child, NavigableString):
            value = str(child).strip()
            if value:
                parts.append(value)
            continue
        if not isinstance(child, Tag):
            continue
        if child.name in {"ul", "ol"}:
            rendered = _render_html_inline(child)
        else:
            rendered = _render_html_inline(child)
        rendered = re.sub(r"[ \t]+", " ", rendered).strip()
        if rendered:
            parts.append(rendered)
    return "\n".join(parts)


def _html_top_level_row_ranges(html: str, base_start_line: int | None) -> list[tuple[int | None, int | None]]:
    """Locate each outer TR element's inclusive source line range.

    A depth counter avoids mistaking a nested table's TR for the end of its
    parent TR. Ranges are relative to the original html_block source lines.
    """
    tag_re = re.compile(r"</?tr\b[^>]*>", re.IGNORECASE)
    depth = 0
    current_start: int | None = None
    ranges: list[tuple[int | None, int | None]] = []
    for match in tag_re.finditer(html):
        tag = match.group(0)
        line = (
            base_start_line + html.count("\n", 0, match.start())
            if base_start_line is not None
            else None
        )
        closing = tag.lstrip().startswith("</")
        if not closing:
            if depth == 0:
                current_start = line
            depth += 1
        else:
            depth = max(0, depth - 1)
            if depth == 0:
                ranges.append((current_start, line))
                current_start = None
    return ranges


def _is_html_header_row(cells: list[Tag]) -> bool:
    if cells and all(cell.name == "th" for cell in cells):
        return True
    # Kubernetes documentation sometimes uses TD + STRONG for its header.
    return bool(cells) and all(
        cell.name == "td"
        and cell.find("strong", recursive=False) is not None
        and len(cell.find_all(recursive=False)) == 1
        for cell in cells
    )


def _html_heading_text(node: Tag) -> str | None:
    """Return text only when a paragraph is a standalone bold section label."""
    if node.name in {"strong", "b"}:
        value = node.get_text(" ", strip=True)
        return value or None
    if node.name != "p":
        return None

    meaningful = [
        child for child in node.children
        if not (isinstance(child, NavigableString) and not str(child).strip())
    ]
    if not meaningful or not all(
        isinstance(child, Tag) and child.name in {"strong", "b"}
        for child in meaningful
    ):
        return None
    value = node.get_text(" ", strip=True)
    return value or None


def _html_policy_structure(cell: Tag) -> tuple[list[str], list[dict[str, Any]]]:
    """Extract ordered policy paragraphs and named sections from a table cell.

    Lists and standalone code elements become individual list items. This is
    important for Kubernetes tables where some long field lists are represented
    partly with LI elements and partly as adjacent CODE elements.
    """
    introduction: list[str] = []
    sections: list[dict[str, Any]] = []
    active_section: dict[str, Any] | None = None

    def add_item(kind: str, value: str) -> None:
        value = value.strip()
        if not value:
            return
        if active_section is None:
            introduction.append(value if kind == "paragraph" else f"- {value}")
        else:
            rendered = value if kind == "paragraph" else f"- {value}"
            active_section["items"].append(rendered)

    for child in cell.children:
        if isinstance(child, NavigableString):
            value = re.sub(r"\s+", " ", str(child)).strip()
            if value:
                add_item("paragraph", value)
            continue
        if not isinstance(child, Tag):
            continue

        heading = _html_heading_text(child)
        if heading:
            active_section = {"title": heading, "items": []}
            sections.append(active_section)
            continue

        if child.name in {"ul", "ol"}:
            for list_item in child.find_all("li", recursive=False):
                value = _render_html_inline(list_item).strip()
                add_item("list_item", value)
            continue

        if child.name == "code":
            add_item("list_item", _render_html_inline(child).strip())
            continue

        if child.name == "p":
            meaningful = [
                item for item in child.children
                if not (isinstance(item, NavigableString) and not str(item).strip())
            ]
            if len(meaningful) == 1 and isinstance(meaningful[0], Tag) and meaningful[0].name == "code":
                add_item("list_item", _render_html_inline(meaningful[0]).strip())
                continue

        rendered = _render_html_inline(child).strip()
        if rendered:
            add_item("paragraph", rendered)

    # Remove empty section markers, but preserve source order of all non-empty data.
    sections = [section for section in sections if section["items"]]
    return introduction, sections


def _render_html_policy_fragment(
    context: str,
    headers: list[str],
    control: str,
    introduction: list[str],
    section_title: str,
    items: list[str],
) -> str:
    control_label = headers[0] if headers else "Control"
    policy_label = headers[1] if len(headers) > 1 else "Policy"
    lines = [f"{control_label}: {control}", f"{policy_label}:"]
    lines.extend(introduction)
    if section_title:
        lines.append(f"**{section_title}**")
    lines.extend(items)
    return context + "\n\n" + "\n".join(lines)


def _split_oversized_html_record(
    document: dict[str, Any],
    record: dict[str, Any],
    context: str,
    headers: list[str],
    shared_notes: list[tuple[str, tuple[int | None, int | None]]],
    first_is_header: bool,
    row_ranges: list[tuple[int | None, int | None]],
    tokenizer: Any,
    target: int,
    start_index: int,
    existing_output_count: int,
) -> list[dict[str, Any]]:
    """Split a large HTML table row at section/list-item boundaries.

    The control name, introductory policy text, table context and section label
    are repeated in every fragment. Consecutive list items remain in source order.
    An individually oversized semantic item fails explicitly; it is never cut
    in the middle of a Kubernetes field identifier.
    """
    cell_tags = record.get("cell_tags", [])
    if len(cell_tags) < 2:
        raise ChunkingError(
            f"HTML table row {record['table_row_number']} is oversized but has no "
            "two-cell policy structure for semantic splitting"
        )

    introduction, sections = _html_policy_structure(cell_tags[1])
    if not sections:
        raise ChunkingError(
            f"HTML table row {record['table_row_number']} is oversized and has no "
            "recognizable bold section headings; refusing arbitrary splitting"
        )

    control = record["cells"][0]
    prefix = _context_prefix(document, _heading_path(record["block"]))
    row_start, row_end = record["source_range"]
    row_number = record["table_row_number"]

    generated_specs: list[dict[str, Any]] = []
    for section in sections:
        title = section["title"]
        atoms = section["items"]
        current_items: list[str] = []
        current_item_start: int | None = None

        def candidate_text(items: list[str]) -> str:
            return _render_html_policy_fragment(
                context, headers, control, introduction, title, items
            )

        # Verify that the repeated control + introduction + section context fits.
        empty_section = candidate_text([])
        if count_tokens(tokenizer, f"{prefix}\n\n{empty_section}") > target:
            raise ChunkingError(
                f"HTML table row {row_number} has an oversized repeated context "
                f"for section '{title}'"
            )

        for atom_index, atom in enumerate(atoms, start=1):
            candidate_items = current_items + [atom]
            candidate = candidate_text(candidate_items)
            if count_tokens(tokenizer, f"{prefix}\n\n{candidate}") <= target:
                if not current_items:
                    current_item_start = atom_index
                current_items.append(atom)
                continue

            if current_items:
                generated_specs.append(
                    {
                        "section": title,
                        "items": current_items,
                        "item_start": current_item_start,
                        "item_end": atom_index - 1,
                    }
                )
                current_items = []
                current_item_start = None

            single = candidate_text([atom])
            single_tokens = count_tokens(tokenizer, f"{prefix}\n\n{single}")
            if single_tokens > target:
                raise ChunkingError(
                    f"HTML table row {row_number}, section '{title}', item "
                    f"{atom_index} requires {single_tokens} tokens on its own; "
                    "semantic item splitting is not enabled"
                )
            current_items = [atom]
            current_item_start = atom_index

        if current_items:
            generated_specs.append(
                {
                    "section": title,
                    "items": current_items,
                    "item_start": current_item_start,
                    "item_end": len(atoms),
                }
            )

    if not generated_specs:
        raise ChunkingError(
            f"HTML table row {row_number} produced no semantic fragments"
        )

    chunks: list[dict[str, Any]] = []
    total_fragments = len(generated_specs)
    for fragment_index, spec in enumerate(generated_specs, start=1):
        body = _render_html_policy_fragment(
            context,
            headers,
            control,
            introduction,
            spec["section"],
            spec["items"],
        )
        source_ranges: list[dict[str, Any] | None] = []
        for _, shared_range in shared_notes:
            source_ranges.append(
                _make_source_range(
                    shared_range[0], shared_range[1], "html_table_shared_context"
                )
            )
        if first_is_header and row_ranges:
            source_ranges.append(
                _make_source_range(
                    row_ranges[0][0], row_ranges[0][1], "html_table_header"
                )
            )
        source_ranges.append(
            _make_source_range(
                row_start,
                row_end,
                "html_table_row_fragment",
                table_row_number=row_number,
                fragment_index=fragment_index,
                fragment_count=total_fragments,
            )
        )
        chunk_number = start_index + existing_output_count + len(chunks)
        chunks.append(
            _base_chunk(
                document,
                chunk_number,
                "html_table",
                body,
                _heading_path(record["block"]),
                tokenizer,
                target,
                source_ranges,
                {
                    "table_caption": record["table_caption"],
                    "table_headers": headers,
                    "table_row_numbers": [row_number],
                    "table_header_repeated": True,
                    "table_row_fragmented": True,
                    "table_row_fragment_index": fragment_index,
                    "table_row_fragment_count": total_fragments,
                    "table_row_fragment_section": spec["section"],
                    "table_row_fragment_item_start": spec["item_start"],
                    "table_row_fragment_item_end": spec["item_end"],
                    "table_row_fragment_item_count": len(spec["items"]),
                },
            )
        )
    return chunks


def _chunk_html_table(
    document: dict[str, Any],
    table: Tag,
    row_ranges: list[tuple[int | None, int | None]],
    block: dict[str, Any],
    start_index: int,
    tokenizer: Any,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    target = config["limits"]["target_tokens"]
    heading_path = _heading_path(block)
    caption_tag = table.find("caption", recursive=False)
    caption = (
        caption_tag.get_text(" ", strip=True)
        if caption_tag is not None
        else "Untitled HTML table"
    )
    html_rows = [
        row for row in table.find_all("tr")
        if row.find_parent("table") is table
    ]
    if not html_rows:
        return []

    row_cell_tags = [
        row.find_all(["th", "td"], recursive=False)
        for row in html_rows
    ]
    row_cell_tags = [cells for cells in row_cell_tags if cells]
    if not row_cell_tags:
        return []

    first_is_header = _is_html_header_row(row_cell_tags[0])
    if first_is_header:
        header_tags = row_cell_tags[0]
        headers = [cell.get_text(" ", strip=True) for cell in header_tags]
        data_cell_rows = row_cell_tags[1:]
        data_source_rows = list(range(1, len(row_cell_tags)))
    else:
        headers = []
        data_cell_rows = row_cell_tags
        data_source_rows = list(range(len(row_cell_tags)))

    shared_notes: list[tuple[str, tuple[int | None, int | None]]] = []
    data_records: list[dict[str, Any]] = []
    for cell_row, source_row_index in zip(data_cell_rows, data_source_rows):
        row_range = (
            row_ranges[source_row_index]
            if source_row_index < len(row_ranges)
            else (_valid_line(block.get("start_line")), _valid_line(block.get("end_line")))
        )
        if len(cell_row) == 1 and len(headers) > 1:
            note = _render_html_cell(cell_row[0])
            if note:
                shared_notes.append((note, row_range))
            continue
        values = [_render_html_cell(cell) for cell in cell_row]
        if not values or not any(values):
            continue
        data_records.append(
            {
                "cells": values,
                "cell_tags": list(cell_row),
                "source_range": row_range,
                "table_row_number": source_row_index + 1,
                "block": block,
                "table_caption": caption,
            }
        )

    prefix = _context_prefix(document, heading_path)
    context_parts = [f"HTML table: {caption}"]
    for note, _ in shared_notes:
        context_parts.append(f"Shared table context: {note}")
    if headers:
        context_parts.append("Columns: " + " | ".join(headers))
    context = "\n".join(context_parts)

    def render_record(record: dict[str, Any]) -> str:
        cells = record["cells"]
        if len(headers) == 2 and len(cells) >= 2:
            return f"{headers[0]}: {cells[0]}\n{headers[1]}:\n{cells[1]}"
        if headers and len(cells) == len(headers):
            return "\n".join(
                f"{header}: {value}" for header, value in zip(headers, cells)
            )
        return " | ".join(cells)

    output: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def complete_body(records: list[dict[str, Any]]) -> str:
        return context + "\n\n" + "\n\n".join(render_record(row) for row in records)

    def emit(records: list[dict[str, Any]]) -> None:
        ranges: list[dict[str, Any] | None] = []
        for _, shared_range in shared_notes:
            ranges.append(
                _make_source_range(
                    shared_range[0], shared_range[1], "html_table_shared_context"
                )
            )
        if first_is_header and row_ranges:
            ranges.append(
                _make_source_range(
                    row_ranges[0][0], row_ranges[0][1], "html_table_header"
                )
            )
        for record in records:
            source_range = record["source_range"]
            ranges.append(
                _make_source_range(
                    source_range[0],
                    source_range[1],
                    "html_table_row",
                    table_row_number=record["table_row_number"],
                )
            )
        output.append(
            _base_chunk(
                document,
                start_index + len(output),
                "html_table",
                complete_body(records),
                heading_path,
                tokenizer,
                target,
                ranges,
                {
                    "table_caption": caption,
                    "table_headers": headers,
                    "table_row_numbers": [row["table_row_number"] for row in records],
                    "table_header_repeated": bool(output) or not first_is_header,
                },
            )
        )

    if not data_records:
        # A table containing only a header/shared note is still useful context.
        output.append(
            _base_chunk(
                document,
                start_index,
                "html_table",
                context,
                heading_path,
                tokenizer,
                target,
                [
                    _make_source_range(
                        _valid_line(block.get("start_line")),
                        _valid_line(block.get("end_line")),
                        "html_table",
                    )
                ],
                {"table_caption": caption, "table_headers": headers, "table_row_numbers": []},
            )
        )
        return output

    for record in data_records:
        candidate = current + [record]
        candidate_text = f"{prefix}\n\n{complete_body(candidate)}"
        if count_tokens(tokenizer, candidate_text) <= target:
            current.append(record)
            continue
        if current:
            emit(current)
            current = []
        single_text = f"{prefix}\n\n{complete_body([record])}"
        single_tokens = count_tokens(tokenizer, single_text)
        if single_tokens > target:
            if not config.get("tables", {}).get("split_oversized_rows", False):
                raise ChunkingError(
                    f"HTML table row {record['table_row_number']} at source lines "
                    f"{record['source_range'][0]}-{record['source_range'][1]} requires "
                    f"{single_tokens} tokens; semantic row splitting is disabled"
                )
            output.extend(
                _split_oversized_html_record(
                    document=document,
                    record=record,
                    context=context,
                    headers=headers,
                    shared_notes=shared_notes,
                    first_is_header=first_is_header,
                    row_ranges=row_ranges,
                    tokenizer=tokenizer,
                    target=target,
                    start_index=start_index,
                    existing_output_count=len(output),
                )
            )
            continue
        current = [record]
    if current:
        emit(current)
    return output


def _chunk_html_block(
    document: dict[str, Any],
    block: dict[str, Any],
    start_index: int,
    tokenizer: Any,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    raw_html = str(block.get("text", ""))
    soup = BeautifulSoup(raw_html, config.get("html", {}).get("parser", "html.parser"))
    tables = soup.find_all("table")
    if not tables:
        return _chunk_text_run(
            document,
            [{
                "text": raw_html.strip(),
                "heading_path": _heading_path(block),
                "start_line": _valid_line(block.get("start_line")),
                "end_line": _valid_line(block.get("end_line")),
                "type": "html_block",
            }],
            start_index,
            tokenizer,
            config,
        ) if raw_html.strip() else []

    row_ranges = _html_top_level_row_ranges(
        raw_html,
        _valid_line(block.get("start_line")),
    )
    output: list[dict[str, Any]] = []
    # BeautifulSoup returns tables in document order. The source-range scanner
    # returns their outer TR rows in the same order, including nested-table depth.
    range_cursor = 0
    for table in tables:
        table_rows = [
            row for row in table.find_all("tr")
            if row.find_parent("table") is table
        ]
        table_range_count = len(table_rows)
        these_ranges = row_ranges[range_cursor:range_cursor + table_range_count]
        range_cursor += table_range_count
        generated = _chunk_html_table(
            document,
            table,
            these_ranges,
            block,
            start_index + len(output),
            tokenizer,
            config,
        )
        output.extend(generated)

    # Preserve any meaningful text outside tables rather than discarding it.
    remainder = BeautifulSoup(raw_html, config.get("html", {}).get("parser", "html.parser"))
    for table in remainder.find_all("table"):
        table.decompose()
    residual_text = remainder.get_text("\n", strip=True)
    if residual_text:
        residual_blocks = [{
            "text": residual_text,
            "heading_path": _heading_path(block),
            "start_line": _valid_line(block.get("start_line")),
            "end_line": _valid_line(block.get("end_line")),
            "type": "html_residual_text",
        }]
        output.extend(
            _chunk_text_run(
                document,
                residual_blocks,
                start_index + len(output),
                tokenizer,
                config,
            )
        )
    return output


def chunk_document(
    document: dict[str, Any],
    tokenizer: Any,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Chunk one parser-V2 document in source order."""
    content = document.get("content")
    if not isinstance(content, dict) or not isinstance(content.get("blocks"), list):
        raise ValueError("Parsed document must contain content.blocks as a list")

    output: list[dict[str, Any]] = []
    text_run: list[dict[str, Any]] = []

    def flush_text() -> None:
        nonlocal text_run
        if text_run:
            generated = _chunk_text_run(
                document,
                text_run,
                len(output) + 1,
                tokenizer,
                config,
            )
            output.extend(generated)
            text_run = []

    blocks = content["blocks"]
    position = 0
    while position < len(blocks):
        block = blocks[position]
        block_type = block.get("type")

        if block_type in TEXT_BLOCK_TYPES:
            text = _text_for_block(block)
            if text:
                element = {
                    "text": text,
                    "heading_path": _heading_path(block),
                    "start_line": _valid_line(block.get("start_line")),
                    "end_line": _valid_line(block.get("end_line")),
                    "type": block_type,
                }
                if text_run and text_run[-1]["heading_path"] != element["heading_path"]:
                    flush_text()
                text_run.append(element)
            position += 1
            continue

        if block_type == "html_comment":
            position += 1
            continue

        if block_type == "table_cell":
            flush_text()
            table_blocks: list[dict[str, Any]] = []
            while position < len(blocks) and blocks[position].get("type") == "table_cell":
                table_blocks.append(blocks[position])
                position += 1
            for table_run in _split_markdown_table_runs(table_blocks):
                output.extend(
                    _chunk_markdown_table(
                        document,
                        table_run,
                        len(output) + 1,
                        tokenizer,
                        config,
                    )
                )
            continue

        if block_type == "code_block":
            flush_text()
            output.extend(
                _chunk_code_block(
                    document,
                    block,
                    len(output) + 1,
                    tokenizer,
                    config,
                )
            )
            position += 1
            continue

        if block_type == "html_block":
            flush_text()
            output.extend(
                _chunk_html_block(
                    document,
                    block,
                    len(output) + 1,
                    tokenizer,
                    config,
                )
            )
            position += 1
            continue

        raw_text = str(block.get("text", "")).strip()
        if raw_text:
            element = {
                "text": raw_text,
                "heading_path": _heading_path(block),
                "start_line": _valid_line(block.get("start_line")),
                "end_line": _valid_line(block.get("end_line")),
                "type": str(block_type or "unknown"),
            }
            if text_run and text_run[-1]["heading_path"] != element["heading_path"]:
                flush_text()
            text_run.append(element)
        position += 1

    flush_text()

    # Re-index after processing and make IDs deterministic across document runs.
    for index, chunk in enumerate(output, start=1):
        chunk["chunk_index"] = index
        chunk["chunk_id"] = f"{document.get('document_id', 'unknown')}::chunk-{index:05d}"
    return output


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"Parsed JSON root must be an object: {path}")
    return value


def run_batch(
    parsed_root: Path,
    output_root: Path,
    tokenizer: Any,
    config: dict[str, Any],
) -> dict[str, Any]:
    if not parsed_root.is_dir():
        raise FileNotFoundError(f"Parsed corpus directory not found: {parsed_root}")
    parsed_files = sorted(parsed_root.rglob("*.json"))
    if not parsed_files:
        raise FileNotFoundError(f"No parsed JSON documents found under: {parsed_root}")

    output_root.mkdir(parents=True, exist_ok=True)
    handles: dict[str, Any] = {}
    target = config["limits"]["target_tokens"]
    report: dict[str, Any] = {
        "report_version": 2,
        "parsed_root": str(parsed_root.resolve()),
        "output_root": str(output_root.resolve()),
        "tokenizer_model": config["tokenizer"]["model_name"],
        "target_tokens": target,
        "hard_model_limit": config["limits"]["hard_model_limit"],
        "token_count_method": "huggingface_tokenizer_with_special_tokens",
        "total_parsed_documents": len(parsed_files),
        "successful_documents": 0,
        "failed_documents": 0,
        "total_chunks": 0,
        "chunk_types": {},
        "documents_by_version": {},
        "max_tokens_by_type": {},
        "failures": [],
    }
    type_counts: Counter[str] = Counter()
    version_doc_counts: Counter[str] = Counter()
    version_chunk_counts: Counter[str] = Counter()
    max_by_type: defaultdict[str, int] = defaultdict(int)

    try:
        for file_index, parsed_path in enumerate(parsed_files, start=1):
            try:
                document = _load_json(parsed_path)
                version = str(document.get("kubernetes_version", "unknown"))
                chunks = chunk_document(document, tokenizer, config)
                if not chunks:
                    raise ValueError("Document produced zero chunks")

                version_dir = output_root / "kubernetes" / f"v{version}"
                version_dir.mkdir(parents=True, exist_ok=True)
                output_path = version_dir / "chunks.jsonl"
                if version not in handles:
                    handles[version] = output_path.open("w", encoding="utf-8", newline="\n")

                for chunk in chunks:
                    handles[version].write(json.dumps(chunk, ensure_ascii=False) + "\n")
                    kind = chunk["chunk_type"]
                    type_counts[kind] += 1
                    version_chunk_counts[version] += 1
                    max_by_type[kind] = max(max_by_type[kind], chunk["token_count"])
                    if chunk["token_count"] > target:
                        raise AssertionError(
                            f"Final validation failed for {chunk['chunk_id']}: "
                            f"{chunk['token_count']} > {target}"
                        )

                report["successful_documents"] += 1
                report["total_chunks"] += len(chunks)
                version_doc_counts[version] += 1

                if file_index % 25 == 0 or file_index == len(parsed_files):
                    print(
                        f"Progress: {file_index}/{len(parsed_files)} | "
                        f"Success: {report['successful_documents']} | "
                        f"Failed: {report['failed_documents']}"
                    )
            except (OSError, ValueError, json.JSONDecodeError, TypeError, KeyError) as exc:
                report["failed_documents"] += 1
                report["failures"].append(
                    {"parsed_path": str(parsed_path), "error": str(exc)}
                )
    finally:
        for handle in handles.values():
            handle.close()

    report["chunk_types"] = dict(sorted(type_counts.items()))
    report["max_tokens_by_type"] = dict(sorted(max_by_type.items()))
    report["documents_by_version"] = {
        version: {
            "documents": version_doc_counts[version],
            "chunks": version_chunk_counts[version],
        }
        for version in sorted(version_doc_counts)
    }
    report_path = output_root / "chunking-v2-evaluation-report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("\nChunking V2 completed." if report["failed_documents"] == 0 else "\nChunking V2 completed with failures.")
    print(f"Parsed documents: {report['total_parsed_documents']}")
    print(f"Successful: {report['successful_documents']}")
    print(f"Failed: {report['failed_documents']}")
    print(f"Total chunks: {report['total_chunks']}")
    print(f"Max tokens by type: {report['max_tokens_by_type']}")
    print(f"Report: {report_path.resolve()}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create BGE-tokenizer-validated, provenance-aware OpsPilot V2 chunks."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--parsed-root", type=Path, default=DEFAULT_PARSED_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--max-tokens", type=int, help="Override config target_tokens")
    parser.add_argument("--overlap-tokens", type=int, help="Override config text.overlap_tokens")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.max_tokens is not None:
            config["limits"]["target_tokens"] = args.max_tokens
            if config["limits"]["hard_model_limit"] < args.max_tokens:
                raise ValueError("--max-tokens cannot exceed hard_model_limit")
        if args.overlap_tokens is not None:
            config["text"]["overlap_tokens"] = args.overlap_tokens
        # Revalidate overrides using the same rules as the YAML file.
        target = config["limits"]["target_tokens"]
        overlap = config["text"]["overlap_tokens"]
        if target < 32 or target > config["limits"]["hard_model_limit"]:
            raise ValueError("Invalid target token override")
        if overlap < 0 or overlap >= target:
            raise ValueError("Invalid overlap token override")

        tokenizer = AutoTokenizer.from_pretrained(
            config["tokenizer"]["model_name"],
            local_files_only=bool(config["tokenizer"].get("local_files_only", True)),
        )
        report = run_batch(args.parsed_root, args.output, tokenizer, config)
        return 0 if report["failed_documents"] == 0 else 1
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
