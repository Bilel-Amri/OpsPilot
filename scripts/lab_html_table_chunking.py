import re
from pathlib import Path

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag
from transformers import AutoTokenizer


SOURCE_PATH = Path(
    "docs/corpus/raw/kubernetes/v1.37/"
    "concepts/security/pod-security-standards.md"
)

MODEL_ID = "BAAI/bge-small-en-v1.5"
MAX_TOKENS = 480
TARGET_CAPTION = "Restricted policy specification"


def clean_text(value):
    return re.sub(r"\s+", " ", value).strip()


def render_inline(node):
    """Preserve inline code formatting and readable text."""

    if isinstance(node, NavigableString):
        return str(node)

    if not isinstance(node, Tag):
        return ""

    if node.name == "code":
        value = clean_text(node.get_text(" ", strip=True))
        return f"`{value}`"

    if node.name == "a":
        return clean_text(node.get_text(" ", strip=True))

    return "".join(render_inline(child) for child in node.children)


def render_cell(cell):
    """Preserve the order of paragraphs, lists and text."""

    blocks = []

    for child in cell.children:

        if isinstance(child, NavigableString):
            value = clean_text(str(child))

            if value:
                blocks.append(value)

            continue

        if not isinstance(child, Tag):
            continue

        if child.name in ("ul", "ol"):
            for item in child.find_all("li", recursive=False):
                value = clean_text(render_inline(item))

                if value:
                    blocks.append(f"- {value}")

        else:
            value = clean_text(render_inline(child))

            if value:
                blocks.append(value)

    return "\n".join(blocks)


def extract_table():
    """Extract the target HTML table from the raw Markdown."""

    if not SOURCE_PATH.exists():
        raise FileNotFoundError(SOURCE_PATH)

    lines = SOURCE_PATH.read_text(encoding="utf-8").splitlines()

    caption_index = next(
        (
            index
            for index, line in enumerate(lines)
            if TARGET_CAPTION.lower() in line.lower()
        ),
        None,
    )

    if caption_index is None:
        raise ValueError("Target caption not found.")

    start_index = next(
        (
            index
            for index in range(caption_index, -1, -1)
            if "<table" in lines[index].lower()
        ),
        None,
    )

    end_index = next(
        (
            index
            for index in range(caption_index, len(lines))
            if "</table>" in lines[index].lower()
        ),
        None,
    )

    if start_index is None or end_index is None:
        raise ValueError("Could not locate complete HTML table.")

    html = "\n".join(lines[start_index:end_index + 1])

    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")

    if table is None:
        raise ValueError("BeautifulSoup did not find the table.")

    caption = table.find("caption")

    caption_text = (
        caption.get_text(" ", strip=True)
        if caption
        else TARGET_CAPTION
    )

    rows = table.find_all("tr")

    if not rows:
        raise ValueError("No table rows found.")

    header_cells = rows[0].find_all(
        ["th", "td"],
        recursive=False,
    )

    headers = [
        render_cell(cell)
        for cell in header_cells
    ]

    if not headers:
        raise ValueError("Table header is empty.")

    records = []
    context_notes = []

    for row_index, row in enumerate(rows[1:], start=2):

        cells = row.find_all(
            ["th", "td"],
            recursive=False,
        )

        if not cells:
            continue

        # A single cell spanning all columns is a shared table note.
        if len(cells) == 1 and int(
            cells[0].get("colspan", "1")
        ) > 1:
            context_notes.append(render_cell(cells[0]))
            continue

        values = [render_cell(cell) for cell in cells]

        if len(values) < 2:
            raise ValueError(
                f"Unexpected row structure at row {row_index}."
            )

        records.append(
            {
                "row_number": row_index,
                "control": values[0],
                "policy": values[1],
            }
        )

    return caption_text, headers, context_notes, records, (
        start_index + 1,
        end_index + 1,
    )


def format_table_context(caption, headers, notes):
    """Create context repeated in every resulting chunk."""

    parts = [
        f"Table: {caption}",
    ]

    for note in notes:
        parts.append(f"Shared policy context: {note}")

    parts.append("Columns: " + " | ".join(headers))

    return "\n".join(parts)


def format_record(record):
    """Keep the control and its policy connected."""

    return (
        f"Control: {record['control']}\n"
        f"Policy:\n{record['policy']}"
    )


def count_tokens(tokenizer, text):
    """Count actual BGE tokens, including special tokens."""

    result = tokenizer(
        text,
        add_special_tokens=True,
        truncation=False,
    )

    return len(result["input_ids"])


def build_chunks(tokenizer, context, records):
    """Pack complete rows without exceeding the token target."""

    chunks = []
    current_records = []

    for record in records:

        candidate_records = current_records + [record]

        candidate_text = (
            context
            + "\n\n"
            + "\n\n".join(
                format_record(item)
                for item in candidate_records
            )
        )

        candidate_tokens = count_tokens(
            tokenizer,
            candidate_text,
        )

        if candidate_tokens <= MAX_TOKENS:
            current_records.append(record)
            continue

        # Save the previous valid chunk.
        if current_records:
            current_text = (
                context
                + "\n\n"
                + "\n\n".join(
                    format_record(item)
                    for item in current_records
                )
            )

            chunks.append(
                {
                    "records": current_records,
                    "text": current_text,
                    "tokens": count_tokens(
                        tokenizer,
                        current_text,
                    ),
                }
            )

            current_records = []

        # Check whether this individual row fits.
        single_text = (
            context
            + "\n\n"
            + format_record(record)
        )

        single_tokens = count_tokens(
            tokenizer,
            single_text,
        )

        if single_tokens > MAX_TOKENS:
            raise ValueError(
                f"Row {record['row_number']} requires "
                f"{single_tokens} tokens. "
                "Semantic row splitting is required."
            )

        current_records.append(record)

    if current_records:
        final_text = (
            context
            + "\n\n"
            + "\n\n".join(
                format_record(item)
                for item in current_records
            )
        )

        chunks.append(
            {
                "records": current_records,
                "text": final_text,
                "tokens": count_tokens(
                    tokenizer,
                    final_text,
                ),
            }
        )

    return chunks


def main():

    print("=" * 65)
    print("HTML TABLE CHUNKING EXPERIMENT")
    print("=" * 65)

    print("\nLoading BGE tokenizer from local cache...")

    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_ID,
        local_files_only=True,
    )

    caption, headers, notes, records, source_range = (
        extract_table()
    )

    print(f"\nSource lines: {source_range[0]}-{source_range[1]}")
    print(f"Caption: {caption}")
    print(f"Headers: {headers}")
    print(f"Shared notes: {notes}")
    print(f"Data rows: {len(records)}")

    context = format_table_context(
        caption,
        headers,
        notes,
    )

    print("\nIndividual row token counts:")

    for record in records:
        candidate = (
            context
            + "\n\n"
            + format_record(record)
        )

        tokens = count_tokens(tokenizer, candidate)

        print(
            f"Row {record['row_number']}: "
            f"{record['control']} "
            f"-> {tokens} tokens"
        )

    chunks = build_chunks(
        tokenizer,
        context,
        records,
    )

    print("\nGenerated chunks:")

    for index, chunk in enumerate(chunks, start=1):

        row_numbers = [
            record["row_number"]
            for record in chunk["records"]
        ]

        print(
            f"\nChunk {index}: "
            f"{chunk['tokens']} tokens | "
            f"source table rows: {row_numbers}"
        )

        print("-" * 65)
        print(chunk["text"])

    # Validate token limits.
    assert all(
        chunk["tokens"] <= MAX_TOKENS
        for chunk in chunks
    )

    # Validate every data row appears exactly once.
    processed_rows = [
        record["row_number"]
        for chunk in chunks
        for record in chunk["records"]
    ]

    expected_rows = [
        record["row_number"]
        for record in records
    ]

    assert processed_rows == expected_rows

    print("\nValidation:")
    print("[PASS] Every data row preserved")
    print("[PASS] No row duplicated or omitted")
    print("[PASS] Table context repeated")
    print("[PASS] Column headers repeated")
    print("[PASS] Every chunk is within 480 BGE tokens")

    print("\nHTML table chunking experiment completed.")


if __name__ == "__main__":
    main()