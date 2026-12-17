"""Parse the official Kubernetes Markdown corpus into structured JSON.

Parser V2 responsibilities:
- Extract YAML front matter before parsing the Markdown body.
- Preserve manifest metadata and source-document line numbers.
- Extract Markdown headings and content blocks deterministically.
- Preserve Hugo shortcodes and HTML comments instead of deleting them.

This parser does not execute Hugo shortcodes or use an LLM.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from markdown_it import MarkdownIt


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = (
    PROJECT_ROOT
    / "docs"
    / "corpus"
    / "raw"
    / "kubernetes"
    / "v1.37"
    / "concepts"
    / "workloads"
    / "pods"
    / "pod-lifecycle.md"
)
DEFAULT_MANIFEST = PROJECT_ROOT / "docs" / "corpus" / "manifest.full.json"
DEFAULT_OUTPUT = (
    PROJECT_ROOT
    / "docs"
    / "corpus"
    / "parsed"
    / "kubernetes"
    / "v1.37"
    / "concepts"
    / "workloads"
    / "pods"
    / "pod-lifecycle.json"
)

FRONT_MATTER_DELIMITER_RE = re.compile(r"^\s*(?:---|\.\.\.)\s*$")
HEADING_ANCHOR_RE = re.compile(r"\s+\{#([^{}]+)\}\s*$")
SHORTCODE_RE = re.compile(
    r"\{\{\s*(?:<(?P<angle>.*?)>|%(?P<percent>.*?)%)\s*\}\}",
    re.DOTALL,
)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _json_safe(value: Any) -> Any:
    """Convert YAML values into JSON-compatible values without losing dates."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def extract_front_matter(markdown_text: str) -> tuple[dict[str, Any], str, int, dict[str, int] | None]:
    """Return (front_matter, markdown_body, removed_line_count, line_range).

    Front matter is recognized only when the first physical line is `---` and a
    closing `---` or `...` line exists. If those conditions are not met, the
    original text is treated as ordinary Markdown.
    """
    lines = markdown_text.splitlines(keepends=True)
    if not lines:
        return {}, markdown_text, 0, None

    first_line = lines[0].lstrip("\ufeff").rstrip("\r\n")
    if first_line.strip() != "---":
        return {}, markdown_text, 0, None

    closing_index: int | None = None
    for index in range(1, len(lines)):
        candidate = lines[index].rstrip("\r\n")
        if FRONT_MATTER_DELIMITER_RE.fullmatch(candidate):
            closing_index = index
            break

    if closing_index is None:
        # An opening horizontal rule without a closing delimiter is not enough
        # evidence to classify the beginning of the file as front matter.
        return {}, markdown_text, 0, None

    yaml_text = "".join(lines[1:closing_index])
    try:
        loaded = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML front matter: {exc}") from exc

    if loaded is None:
        front_matter: dict[str, Any] = {}
    elif isinstance(loaded, dict):
        front_matter = _json_safe(loaded)
    else:
        raise ValueError("YAML front matter must contain a mapping of keys and values")

    removed_line_count = closing_index + 1
    body = "".join(lines[removed_line_count:])
    line_range = {"start_line": 1, "end_line": removed_line_count}
    return front_matter, body, removed_line_count, line_range


def load_manifest(manifest_path: Path) -> list[dict[str, Any]]:
    """Load document metadata from the full corpus manifest."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    with manifest_path.open("r", encoding="utf-8") as file:
        manifest = json.load(file)

    documents = manifest.get("documents") if isinstance(manifest, dict) else None
    if not isinstance(documents, list):
        raise ValueError(
            f"Manifest must be a JSON object with a 'documents' list: {manifest_path}"
        )

    return [item for item in documents if isinstance(item, dict)]


def _normalize_path(path_value: str | Path) -> str:
    """Normalize Windows/POSIX path separators for manifest matching."""
    return str(path_value).replace("\\", "/").lstrip("./").casefold()


def _project_relative_path(input_path: Path) -> str:
    resolved_path = input_path.resolve()
    try:
        return _normalize_path(resolved_path.relative_to(PROJECT_ROOT.resolve()))
    except ValueError:
        return _normalize_path(input_path)


def find_document_metadata(
    input_path: Path, manifest_documents: list[dict[str, Any]]
) -> dict[str, Any]:
    """Find the manifest row whose local_path matches the input document."""
    wanted_path = _project_relative_path(input_path)
    for document in manifest_documents:
        local_path = document.get("local_path")
        if isinstance(local_path, str) and _normalize_path(local_path) == wanted_path:
            return dict(document)

    raise ValueError(
        "The input Markdown file was not found in the manifest by local_path: "
        f"{input_path} (normalized path: {wanted_path})"
    )


def _line_range(token: Any, line_offset: int, fallback_token: Any | None = None) -> dict[str, int] | None:
    """Convert markdown-it's zero-based [start, end) map to original 1-based lines."""
    token_map = getattr(token, "map", None)
    if token_map is None and fallback_token is not None:
        token_map = getattr(fallback_token, "map", None)
    if not token_map or len(token_map) != 2:
        return None

    return {
        "start_line": int(token_map[0]) + line_offset + 1,
        "end_line": int(token_map[1]) + line_offset,
    }


def _extract_shortcodes(text: str) -> list[dict[str, str]]:
    """Identify Hugo shortcode syntax while leaving its original text untouched."""
    found: list[dict[str, str]] = []
    for match in SHORTCODE_RE.finditer(text):
        body = match.group("angle")
        syntax = "angle"
        if body is None:
            body = match.group("percent") or ""
            syntax = "percent"

        body = body.strip()
        name = body.split(maxsplit=1)[0] if body else "unknown"
        found.append(
            {
                "name": name,
                "syntax": syntax,
                "raw": match.group(0),
            }
        )
    return found


def _heading_text(raw_text: str) -> tuple[str, str | None]:
    """Remove a trailing explicit `{#anchor}` from display text, retaining ID."""
    cleaned = raw_text.strip()
    match = HEADING_ANCHOR_RE.search(cleaned)
    if not match:
        return cleaned, None
    anchor_id = match.group(1).strip()
    return cleaned[: match.start()].rstrip(), anchor_id


def _heading_path_for(level: int, text: str, stack: list[tuple[int, str]]) -> list[str]:
    while stack and stack[-1][0] >= level:
        stack.pop()
    stack.append((level, text))
    return [heading_text for _, heading_text in stack]


def _classify_inline_block(text: str, open_tokens: list[Any]) -> str:
    """Classify inline content using its surrounding Markdown container tokens."""
    active_types = [token.type for token in open_tokens]
    if "th_open" in active_types or "td_open" in active_types:
        return "table_cell"
    if "list_item_open" in active_types:
        return "list_item"
    if SHORTCODE_RE.fullmatch(text.strip()):
        return "hugo_shortcode"
    if text.strip() and HTML_COMMENT_RE.fullmatch(text.strip()):
        return "html_comment"
    return "paragraph"


def parse_markdown(markdown_text: str, line_offset: int = 0) -> dict[str, Any]:
    """Parse Markdown into heading and block records.

    `line_offset` is the number of source lines removed before Markdown parsing
    (normally the number of YAML front-matter lines).
    """
    parser = MarkdownIt("commonmark").enable("table").enable("strikethrough")
    tokens = parser.parse(markdown_text)

    headings: list[dict[str, Any]] = []
    blocks: list[dict[str, Any]] = []
    heading_stack: list[tuple[int, str]] = []
    current_heading_path: list[str] = []
    open_tokens: list[Any] = []
    heading_inline_indices: set[int] = set()

    # First pass: capture headings and remember their inline tokens so heading
    # text is not also emitted as a content paragraph.
    for index, token in enumerate(tokens):
        if token.type != "heading_open":
            continue

        inline_index = index + 1
        while inline_index < len(tokens) and tokens[inline_index].type != "inline":
            if tokens[inline_index].type.endswith("_open"):
                break
            inline_index += 1

        if inline_index >= len(tokens) or tokens[inline_index].type != "inline":
            continue

        inline_token = tokens[inline_index]
        level = int(token.tag[1:]) if token.tag.startswith("h") else 1
        raw_text = inline_token.content.strip()
        display_text, anchor_id = _heading_text(raw_text)
        current_heading_path = _heading_path_for(level, display_text, heading_stack)
        record: dict[str, Any] = {
            "level": level,
            "text": display_text,
            "raw_text": raw_text,
            "heading_path": list(current_heading_path),
        }
        if anchor_id:
            record["anchor_id"] = anchor_id
        source_range = _line_range(token, line_offset)
        if source_range:
            record.update(source_range)
        headings.append(record)
        heading_inline_indices.add(inline_index)

    # Second pass: capture code, HTML, paragraphs, list items and table cells.
    # Update the active heading path as we move through the token stream so
    # each block receives the heading context that was active at its location.
    open_tokens = []
    current_heading_path = []
    heading_by_token_index = {}
    for heading in headings:
        # Match heading records to heading_open tokens by their original source
        # start line and level. Source line numbers are unique for these blocks.
        heading_by_token_index_key = (heading.get("start_line"), heading["level"])
        heading_by_token_index[heading_by_token_index_key] = heading

    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            source_range = _line_range(token, line_offset)
            lookup_key = (
                source_range.get("start_line") if source_range else None,
                int(token.tag[1:]) if token.tag.startswith("h") else 1,
            )
            matching_heading = heading_by_token_index.get(lookup_key)
            if matching_heading:
                current_heading_path = list(matching_heading["heading_path"])
            continue

        if token.type == "heading_close":
            continue

        if token.type.endswith("_open"):
            open_tokens.append(token)
            continue
        if token.type.endswith("_close"):
            # Pop the matching opening token and any malformed nested leftovers.
            expected_open = token.type[:-6] + "_open"
            for stack_index in range(len(open_tokens) - 1, -1, -1):
                if open_tokens[stack_index].type == expected_open:
                    del open_tokens[stack_index:]
                    break
            continue

        if token.type in {"fence", "code_block"}:
            info = (getattr(token, "info", "") or "").strip()
            language = info.split(maxsplit=1)[0] if info else None
            block: dict[str, Any] = {
                "type": "code_block",
                "text": token.content,
                "heading_path": list(current_heading_path),
                "info": info,
            }
            if language:
                block["language"] = language
            source_range = _line_range(token, line_offset)
            if source_range:
                block.update(source_range)
            blocks.append(block)
            continue

        if token.type == "html_block":
            raw_html = token.content
            is_comment = bool(HTML_COMMENT_RE.fullmatch(raw_html.strip()))
            block = {
                "type": "html_comment" if is_comment else "html_block",
                "text": raw_html,
                "heading_path": list(current_heading_path),
            }
            source_range = _line_range(token, line_offset)
            if source_range:
                block.update(source_range)
            blocks.append(block)
            continue

        if token.type == "inline" and index not in heading_inline_indices:
            content = token.content
            block_type = _classify_inline_block(content, open_tokens)
            block = {
                "type": block_type,
                "text": content,
                "heading_path": list(current_heading_path),
            }
            shortcodes = _extract_shortcodes(content)
            if shortcodes:
                block["shortcodes"] = shortcodes

            # Inline tokens normally have no source map. Use the nearest mapped
            # enclosing block token (usually paragraph_open or tr_open).
            fallback = next(
                (parent for parent in reversed(open_tokens) if getattr(parent, "map", None)),
                None,
            )
            source_range = _line_range(token, line_offset, fallback)
            if source_range:
                block.update(source_range)
            blocks.append(block)

    return {"headings": headings, "blocks": blocks}


def build_parsed_document(input_path: Path, metadata: dict[str, Any]) -> dict[str, Any]:
    """Read one Markdown document and combine parsed content with metadata."""
    markdown_text = input_path.read_text(encoding="utf-8-sig")
    front_matter, markdown_body, line_offset, front_matter_range = extract_front_matter(
        markdown_text
    )
    parsed_content = parse_markdown(markdown_body, line_offset=line_offset)

    title = front_matter.get("title")
    if not isinstance(title, str) or not title.strip():
        first_h1 = next(
            (heading["text"] for heading in parsed_content["headings"] if heading["level"] == 1),
            None,
        )
        title = first_h1 or metadata.get("topic") or input_path.stem

    document: dict[str, Any] = dict(metadata)
    document["front_matter"] = front_matter
    if front_matter_range:
        document["front_matter_line_range"] = front_matter_range
    document["title"] = title.strip() if isinstance(title, str) else str(title)
    document["content"] = parsed_content
    return document


def main(argv: list[str] | None = None) -> int:
    argument_parser = argparse.ArgumentParser(
        description="Parse one Kubernetes Markdown corpus document into JSON."
    )
    argument_parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    argument_parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    argument_parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = argument_parser.parse_args(argv)

    try:
        input_path = args.input.resolve()
        if not input_path.is_file():
            raise FileNotFoundError(f"Input Markdown file not found: {input_path}")

        manifest_documents = load_manifest(args.manifest)
        metadata = find_document_metadata(input_path, manifest_documents)
        parsed_document = build_parsed_document(input_path, metadata)

        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="\n") as file:
            json.dump(parsed_document, file, ensure_ascii=False, indent=2)
            file.write("\n")

        headings = parsed_document["content"]["headings"]
        blocks = parsed_document["content"]["blocks"]
        print("Parsing completed successfully.")
        print(f"Document: {parsed_document.get('document_id', input_path.stem)}")
        print(f"Title: {parsed_document['title']}")
        print(f"Kubernetes version: {parsed_document.get('kubernetes_version', 'unknown')}")
        print(f"Headings: {len(headings)}")
        print(f"Blocks: {len(blocks)}")
        print(f"Output: {args.output.resolve()}")
        return 0

    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
