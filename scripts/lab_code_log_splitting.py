
"""OpsPilot Lab: token-aware code and log line splitting.

Uses a real Kubernetes seccomp audit-log example.

The experiment:
1. Loads the existing parsed document.
2. Finds its audit-log code block.
3. Groups complete lines using the BGE tokenizer.
4. Checks the original source line references.
5. Verifies that no line is lost or duplicated.

No existing corpus files are modified.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from transformers import AutoTokenizer


ROOT = Path(__file__).resolve().parents[1]

VERSION = "1.37"

MODEL_NAME = "BAAI/bge-small-en-v1.5"

TARGET_TOKENS = 480

PARSED_PATH = (
    ROOT / "docs/corpus/parsed/kubernetes/v1.37/"
    "tutorials/security/seccomp.json"
)

RAW_PATH = (
    ROOT / "docs/corpus/raw/kubernetes/v1.37/"
    "tutorials/security/seccomp.md"
)


def count_tokens(tokenizer: Any, text: str) -> int:
    """Count tokenizer pieces plus the model's special tokens."""
    return (
        len(tokenizer.tokenize(text))
        + tokenizer.num_special_tokens_to_add(pair=False)
    )


def render_code_chunk(
    context: str,
    info: str,
    lines: list[str],
) -> str:
    """Render the complete embedding input for a code chunk."""
    opening_fence = f"```{info}".rstrip()

    code = "\n".join(lines)

    return (
        f"{context}\n\n"
        f"{opening_fence}\n"
        f"{code}\n"
        f"```"
    )


def split_complete_lines(
    lines: list[str],
    context: str,
    info: str,
    tokenizer: Any,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Greedily group complete lines within the token budget.

    If one individual line exceeds the budget, preserve it as an
    oversized atomic record and report its index for investigation.
    """
    chunks: list[dict[str, Any]] = []
    oversized_line_indexes: list[int] = []

    current_lines: list[str] = []
    current_indexes: list[int] = []

    for line_index, line in enumerate(lines):
        candidate_lines = current_lines + [line]

        candidate_text = render_code_chunk(
            context,
            info,
            candidate_lines,
        )

        candidate_tokens = count_tokens(
            tokenizer,
            candidate_text,
        )

        # If the candidate is too large, close the previous chunk.
        if current_lines and candidate_tokens > TARGET_TOKENS:
            previous_text = render_code_chunk(
                context,
                info,
                current_lines,
            )

            chunks.append(
                {
                    "text": previous_text,
                    "line_indexes": current_indexes[:],
                    "token_count": count_tokens(
                        tokenizer,
                        previous_text,
                    ),
                }
            )

            current_lines = []
            current_indexes = []

        # Validate the individual line with full chunk context.
        single_line_text = render_code_chunk(
            context,
            info,
            [line],
        )

        single_line_tokens = count_tokens(
            tokenizer,
            single_line_text,
        )

        if single_line_tokens > TARGET_TOKENS:
            oversized_line_indexes.append(line_index)

        current_lines.append(line)
        current_indexes.append(line_index)

    # Emit the final group.
    if current_lines:
        final_text = render_code_chunk(
            context,
            info,
            current_lines,
        )

        chunks.append(
            {
                "text": final_text,
                "line_indexes": current_indexes[:],
                "token_count": count_tokens(
                    tokenizer,
                    final_text,
                ),
            }
        )

    return chunks, oversized_line_indexes


def find_audit_log_block(
    parsed_document: dict[str, Any],
) -> dict[str, Any]:
    """Find the original code block containing the seccomp log records."""
    blocks = parsed_document["content"]["blocks"]

    matches = [
        block
        for block in blocks
        if block.get("type") == "code_block"
        and "my-machine kernel" in block.get("text", "")
    ]

    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly one audit-log block; found {len(matches)}"
        )

    return matches[0]


def main() -> int:
    print("=" * 65)
    print("OPS PILOT - CODE AND LOG CHUNKING LAB")
    print("=" * 65)

    # STEP 1: Load source data.

    document = json.loads(
        PARSED_PATH.read_text(encoding="utf-8")
    )

    block = find_audit_log_block(document)

    print("\nSOURCE DOCUMENT")
    print("-" * 65)
    print("Document:", document["title"])
    print("Version:", document["kubernetes_version"])
    print("Original source range:",
          block["start_line"], "-", block["end_line"])

    # STEP 2: Verify the parsed content against the raw Markdown.

    raw_lines = RAW_PATH.read_text(
        encoding="utf-8-sig"
    ).splitlines()

    start_line = block["start_line"]
    end_line = block["end_line"]

    # The opening fence is start_line.
    # The closing fence is end_line.
    original_source_lines = raw_lines[
        start_line:end_line - 1
    ]

    parsed_lines = block["text"].splitlines()

    if original_source_lines != parsed_lines:
        raise ValueError(
            "The parsed code content does not match the raw Markdown."
        )

    print("Original log records:", len(parsed_lines))
    print("Raw-to-parsed verification: PASSED")

    # STEP 3: Load the BGE tokenizer.

    print("\nLoading BGE tokenizer...")

    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME,
        use_fast=True,
    )

    print("Model:", MODEL_NAME)
    print("Maximum sequence length: 512")
    print("Target chunk size:", TARGET_TOKENS)

    # STEP 4: Build the contextual prefix.

    heading_path = block.get("heading_path", [])

    section = (
        " > ".join(heading_path)
        if heading_path
        else "Introduction"
    )

    context = (
        f"Document: {document['title']}\n"
        f"Kubernetes version: {VERSION}\n"
        f"Section: {section}"
    )

    info = str(block.get("info") or "").strip()

    # STEP 5: Measure the original complete block.

    original_rendered = render_code_chunk(
        context,
        info,
        parsed_lines,
    )

    original_tokens = count_tokens(
        tokenizer,
        original_rendered,
    )

    print("\nORIGINAL BLOCK")
    print("-" * 65)
    print("Actual BGE tokens:", original_tokens)

    # STEP 6: Split while preserving full lines.

    chunks, oversized_lines = split_complete_lines(
        parsed_lines,
        context,
        info,
        tokenizer,
    )

    print("\nGENERATED CHUNKS")
    print("-" * 65)

    for index, chunk in enumerate(chunks, start=1):
        indexes = chunk["line_indexes"]

        first_source_line = start_line + 1 + indexes[0]
        last_source_line = start_line + 1 + indexes[-1]

        print(f"\nChunk {index}")
        print("Actual tokens:", chunk["token_count"])
        print("Source lines:",
              first_source_line, "-", last_source_line)
        print("Log records:", len(indexes))
        print("Within target:",
              chunk["token_count"] <= TARGET_TOKENS)

        print("\nComplete chunk:")
        print(chunk["text"])

    # STEP 7: Verify no log records were lost or duplicated.

    reconstructed_indexes = [
        item
        for chunk in chunks
        for item in chunk["line_indexes"]
    ]

    preservation_passed = (
        reconstructed_indexes == list(range(len(parsed_lines)))
    )

    sizes_passed = all(
        chunk["token_count"] <= TARGET_TOKENS
        for chunk in chunks
    )

    print("\n" + "=" * 65)
    print("EVALUATION")
    print("=" * 65)

    print("Original records:", len(parsed_lines))
    print("Generated chunks:", len(chunks))
    print("Records preserved exactly once:", preservation_passed)
    print("All chunks within target:", sizes_passed)
    print("Oversized individual lines:", len(oversized_lines))

    if oversized_lines:
        print("Oversized line indexes:", oversized_lines)

    # Verify exact text reconstruction, not only record indexes.
    reconstructed_lines = [
        parsed_lines[index]
        for chunk in chunks
        for index in chunk["line_indexes"]
    ]

    content_preserved = reconstructed_lines == parsed_lines

    print("Original log content preserved:", content_preserved)

    if not (
        preservation_passed
        and sizes_passed
        and content_preserved
    ):
        print("\nEvaluation requires further investigation.")
        return 1

    print("\nExperiment completed successfully.")
    print("No existing corpus files were modified.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
