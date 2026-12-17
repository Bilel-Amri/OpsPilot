"""Inspect HTML table rows using the same rendering and token counting as V2.

This is a diagnostic tool only. It does not modify parsed documents or chunks.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml
from bs4 import BeautifulSoup
from transformers import AutoTokenizer

from chunk_corpus_v2 import (
    _context_prefix,
    _html_top_level_row_ranges,
    _is_html_header_row,
    _render_html_cell,
    count_tokens,
    load_config,
)


def inspect_document(document_path: Path, config_path: Path) -> int:
    if not document_path.is_file():
        raise FileNotFoundError(f"Parsed JSON not found: {document_path}")

    config = load_config(config_path)
    tokenizer = AutoTokenizer.from_pretrained(
        config["tokenizer"]["model_name"],
        local_files_only=bool(config["tokenizer"].get("local_files_only", True)),
    )
    target = config["limits"]["target_tokens"]

    document = json.loads(document_path.read_text(encoding="utf-8"))
    blocks = document.get("content", {}).get("blocks", [])
    block_number = 0
    table_count = 0
    oversized_count = 0

    print(f"Document: {document.get('document_id', document_path.name)}")
    print(f"Tokenizer: {config['tokenizer']['model_name']}")
    print(f"Target: {target} tokens")

    for block in blocks:
        if block.get("type") != "html_block":
            continue
        raw_html = str(block.get("text", ""))
        soup = BeautifulSoup(raw_html, config.get("html", {}).get("parser", "html.parser"))
        tables = soup.find_all("table")
        if not tables:
            continue

        block_number += 1
        block_start = block.get("start_line")
        block_end = block.get("end_line")
        block_ranges = _html_top_level_row_ranges(raw_html, block_start)
        range_cursor = 0
        print("\n" + "=" * 78)
        print(
            f"HTML block {block_number}: source lines {block_start}-{block_end}; "
            f"tables={len(tables)}; heading={' > '.join(block.get('heading_path', []))}"
        )

        for table_index, table in enumerate(tables, start=1):
            rows = [
                row for row in table.find_all("tr")
                if row.find_parent("table") is table
            ]
            these_ranges = block_ranges[range_cursor:range_cursor + len(rows)]
            range_cursor += len(rows)
            row_cells = [row.find_all(["th", "td"], recursive=False) for row in rows]
            row_cells = [cells for cells in row_cells if cells]
            if not row_cells:
                continue

            caption_tag = table.find("caption", recursive=False)
            caption = (
                caption_tag.get_text(" ", strip=True)
                if caption_tag is not None else "Untitled HTML table"
            )
            first_is_header = _is_html_header_row(row_cells[0])
            if first_is_header:
                headers = [_render_html_cell(cell) for cell in row_cells[0]]
                data_rows = row_cells[1:]
                source_row_indices = list(range(1, len(row_cells)))
            else:
                headers = []
                data_rows = row_cells
                source_row_indices = list(range(len(row_cells)))

            notes: list[str] = []
            prepared: list[dict[str, Any]] = []
            for cells, row_index in zip(data_rows, source_row_indices):
                source_range = (
                    these_ranges[row_index]
                    if row_index < len(these_ranges)
                    else (block_start, block_end)
                )
                if len(cells) == 1 and len(headers) > 1:
                    note = _render_html_cell(cells[0])
                    if note:
                        notes.append(note)
                    continue
                values = [_render_html_cell(cell) for cell in cells]
                if values and any(values):
                    prepared.append({
                        "row_number": row_index + 1,
                        "source_range": source_range,
                        "cells": values,
                    })

            context = [f"HTML table: {caption}"]
            context.extend(f"Shared table context: {note}" for note in notes)
            if headers:
                context.append("Columns: " + " | ".join(headers))
            table_context = "\n".join(context)
            prefix = _context_prefix(document, block.get("heading_path", []))

            print(f"\nTable {table_index}: {caption}")
            print(f"Rows: {len(rows)}; data records: {len(prepared)}; headers: {headers}")
            if notes:
                print(f"Shared notes: {notes}")

            for record in prepared:
                cells = record["cells"]
                if len(headers) == 2 and len(cells) >= 2:
                    rendered_record = (
                        f"{headers[0]}: {cells[0]}\n"
                        f"{headers[1]}:\n{cells[1]}"
                    )
                elif headers and len(cells) == len(headers):
                    rendered_record = "\n".join(
                        f"{header}: {value}"
                        for header, value in zip(headers, cells)
                    )
                else:
                    rendered_record = " | ".join(cells)

                complete = f"{prefix}\n\n{table_context}\n\n{rendered_record}"
                tokens = count_tokens(tokenizer, complete)
                start, end = record["source_range"]
                status = "OVERSIZED" if tokens > target else "OK"
                if tokens > target:
                    oversized_count += 1
                print(
                    f"  Row {record['row_number']}: lines {start}-{end}; "
                    f"{tokens} tokens; {status}; control/cell1={cells[0][:180]!r}"
                )
                if tokens > target:
                    print("  --- FULL RENDERED ROW ---")
                    print(rendered_record)
                    print("  --- END ROW ---")
            table_count += 1

    print("\n" + "=" * 78)
    print(f"HTML tables inspected: {table_count}")
    print(f"Oversized data rows: {oversized_count}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--document", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path("configs/chunking.yaml"))
    args = parser.parse_args()
    try:
        return inspect_document(args.document, args.config)
    except (OSError, ValueError, KeyError, yaml.YAMLError) as exc:
        parser.exit(1, f"ERROR: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
