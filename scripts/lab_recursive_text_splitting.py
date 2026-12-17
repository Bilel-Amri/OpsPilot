
"""OpsPilot Lab: understand LangChain recursive text splitting.

This experiment:
1. Loads a real oversized text chunk.
2. Excludes HTML table examples from this text-only lesson.
3. Separates the document context from its content.
4. Uses LangChain with the BGE tokenizer.
5. Measures the final chunks with special tokens included.

No existing OpsPilot data is modified.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from transformers import AutoTokenizer
from langchain_text_splitters import RecursiveCharacterTextSplitter


PROJECT_ROOT = Path(__file__).resolve().parents[1]

CHUNK_FILES = [
    PROJECT_ROOT / "docs/corpus/chunks/kubernetes/v1.36/chunks.jsonl",
    PROJECT_ROOT / "docs/corpus/chunks/kubernetes/v1.37/chunks.jsonl",
]

MODEL_NAME = "BAAI/bge-small-en-v1.5"

TARGET_MAX_TOKENS = 480
OVERLAP_TOKENS = 60

# Do not use an HTML table for this text-only lesson.
HTML_TABLE_PATTERN = re.compile(
    r"</?(?:table|tr|td|th)\b",
    re.IGNORECASE,
)


def count_actual_tokens(
    tokenizer: Any,
    text: str,
) -> int:
    """Count model tokens, including the model's special tokens."""
    content_tokens = len(
        tokenizer.tokenize(text)
    )

    special_tokens = tokenizer.num_special_tokens_to_add(
        pair=False
    )

    return content_tokens + special_tokens


def find_example(
    tokenizer: Any,
) -> tuple[dict[str, Any], int] | None:
    """Find the largest oversized text chunk without an HTML table."""
    best_record = None
    best_count = 0

    for path in CHUNK_FILES:
        if not path.is_file():
            raise FileNotFoundError(path)

        print(f"Searching: {path}")

        with path.open("r", encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue

                record = json.loads(line)

                if record.get("chunk_type") != "text":
                    continue

                text = record.get("text", "")

                if HTML_TABLE_PATTERN.search(text):
                    continue

                actual_count = count_actual_tokens(
                    tokenizer,
                    text,
                )

                if (
                    actual_count > 512
                    and actual_count > best_count
                ):
                    best_record = record
                    best_count = actual_count

    if best_record is None:
        return None

    return best_record, best_count


def main() -> int:
    # --------------------------------------------------
    # STEP 1: Load the BGE tokenizer
    # --------------------------------------------------

    print("=" * 65)
    print("OPS PILOT - RECURSIVE TEXT SPLITTING LAB")
    print("=" * 65)

    print("\nLoading BGE tokenizer...")

    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME,
        use_fast=True,
    )

    print("Model:", MODEL_NAME)
    print("Maximum model length: 512")

    # --------------------------------------------------
    # STEP 2: Find a real oversized text chunk
    # --------------------------------------------------

    print("\nFinding a real oversized text example...")

    result = find_example(tokenizer)

    if result is None:
        print("No suitable oversized text example was found.")
        return 1

    record, original_token_count = result

    print("\nSELECTED DOCUMENT")
    print("-" * 65)

    print("Document:", record["document_id"])
    print("Version:", record["kubernetes_version"])
    print("Title:", record["title"])
    print("Chunk ID:", record["chunk_id"])
    print("Original line range:",
          record["start_line"], "-", record["end_line"])
    print("Original BGE token count:", original_token_count)

    # --------------------------------------------------
    # STEP 3: Separate context from content
    # --------------------------------------------------

    # The original chunk begins with document context.
    # We will repeat that context in every resulting chunk.

    parts = record["text"].split("\n\n", 1)

    if len(parts) != 2:
        raise ValueError("Could not separate context from content.")

    context, body = parts

    print("\nDOCUMENT CONTEXT")
    print("-" * 65)
    print(context)

    print("\nCONTENT PREVIEW")
    print("-" * 65)
    print(body[:600])

    # --------------------------------------------------
    # STEP 4: Calculate the available content budget
    # --------------------------------------------------

    context_tokens = count_actual_tokens(
        tokenizer,
        context,
    )

    # Leave extra room for special-token and boundary
    # differences when the context and body are combined.

    safety_margin = 8

    content_budget = (
        TARGET_MAX_TOKENS
        - context_tokens
        - safety_margin
    )

    if content_budget <= 0:
        raise ValueError(
            "Document context leaves no available content budget."
        )

    effective_overlap = min(
        OVERLAP_TOKENS,
        content_budget // 4,
    )

    print("\nTOKEN BUDGET")
    print("-" * 65)

    print("Target complete chunk:", TARGET_MAX_TOKENS)
    print("Context tokens:", context_tokens)
    print("Safety margin:", safety_margin)
    print("Available body tokens:", content_budget)
    print("Overlap tokens:", effective_overlap)

    # --------------------------------------------------
    # STEP 5: Create the LangChain recursive splitter
    # --------------------------------------------------

    splitter = (
        RecursiveCharacterTextSplitter
        .from_huggingface_tokenizer(
            tokenizer=tokenizer,
            chunk_size=content_budget,
            chunk_overlap=effective_overlap,
            separators=["\n\n", "\n", " ", ""],
            keep_separator="end",
        )
    )

    # --------------------------------------------------
    # STEP 6: Split the original content
    # --------------------------------------------------

    pieces = splitter.split_text(body)

    print("\nSPLITTING RESULT")
    print("-" * 65)
    print("Original BGE tokens:", original_token_count)
    print("Generated pieces:", len(pieces))

    # --------------------------------------------------
    # STEP 7: Reattach context and validate every chunk
    # --------------------------------------------------

    print("\nGENERATED CHUNKS")
    print("-" * 65)

    all_valid = True

    for index, piece in enumerate(pieces, start=1):

        final_text = context + "\n\n" + piece

        actual_tokens = count_actual_tokens(
            tokenizer,
            final_text,
        )

        valid = actual_tokens <= TARGET_MAX_TOKENS

        if not valid:
            all_valid = False

        print(f"\nChunk {index}")
        print("Actual tokens:", actual_tokens)
        print("Characters:", len(final_text))
        print("Within target:", valid)
        print("Full piece:\n" + piece)
    # --------------------------------------------------
    # STEP 8: Final experiment summary
    # --------------------------------------------------

    print("\n" + "=" * 65)
    print("EXPERIMENT SUMMARY")
    print("=" * 65)

    print("Original tokens:", original_token_count)
    print("Original chunks: 1")
    print("New chunks:", len(pieces))
    print("All chunks within target:", all_valid)

    if not all_valid:
        print(
            "\nSome chunks exceed the final target. "
            "They need further splitting."
        )
        return 1

    print("\nExperiment completed successfully.")
    print("No existing corpus data was modified.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
