"""Create deterministic, provenance-preserving chunks from OpsPilot parsed JSON.

No LLM or embedding model is used here. Token counts are estimates based on
characters/4; the final embedding stage must recount with the selected model's
tokenizer and adjust chunk sizes if necessary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PARSED_ROOT = PROJECT_ROOT / "docs" / "corpus" / "parsed" / "kubernetes"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "docs" / "corpus" / "chunks"
DEFAULT_MAX_ESTIMATED_TOKENS = 500
DEFAULT_OVERLAP_ESTIMATED_TOKENS = 80
TEXT_BLOCK_TYPES = {"paragraph", "list_item", "hugo_shortcode", "html_block"}


def estimate_tokens(text: str) -> int:
    """Rough token estimate; deliberately named as an estimate, not a tokenizer."""
    return max(1, math.ceil(len(text) / 4)) if text else 0


def _line_value(block: dict[str, Any], key: str) -> int | None:
    value = block.get(key)
    return value if isinstance(value, int) and value > 0 else None


def _heading_path(block: dict[str, Any]) -> list[str]:
    value = block.get("heading_path", [])
    if not isinstance(value, list):
        return []
    return [str(part) for part in value if part is not None and str(part).strip()]


def _render_text_block(block: dict[str, Any]) -> str:
    block_type = block.get("type")
    text = str(block.get("text", "")).strip()
    if not text:
        return ""
    if block_type == "list_item":
        return f"- {text}"
    return text


def _split_long_text(text: str, max_chars: int, overlap_chars: int) -> list[str]:
    """Split oversized text near whitespace, retaining a small character overlap."""
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    start = 0
    text_length = len(text)
    while start < text_length:
        end = min(start + max_chars, text_length)
        if end < text_length:
            boundary = text.rfind(" ", start, end)
            if boundary > start + max_chars // 2:
                end = boundary
        piece = text[start:end].strip()
        if piece:
            parts.append(piece)
        if end >= text_length:
            break
        next_start = max(start + 1, end - overlap_chars)
        while next_start < end and not text[next_start].isspace():
            next_start += 1
        start = next_start
    return parts


def _source_metadata(document: dict[str, Any]) -> dict[str, Any]:
    keys = (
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
    return {key: document[key] for key in keys if key in document}


def _base_chunk(
    document: dict[str, Any],
    chunk_index: int,
    chunk_type: str,
    body: str,
    heading_path: list[str],
    start_line: int | None,
    end_line: int | None,
    *,
    overlap_blocks: int = 0,
) -> dict[str, Any]:
    metadata = _source_metadata(document)
    title = str(document.get("title") or document.get("topic") or document.get("document_id", ""))
    version = str(document.get("kubernetes_version", "unknown"))
    section = " > ".join(heading_path) if heading_path else "Introduction"
    contextual_text = f"Document: {title}\nKubernetes version: {version}\nSection: {section}\n\n{body}".strip()
    digest = hashlib.sha256(contextual_text.encode("utf-8")).hexdigest()
    chunk: dict[str, Any] = {
        **metadata,
        "chunk_id": f"{document.get('document_id', 'unknown')}::chunk-{chunk_index:05d}",
        "chunk_index": chunk_index,
        "chunk_type": chunk_type,
        "text": contextual_text,
        "heading_path": heading_path,
        "start_line": start_line,
        "end_line": end_line,
        "token_count_estimate": estimate_tokens(contextual_text),
        "token_count_method": "characters_divided_by_4_approximation",
        "overlap_blocks": overlap_blocks,
        "content_sha256": digest,
    }
    return chunk


def _min_line(items: list[dict[str, Any]]) -> int | None:
    values = [_line_value(item, "start_line") for item in items]
    valid = [value for value in values if value is not None]
    return min(valid) if valid else None


def _max_line(items: list[dict[str, Any]]) -> int | None:
    values = [_line_value(item, "end_line") for item in items]
    valid = [value for value in values if value is not None]
    return max(valid) if valid else None


def _chunk_text_run(
    document: dict[str, Any],
    elements: list[dict[str, Any]],
    start_index: int,
    max_tokens: int,
    overlap_tokens: int,
) -> list[dict[str, Any]]:
    if not elements:
        return []

    # An approximate budget based on four characters per token.
    max_chars = max_tokens * 4
    overlap_chars = overlap_tokens * 4
    prepared: list[dict[str, Any]] = []
    for element in elements:
        text = element["text"]
        pieces = _split_long_text(text, max_chars=max_chars, overlap_chars=overlap_chars)
        for piece in pieces:
            prepared.append({**element, "text": piece})

    chunks: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    current_chars = 0
    current_overlap_blocks = 0
    chunk_index = start_index

    for element in prepared:
        element_chars = len(element["text"])
        if current and current_chars + element_chars + 2 > max_chars:
            body = "\n\n".join(item["text"] for item in current)
            chunks.append(
                _base_chunk(
                    document,
                    chunk_index,
                    "text",
                    body,
                    current[0]["heading_path"],
                    _min_line(current),
                    _max_line(current),
                    overlap_blocks=current_overlap_blocks,
                )
            )
            chunk_index += 1

            # Retain whole previous blocks as overlap when they fit the overlap budget.
            overlap: list[dict[str, Any]] = []
            overlap_chars_used = 0
            for previous in reversed(current):
                size = len(previous["text"]) + 2
                if overlap_chars_used + size > overlap_chars:
                    break
                overlap.insert(0, previous)
                overlap_chars_used += size
            current = overlap[:]
            current_chars = sum(len(item["text"]) + 2 for item in current)
            current_overlap_blocks = len(current)

        current.append(element)
        current_chars += element_chars + 2

    if current:
        body = "\n\n".join(item["text"] for item in current)
        chunks.append(
            _base_chunk(
                document,
                chunk_index,
                "text",
                body,
                current[0]["heading_path"],
                _min_line(current),
                _max_line(current),
                overlap_blocks=current_overlap_blocks,
            )
        )
    return chunks


def _group_table_rows(table_blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for block in table_blocks:
        line = _line_value(block, "start_line")
        if not rows or rows[-1]["line"] != line:
            rows.append({"line": line, "cells": []})
        rows[-1]["cells"].append(str(block.get("text", "")).strip())
    return rows


def _render_table_row(cells: list[str]) -> str:
    escaped = [cell.replace("|", "\\|").replace("\n", " ") for cell in cells]
    return "| " + " | ".join(escaped) + " |"


def _split_table_runs(table_blocks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Split adjacent table-cell runs when source lines indicate a new table.

    A Markdown table header is followed by its separator line, so the first
    header-to-data-row gap may be two source lines. Later rows in the same table
    are normally adjacent. A larger gap after two rows signals a new table.
    """
    runs: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    distinct_rows = 0
    previous_line: int | None = None
    for block in table_blocks:
        line = _line_value(block, "start_line")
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


def _chunk_table(
    document: dict[str, Any],
    table_blocks: list[dict[str, Any]],
    start_index: int,
    max_tokens: int,
) -> list[dict[str, Any]]:
    rows = _group_table_rows(table_blocks)
    if not rows:
        return []
    heading_path = _heading_path(table_blocks[0])
    header = rows[0]["cells"]
    header_line = rows[0]["line"]
    rendered_header = _render_table_row(header)
    separator = _render_table_row(["---"] * len(header))
    data_rows = rows[1:]
    if not data_rows:
        data_rows = []

    chunks: list[dict[str, Any]] = []
    current_rows: list[dict[str, Any]] = []
    chunk_index = start_index

    def emit(rows_to_emit: list[dict[str, Any]], include_header_line: bool) -> None:
        nonlocal chunk_index
        body_lines = [rendered_header, separator] + [
            _render_table_row(item["cells"]) for item in rows_to_emit
        ]
        body = "\n".join(body_lines)
        source_lines = [item["line"] for item in rows_to_emit if item["line"] is not None]
        if include_header_line and header_line is not None:
            source_lines.append(header_line)
        chunks.append(
            _base_chunk(
                document,
                chunk_index,
                "table",
                body,
                heading_path,
                min(source_lines) if source_lines else _min_line(table_blocks),
                max(source_lines) if source_lines else _max_line(table_blocks),
            )
        )
        chunks[-1]["table_header_line"] = header_line
        chunks[-1]["table_row_start_lines"] = [item["line"] for item in rows_to_emit]
        chunks[-1]["table_header_repeated"] = not include_header_line
        chunk_index += 1

    if not data_rows:
        emit([], include_header_line=True)
        return chunks

    first_chunk = True
    for row in data_rows:
        candidate_rows = current_rows + [row]
        body = "\n".join(
            [rendered_header, separator]
            + [_render_table_row(item["cells"]) for item in candidate_rows]
        )
        context_size = estimate_tokens(body) + estimate_tokens(document.get("title", "")) + 12
        if current_rows and context_size > max_tokens:
            emit(current_rows, include_header_line=first_chunk)
            first_chunk = False
            current_rows = [row]
        else:
            current_rows.append(row)
    if current_rows:
        emit(current_rows, include_header_line=first_chunk)
    return chunks


def _chunk_code(
    document: dict[str, Any],
    block: dict[str, Any],
    start_index: int,
    max_tokens: int,
) -> list[dict[str, Any]]:
    code = str(block.get("text", ""))
    info = str(block.get("info") or block.get("language") or "").strip()
    opening = f"```{info}".rstrip()
    lines = code.splitlines() or [""]
    chunks: list[dict[str, Any]] = []
    current_lines: list[str] = []
    chunk_index = start_index
    max_chars = max_tokens * 4
    source_start = _line_value(block, "start_line")
    source_end = _line_value(block, "end_line")

    def emit(lines_to_emit: list[str]) -> None:
        nonlocal chunk_index
        body = opening + "\n" + "\n".join(lines_to_emit) + "\n```"
        chunks.append(
            _base_chunk(
                document,
                chunk_index,
                "code",
                body,
                _heading_path(block),
                source_start,
                source_end,
            )
        )
        chunks[-1]["source_block_start_line"] = source_start
        chunks[-1]["source_block_end_line"] = source_end
        chunk_index += 1

    current_chars = len(opening) + 4
    for line in lines:
        if current_lines and current_chars + len(line) + 1 > max_chars:
            emit(current_lines)
            current_lines = []
            current_chars = len(opening) + 4
        current_lines.append(line)
        current_chars += len(line) + 1
    if current_lines:
        emit(current_lines)
    return chunks


def chunk_document(
    document: dict[str, Any],
    max_tokens: int = DEFAULT_MAX_ESTIMATED_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_ESTIMATED_TOKENS,
) -> list[dict[str, Any]]:
    """Convert one parsed document into ordered text, code, and table chunks."""
    if max_tokens < 50:
        raise ValueError("max_tokens must be at least 50")
    if overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ValueError("overlap_tokens must be >= 0 and smaller than max_tokens")

    content = document.get("content")
    if not isinstance(content, dict) or not isinstance(content.get("blocks"), list):
        raise ValueError("Parsed document must contain content.blocks as a list")

    output: list[dict[str, Any]] = []
    text_run: list[dict[str, Any]] = []
    next_index = 1

    def flush_text() -> None:
        nonlocal next_index, text_run
        if text_run:
            generated = _chunk_text_run(document, text_run, next_index, max_tokens, overlap_tokens)
            output.extend(generated)
            next_index += len(generated)
            text_run = []

    blocks = content["blocks"]
    position = 0
    while position < len(blocks):
        block = blocks[position]
        block_type = block.get("type")

        if block_type in TEXT_BLOCK_TYPES:
            text = _render_text_block(block)
            if text:
                element = {
                    "text": text,
                    "heading_path": _heading_path(block),
                    "start_line": _line_value(block, "start_line"),
                    "end_line": _line_value(block, "end_line"),
                    "block_type": block_type,
                }
                if text_run and text_run[-1]["heading_path"] != element["heading_path"]:
                    flush_text()
                text_run.append(element)
            position += 1
            continue

        if block_type == "table_cell":
            flush_text()
            table_blocks: list[dict[str, Any]] = []
            while position < len(blocks) and blocks[position].get("type") == "table_cell":
                table_blocks.append(blocks[position])
                position += 1
            for table_run in _split_table_runs(table_blocks):
                generated = _chunk_table(document, table_run, next_index, max_tokens)
                output.extend(generated)
                next_index += len(generated)
            continue

        if block_type == "code_block":
            flush_text()
            generated = _chunk_code(document, block, next_index, max_tokens)
            output.extend(generated)
            next_index += len(generated)
            position += 1
            continue

        # HTML comments are source-control/rendering markers, not retrieval content.
        # Preserve other unrecognized block content rather than silently dropping it.
        if block_type == "html_comment":
            position += 1
            continue
        raw_text = str(block.get("text", "")).strip()
        if raw_text:
            element = {
                "text": raw_text,
                "heading_path": _heading_path(block),
                "start_line": _line_value(block, "start_line"),
                "end_line": _line_value(block, "end_line"),
                "block_type": str(block_type or "unknown"),
            }
            if text_run and text_run[-1]["heading_path"] != element["heading_path"]:
                flush_text()
            text_run.append(element)
        position += 1

    flush_text()

    # Reassign indexes after all chunk types have been emitted and keep source order.
    for index, chunk in enumerate(output, start=1):
        chunk["chunk_index"] = index
        chunk["chunk_id"] = f"{document.get('document_id', 'unknown')}::chunk-{index:05d}"
    return output


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        value = json.load(file)
    if not isinstance(value, dict):
        raise ValueError("Parsed JSON root must be an object")
    return value


def run_batch(
    parsed_root: Path,
    output_root: Path,
    max_tokens: int = DEFAULT_MAX_ESTIMATED_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_ESTIMATED_TOKENS,
) -> dict[str, Any]:
    if not parsed_root.is_dir():
        raise FileNotFoundError(f"Parsed corpus directory not found: {parsed_root}")

    parsed_files = sorted(parsed_root.rglob("*.json"))
    if not parsed_files:
        raise FileNotFoundError(f"No parsed JSON documents found under: {parsed_root}")

    output_root.mkdir(parents=True, exist_ok=True)
    handles: dict[str, Any] = {}
    report: dict[str, Any] = {
        "report_version": 1,
        "parsed_root": str(parsed_root.resolve()),
        "output_root": str(output_root.resolve()),
        "max_estimated_tokens": max_tokens,
        "overlap_estimated_tokens": overlap_tokens,
        "token_count_method": "characters_divided_by_4_approximation; validate with embedding tokenizer later",
        "total_parsed_documents": len(parsed_files),
        "successful_documents": 0,
        "failed_documents": 0,
        "total_chunks": 0,
        "chunk_types": {},
        "documents_by_version": {},
        "oversized_chunks": [],
        "failures": [],
    }
    type_counts: Counter[str] = Counter()
    version_doc_counts: Counter[str] = Counter()
    version_chunk_counts: Counter[str] = Counter()

    try:
        for index, parsed_path in enumerate(parsed_files, start=1):
            try:
                document = _load_json(parsed_path)
                version = str(document.get("kubernetes_version", "unknown"))
                chunks = chunk_document(document, max_tokens=max_tokens, overlap_tokens=overlap_tokens)
                if not chunks:
                    raise ValueError("Document produced zero chunks")

                version_dir = output_root / "kubernetes" / f"v{version}"
                version_dir.mkdir(parents=True, exist_ok=True)
                output_path = version_dir / "chunks.jsonl"
                version_key = version
                if version_key not in handles:
                    handles[version_key] = output_path.open("w", encoding="utf-8", newline="\n")

                for chunk in chunks:
                    handles[version_key].write(json.dumps(chunk, ensure_ascii=False) + "\n")
                    type_counts[chunk["chunk_type"]] += 1
                    version_chunk_counts[version_key] += 1
                    if chunk["token_count_estimate"] > max_tokens:
                        report["oversized_chunks"].append(
                            {
                                "chunk_id": chunk["chunk_id"],
                                "document_id": chunk.get("document_id"),
                                "chunk_type": chunk["chunk_type"],
                                "token_count_estimate": chunk["token_count_estimate"],
                            }
                        )
                report["successful_documents"] += 1
                report["total_chunks"] += len(chunks)
                version_doc_counts[version_key] += 1

                if index % 25 == 0 or index == len(parsed_files):
                    print(
                        f"Progress: {index}/{len(parsed_files)} | "
                        f"Success: {report['successful_documents']} | "
                        f"Failed: {report['failed_documents']}"
                    )
            except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
                report["failed_documents"] += 1
                report["failures"].append({"parsed_path": str(parsed_path), "error": str(exc)})
    finally:
        for handle in handles.values():
            handle.close()

    report["chunk_types"] = dict(sorted(type_counts.items()))
    report["documents_by_version"] = {
        version: {
            "documents": version_doc_counts[version],
            "chunks": version_chunk_counts[version],
        }
        for version in sorted(version_doc_counts)
    }
    report_path = output_root / "chunking-evaluation-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\nChunking completed." if report["failed_documents"] == 0 else "\nChunking completed with failures.")
    print(f"Parsed documents: {report['total_parsed_documents']}")
    print(f"Successful: {report['successful_documents']}")
    print(f"Failed: {report['failed_documents']}")
    print(f"Total chunks: {report['total_chunks']}")
    print(f"Report: {report_path.resolve()}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create deterministic chunks from OpsPilot parsed Kubernetes documents.")
    parser.add_argument("--parsed-root", type=Path, default=DEFAULT_PARSED_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_ESTIMATED_TOKENS)
    parser.add_argument("--overlap-tokens", type=int, default=DEFAULT_OVERLAP_ESTIMATED_TOKENS)
    args = parser.parse_args(argv)
    try:
        report = run_batch(args.parsed_root, args.output, args.max_tokens, args.overlap_tokens)
        return 0 if report["failed_documents"] == 0 else 1
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
