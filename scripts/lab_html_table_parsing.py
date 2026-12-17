
import json
from pathlib import Path

from bs4 import BeautifulSoup


SOURCE_PATH = Path(
    "docs/corpus/raw/kubernetes/v1.37/"
    "concepts/security/pod-security-standards.md"
)

TARGET_CAPTION = "Restricted policy specification"


def find_table_source_lines(lines):
    """Find the HTML table containing the requested caption."""

    caption_index = next(
        (
            index
            for index, line in enumerate(lines)
            if TARGET_CAPTION.lower() in line.lower()
        ),
        None,
    )

    if caption_index is None:
        raise ValueError(f"Caption not found: {TARGET_CAPTION}")

    start_index = next(
        (
            index
            for index in range(caption_index, -1, -1)
            if "<table" in lines[index].lower()
        ),
        None,
    )

    if start_index is None:
        raise ValueError("Opening <table> tag not found.")

    end_index = next(
        (
            index
            for index in range(caption_index, len(lines))
            if "</table>" in lines[index].lower()
        ),
        None,
    )

    if end_index is None:
        raise ValueError("Closing </table> tag not found.")

    return start_index, end_index


def extract_cell(cell):
    """Extract cell content while preserving useful HTML structure."""

    return {
        "tag": cell.name,
        "colspan": int(cell.get("colspan", "1")),
        "text": cell.get_text(" ", strip=True),
        "paragraphs": [
            paragraph.get_text(" ", strip=True)
            for paragraph in cell.find_all("p")
        ],
        "list_items": [
            item.get_text(" ", strip=True)
            for item in cell.find_all("li")
        ],
        "code_values": [
            code.get_text(" ", strip=True)
            for code in cell.find_all("code")
        ],
    }


def main():
    if not SOURCE_PATH.exists():
        raise FileNotFoundError(SOURCE_PATH)

    source_text = SOURCE_PATH.read_text(encoding="utf-8")
    lines = source_text.splitlines()

    start_index, end_index = find_table_source_lines(lines)

    html_fragment = "\n".join(
        lines[start_index:end_index + 1]
    )

    soup = BeautifulSoup(html_fragment, "html.parser")
    table = soup.find("table")

    if table is None:
        raise ValueError("BeautifulSoup did not find the table.")

    caption = table.find("caption")
    caption_text = (
        caption.get_text(" ", strip=True)
        if caption
        else None
    )

    structured_rows = []

    for row in table.find_all("tr"):
        # Only get cells directly belonging to this row.
        cells = row.find_all(["th", "td"], recursive=False)

        if not cells:
            continue

        structured_rows.append(
            {
                "cells": [
                    extract_cell(cell)
                    for cell in cells
                ]
            }
        )

    # Basic correctness checks for this real Kubernetes table.
    assert len(structured_rows) > 1

    first_row_text = [
        cell["text"]
        for cell in structured_rows[0]["cells"]
    ]

    assert first_row_text == ["Control", "Policy"]

    all_cell_text = [
        cell["text"]
        for row in structured_rows
        for cell in row["cells"]
    ]

    assert any("Volume Types" in text for text in all_cell_text)
    assert any(
        "spec.volumes[*].configMap" in cell["code_values"]
        for row in structured_rows
        for cell in row["cells"]
    )

    has_colspan = any(
        cell["colspan"] > 1
        for row in structured_rows
        for cell in row["cells"]
    )

    assert has_colspan

    print("=" * 65)
    print("HTML TABLE PARSING EXPERIMENT")
    print("=" * 65)

    print(f"Source: {SOURCE_PATH}")
    print(f"Source lines: {start_index + 1}-{end_index + 1}")
    print(f"Caption: {caption_text}")
    print(f"Rows extracted: {len(structured_rows)}")

    print("\nFirst four structured rows:")

    preview = structured_rows[:4]

    print(
        json.dumps(
            preview,
            indent=2,
            ensure_ascii=False,
        )
    )

    print("\nValidation:")
    print("[PASS] Table found")
    print("[PASS] Rows extracted")
    print("[PASS] Header cells preserved")
    print("[PASS] Nested code values preserved")
    print("[PASS] Colspan preserved")

    print("\nHTML table parsing experiment completed.")


if __name__ == "__main__":
    main()
