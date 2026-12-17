"""Validate OpsPilot RAG benchmark source candidates against the local corpus.

V2 improves on the first validator by searching expected anchors in BOTH
heading metadata and parsed block text. It records exact source line ranges for
matches and suggests nearby manifest documents for paths that are absent.

It is still an automated locator, NOT a human relevance judgment and NOT final
qrels. A person must inspect each matched passage and confirm its relevance.

Run from the OpsPilot repository root:
    python scripts/validate_benchmark_sources_v2.py
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def norm_path(value: str) -> str:
    value = value.replace("\\", "/")
    value = re.sub(r"^\./+", "", value)
    return value.casefold().strip("/")


def norm_text(value: str) -> str:
    """Normalize Markdown-ish text without requiring exact whitespace/markup."""
    value = value.casefold()
    value = re.sub(r"\{#[^{}]+\}", " ", value)
    value = re.sub(r"[`*_~>#]", " ", value)
    value = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"[^a-z0-9./_-]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as f:
        value = json.load(f)
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def resolve_parsed_path(local_path: str, parsed_root: Path) -> Path:
    normalized = local_path.replace("\\", "/")
    marker = "docs/corpus/raw/kubernetes/"
    if marker in normalized:
        relative = normalized.split(marker, 1)[1]
    else:
        relative = normalized.lstrip("./")
        for prefix in ("docs/corpus/parsed/kubernetes/", "docs/corpus/raw/"):
            if relative.startswith(prefix):
                relative = relative[len(prefix):]
                break
    return parsed_root / Path(relative).with_suffix(".json")


def block_text(block: dict[str, Any]) -> str:
    for key in ("text", "content", "code", "html"):
        value = block.get(key)
        if isinstance(value, str):
            return value
    return ""


def valid_line_range(obj: dict[str, Any]) -> tuple[int | None, int | None]:
    start, end = obj.get("start_line"), obj.get("end_line")
    if isinstance(start, int) and isinstance(end, int) and start > 0 and end >= start:
        return start, end
    return None, None


def anchor_matches(doc: dict[str, Any], anchor: str) -> dict[str, Any]:
    """Locate an anchor in headings or content blocks and return source ranges."""
    needle = norm_text(anchor)
    result: dict[str, Any] = {
        "anchor": anchor,
        "match_status": "not_found",
        "matches": [],
    }
    if not needle:
        result["match_status"] = "empty_anchor"
        return result

    content = doc.get("content") or {}
    headings = content.get("headings") or []
    blocks = content.get("blocks") or []

    # First, look for the expected phrase in heading text or heading_path.
    for heading in headings:
        if not isinstance(heading, dict):
            continue
        candidates = [str(heading.get("text", ""))]
        path = heading.get("heading_path") or []
        candidates.extend(str(x) for x in path)
        if any(needle in norm_text(candidate) for candidate in candidates):
            start, end = valid_line_range(heading)
            result["matches"].append({
                "matched_in": "heading",
                "matched_text": heading.get("text"),
                "heading_path": path,
                "start_line": start,
                "end_line": end,
            })

    if result["matches"]:
        result["match_status"] = "heading_match"
        return result

    # Anchor may be wording in a paragraph/code block rather than a heading.
    for block in blocks:
        if not isinstance(block, dict):
            continue
        source = block_text(block)
        normalized_source = norm_text(source)
        if needle in normalized_source:
            start, end = valid_line_range(block)
            result["matches"].append({
                "matched_in": "block_text",
                "block_type": block.get("type"),
                "matched_text_preview": source[:700],
                "heading_path": block.get("heading_path", []),
                "start_line": start,
                "end_line": end,
            })

    if result["matches"]:
        result["match_status"] = "content_match"
        return result

    # Return weak lexical suggestions only as hints; never count them as matches.
    anchor_tokens = [t for t in needle.split() if len(t) > 2]
    if anchor_tokens:
        suggestions = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            source = block_text(block)
            normalized_source = norm_text(source)
            if not normalized_source:
                continue
            hits = sum(token in normalized_source for token in anchor_tokens)
            ratio = hits / len(anchor_tokens)
            if ratio >= 0.60:
                start, end = valid_line_range(block)
                suggestions.append({
                    "matched_in": "weak_lexical_suggestion_not_verified",
                    "token_coverage": round(ratio, 3),
                    "block_type": block.get("type"),
                    "text_preview": source[:500],
                    "heading_path": block.get("heading_path", []),
                    "start_line": start,
                    "end_line": end,
                })
        suggestions.sort(key=lambda x: x["token_coverage"], reverse=True)
        result["suggestions"] = suggestions[:3]
        if suggestions:
            result["match_status"] = "weak_suggestion_only"
    return result


def manifest_suggestions(
    candidate_path: str,
    version: str,
    manifest_docs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Suggest same-basename or similar paths; never silently rewrite source."""
    basename = Path(candidate_path.replace("\\", "/")).name.casefold()
    stem = Path(basename).stem
    suggestions = []
    for item in manifest_docs:
        source = item.get("source_path")
        if not isinstance(source, str):
            continue
        item_version = str(item.get("kubernetes_version", ""))
        source_norm = norm_path(source)
        score = 0.0
        if Path(source_norm).name == basename:
            score = 1.0 if item_version == version else 0.9
        else:
            candidate_stem = Path(source_norm).stem
            score = difflib.SequenceMatcher(None, stem, candidate_stem).ratio()
            if item_version != version:
                score *= 0.85
        if score >= 0.58:
            suggestions.append({
                "document_id": item.get("document_id"),
                "kubernetes_version": item_version,
                "source_path": source,
                "score": round(score, 3),
                "title": item.get("title") or item.get("topic"),
            })
    suggestions.sort(key=lambda x: x["score"], reverse=True)
    return suggestions[:5]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", type=Path, default=Path("docs/corpus/manifest.full.json"))
    p.add_argument("--qrels", type=Path, default=Path("docs/research/rag-benchmark/provisional_qrels_source_candidates.jsonl"))
    p.add_argument("--parsed-root", type=Path, default=Path("docs/corpus/parsed/kubernetes"))
    p.add_argument("--output", type=Path, default=Path("docs/research/rag-benchmark/source-validation-report-v2.json"))
    args = p.parse_args()

    for path in (args.manifest, args.qrels, args.parsed_root):
        if not path.exists():
            print(f"ERROR: required path does not exist: {path}", file=sys.stderr)
            return 1

    manifest = load_json(args.manifest)
    manifest_docs = manifest.get("documents")
    if not isinstance(manifest_docs, list):
        print("ERROR: manifest must contain a 'documents' list", file=sys.stderr)
        return 1

    index: dict[tuple[str, str], dict[str, Any]] = {}
    for item in manifest_docs:
        if not isinstance(item, dict):
            continue
        path = item.get("source_path")
        version = str(item.get("kubernetes_version", ""))
        if isinstance(path, str) and version:
            index[(version, norm_path(path))] = item

    candidates: list[dict[str, Any]] = []
    with args.qrels.open("r", encoding="utf-8-sig") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError(f"Qrels line {line_no} must be a JSON object")
            candidates.append(item)

    results = []
    statuses: Counter[str] = Counter()
    parsed_cache: dict[Path, dict[str, Any] | Exception] = {}

    for candidate in candidates:
        version = str(candidate.get("kubernetes_version", ""))
        source_path = str(candidate.get("source_path", ""))
        expected_anchors = candidate.get("expected_section_anchors") or []
        manifest_item = index.get((version, norm_path(source_path)))
        result: dict[str, Any] = {
            "question_id": candidate.get("question_id"),
            "split": candidate.get("split"),
            "kubernetes_version": version,
            "source_path": source_path,
            "candidate_relevance_grade": candidate.get("candidate_relevance_grade"),
            "candidate_document_id": candidate.get("candidate_document_id"),
            "expected_section_anchors": expected_anchors,
            "anchor_results": [],
        }

        if manifest_item is None:
            result["validation_status"] = "missing_in_manifest"
            result["manifest_path_suggestions"] = manifest_suggestions(source_path, version, manifest_docs)
            result["missing_anchors"] = expected_anchors
        else:
            local_path = manifest_item.get("local_path")
            result["manifest_document_id"] = manifest_item.get("document_id")
            result["local_path"] = local_path
            raw_file = Path(str(local_path)) if local_path else None
            result["raw_file_exists"] = bool(raw_file and raw_file.is_file())
            parsed_path = resolve_parsed_path(str(local_path), args.parsed_root) if isinstance(local_path, str) else None
            result["parsed_json_path"] = str(parsed_path) if parsed_path else None
            if parsed_path is None or not parsed_path.is_file():
                result["validation_status"] = "parsed_json_missing"
                result["missing_anchors"] = expected_anchors
            else:
                if parsed_path not in parsed_cache:
                    try:
                        parsed_cache[parsed_path] = load_json(parsed_path)
                    except Exception as exc:  # report malformed individual files
                        parsed_cache[parsed_path] = exc
                parsed_doc = parsed_cache[parsed_path]
                if isinstance(parsed_doc, Exception):
                    result["validation_status"] = "parsed_json_invalid"
                    result["parse_error"] = str(parsed_doc)
                    result["missing_anchors"] = expected_anchors
                else:
                    anchor_results = [anchor_matches(parsed_doc, str(a)) for a in expected_anchors]
                    result["anchor_results"] = anchor_results
                    found = [a for a in anchor_results if a["match_status"] in {"heading_match", "content_match"}]
                    weak = [a for a in anchor_results if a["match_status"] == "weak_suggestion_only"]
                    missing = [a["anchor"] for a in anchor_results if a["match_status"] == "not_found"]
                    result["found_anchor_count"] = len(found)
                    result["weak_suggestion_count"] = len(weak)
                    result["missing_anchors"] = missing
                    if not expected_anchors:
                        result["validation_status"] = "path_found_no_anchors_requested"
                    elif len(found) == len(expected_anchors):
                        result["validation_status"] = "path_and_all_anchors_found"
                    elif found or weak:
                        result["validation_status"] = "path_found_some_anchors_missing"
                    else:
                        result["validation_status"] = "path_found_no_anchor_matches"

        statuses[result["validation_status"]] += 1
        results.append(result)

    report = {
        "report_version": 2,
        "benchmark_id": "OpsPilot-RAG-50-v0.1",
        "manifest_path": str(args.manifest),
        "provisional_qrels_path": str(args.qrels),
        "parsed_root": str(args.parsed_root),
        "candidate_rows": len(candidates),
        "unique_source_version_pairs": len({(str(x.get("kubernetes_version")), norm_path(str(x.get("source_path", "")))) for x in candidates}),
        "validation_status_counts": dict(sorted(statuses.items())),
        "final_qrels_ready": False,
        "interpretation": {
            "heading_match": "Anchor found in parsed heading metadata.",
            "content_match": "Exact normalized anchor phrase found inside parsed block text; this is a locator only.",
            "weak_suggestion_only": "Some anchor words occur in a block, but this is NOT counted as a verified anchor.",
            "missing_in_manifest": "The requested version/path pair is not in the curated manifest. Review suggestions; do not silently substitute.",
            "human_review_required": "Inspect the actual passage, confirm it supports the question, and assign final relevance grade and precise source lines.",
        },
        "warning": "Automated location checks do not establish relevance. A human must verify each gold passage and finalize qrels.",
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("RAG benchmark source validation V2 completed.")
    print("Candidate rows:", len(candidates))
    print("Validation statuses:", dict(sorted(statuses.items())))
    unresolved = [r for r in results if r["validation_status"] in {"missing_in_manifest", "parsed_json_missing", "parsed_json_invalid", "path_found_no_anchor_matches"}]
    print("Rows needing source/path review:", len(unresolved))
    for r in unresolved:
        print(f"  {r.get('question_id')} v{r.get('kubernetes_version')} | {r.get('validation_status')} | {r.get('source_path')}")
        for suggestion in r.get("manifest_path_suggestions", [])[:2]:
            print(f"    suggestion: {suggestion.get('source_path')} (v{suggestion.get('kubernetes_version')}, score={suggestion.get('score')})")
    print("Final passage qrels ready: NO (manual relevance judgment required)")
    print("Report:", args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
