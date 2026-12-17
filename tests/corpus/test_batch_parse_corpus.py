"""Tests for the corpus-level batch parser and its quality checks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from scripts.batch_parse_corpus import output_path_for, run_batch


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_output_path_preserves_kubernetes_version_and_tree(tmp_path: Path) -> None:
    output = output_path_for(
        "docs/corpus/raw/kubernetes/v1.37/concepts/workloads/pods/pod-lifecycle.md",
        tmp_path / "parsed",
    )

    assert output == (
        tmp_path
        / "parsed"
        / "kubernetes"
        / "v1.37"
        / "concepts"
        / "workloads"
        / "pods"
        / "pod-lifecycle.json"
    )


def test_batch_parses_document_and_writes_quality_report(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    raw_path = project_root / "docs/corpus/raw/kubernetes/v1.37/concepts/example.md"
    raw_path.parent.mkdir(parents=True)
    raw_path.write_text(
        "---\ntitle: Example Kubernetes Page\ncontent_type: concept\n---\n\n"
        "## Container states\n\nA container can be Waiting or Running.\n\n"
        "```yaml\nreason: CrashLoopBackOff\n```\n",
        encoding="utf-8",
    )

    metadata = {
        "document_id": "example-v1.37",
        "topic": "container-states",
        "kubernetes_version": "1.37",
        "source_repository": "kubernetes/website",
        "source_ref": "snapshot-test",
        "source_path": "content/en/docs/concepts/example.md",
        "source_url": "https://example.invalid/example.md",
        "local_path": "docs/corpus/raw/kubernetes/v1.37/concepts/example.md",
        "sha256": _sha256(raw_path),
        "source_group": "core-concepts",
        "priority": "high",
    }
    manifest_path = project_root / "docs/corpus/manifest.full.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps({"document_count": 1, "documents": [metadata]}),
        encoding="utf-8",
    )

    output_root = project_root / "docs/corpus/parsed"
    report_path = project_root / "docs/corpus/parsing-evaluation-report.json"
    report = run_batch(manifest_path, output_root, report_path, project_root)

    parsed_path = output_root / "kubernetes/v1.37/concepts/example.json"
    parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
    saved_report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["summary"]["total_manifest_documents"] == 1
    assert report["summary"]["successful"] == 1
    assert report["summary"]["failed"] == 0
    assert report["summary"]["source_hash_verified"] == 1
    assert report["summary"]["metadata_verified"] == 1
    assert report["summary"]["json_verified"] == 1
    assert parsed["document_id"] == "example-v1.37"
    assert parsed["content"]["headings"][0]["text"] == "Container states"
    assert any(block["type"] == "code_block" for block in parsed["content"]["blocks"])
    assert saved_report["summary"]["manual_review_sample_size"] == 1


def test_batch_reports_source_hash_mismatch_and_continues(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    raw_path = project_root / "docs/corpus/raw/kubernetes/v1.36/tasks/example.md"
    raw_path.parent.mkdir(parents=True)
    raw_path.write_text("# Example\n\nA paragraph.\n", encoding="utf-8")

    metadata = {
        "document_id": "example-v1.36",
        "kubernetes_version": "1.36",
        "local_path": "docs/corpus/raw/kubernetes/v1.36/tasks/example.md",
        "sha256": "0" * 64,
    }
    manifest_path = project_root / "manifest.json"
    manifest_path.write_text(json.dumps({"documents": [metadata]}), encoding="utf-8")

    report = run_batch(
        manifest_path,
        project_root / "parsed",
        project_root / "report.json",
        project_root,
    )

    assert report["summary"]["successful"] == 0
    assert report["summary"]["failed"] == 1
    assert "SHA-256 mismatch" in report["failures"][0]["error"]
