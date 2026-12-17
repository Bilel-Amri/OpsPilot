from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts.chunk_corpus_v2 import ChunkingError, chunk_document, count_tokens, load_config


class _Encoding:
    def __init__(self, ids: list[int]):
        self.ids = ids


class _BackendTokenizer:
    def encode(self, text: str, add_special_tokens: bool = True):
        # A deterministic test tokenizer: one token per word/punctuation item.
        tokens = re.findall(r"\w+|[^\w\s]", text, flags=re.UNICODE)
        ids = list(range(len(tokens)))
        if add_special_tokens:
            ids = [-1] + ids + [-2]
        return _Encoding(ids)


class FakeTokenizer:
    name_or_path = "fake-tokenizer-for-tests"

    def __init__(self):
        self.backend_tokenizer = _BackendTokenizer()

    def tokenize(self, text: str) -> list[str]:
        return re.findall(r"\w+|[^\w\s]", text, flags=re.UNICODE)


def test_config_loads_and_declares_expected_limits():
    repo_root = Path(__file__).resolve().parents[2]
    config = load_config(repo_root / "configs" / "chunking.yaml")

    assert config["version"] == 2
    assert config["tokenizer"]["model_name"] == "BAAI/bge-small-en-v1.5"
    assert config["limits"]["target_tokens"] == 480
    assert config["limits"]["hard_model_limit"] == 512
    assert config["text"]["overlap_tokens"] == 60
    assert config["html"]["parser"] == "lxml"


def _small_config(target: int = 75, overlap: int = 8) -> dict:
    return {
        "version": 2,
        "tokenizer": {"model_name": "fake"},
        "limits": {"target_tokens": target, "hard_model_limit": 512},
        "text": {
            "overlap_tokens": overlap,
            "separators": ["\n\n", "\n", " ", ""],
            "keep_separator": "end",
        },
        "code": {"split_oversized_single_lines": True},
        "tables": {"repeat_header": True, "split_oversized_rows": True},
        "html": {"parser": "lxml"},
    }


def _document(blocks: list[dict]) -> dict:
    return {
        "document_id": "test-document-v1.37",
        "title": "Kubernetes test document",
        "kubernetes_version": "1.37",
        "source_url": "https://kubernetes.io/docs/example",
        "content": {"blocks": blocks},
    }


def test_count_tokens_includes_two_special_tokens():
    tokenizer = FakeTokenizer()
    assert count_tokens(tokenizer, "hello world") == 4


def test_text_chunks_fit_target_and_keep_source_block_ranges(monkeypatch):
    tokenizer = FakeTokenizer()
    config = _small_config(target=75, overlap=8)

    # Unit-test the V2 orchestration independently of LangChain internals.
    # The real RecursiveCharacterTextSplitter was already exercised in the
    # preceding tokenizer-aware lab; this stub only supplies split spans.
    class _Doc:
        def __init__(self, page_content, start_index):
            self.page_content = page_content
            self.metadata = {"start_index": start_index}

    class _DeterministicSplitter:
        def __init__(self, chunk_size):
            self.chunk_size = chunk_size

        def create_documents(self, texts):
            result = []
            for source in texts:
                start = 0
                while start < len(source):
                    low, high, best = start + 1, len(source), start
                    while low <= high:
                        middle = (low + high) // 2
                        if len(tokenizer.tokenize(source[start:middle])) <= self.chunk_size:
                            best = middle
                            low = middle + 1
                        else:
                            high = middle - 1
                    if best == start:
                        raise ValueError("Test splitter could not fit one character")
                    end = best
                    if end < len(source):
                        boundary = source.rfind(" ", start, end)
                        if boundary > start:
                            end = boundary + 1
                    result.append(_Doc(source[start:end], start))
                    start = end
            return result

    import scripts.chunk_corpus_v2 as v2
    monkeypatch.setattr(
        v2,
        "_splitter",
        lambda _tokenizer, chunk_size, _overlap, _config: _DeterministicSplitter(chunk_size),
    )

    paragraph = (
        "Kubernetes pods contain one or more containers. "
        "The scheduler places pods on nodes. "
        "A controller observes the desired state and updates resources. "
    )
    blocks = [
        {
            "type": "paragraph",
            "text": paragraph * 5,
            "heading_path": ["Workloads", "Pods"],
            "start_line": 20,
            "end_line": 34,
        }
    ]

    chunks = chunk_document(_document(blocks), tokenizer, config)

    assert len(chunks) > 1
    assert all(chunk["token_count"] <= 75 for chunk in chunks)
    assert all(chunk["chunk_type"] == "text" for chunk in chunks)
    assert all(chunk["start_line"] == 20 for chunk in chunks)
    assert all(chunk["end_line"] == 34 for chunk in chunks)
    assert all(chunk["source_mapping_granularity"] == "parsed_block_range" for chunk in chunks)


def test_code_chunks_preserve_complete_lines_and_exact_source_lines():
    tokenizer = FakeTokenizer()
    config = _small_config(target=55, overlap=0)
    source_lines = [
        "kubectl get pods --namespace production",
        "kubectl describe pod api-123 --namespace production",
        "kubectl logs api-123 --previous --namespace production",
        "kubectl get events --namespace production --sort-by=.lastTimestamp",
    ]
    block = {
        "type": "code_block",
        "text": "\n".join(source_lines),
        "info": "bash",
        "heading_path": ["Troubleshooting"],
        "start_line": 100,
        "end_line": 106,
    }

    chunks = chunk_document(_document([block]), tokenizer, config)

    assert len(chunks) >= 2
    assert all(chunk["token_count"] <= 55 for chunk in chunks)
    assert all(chunk["chunk_type"] == "code" for chunk in chunks)
    source_ranges = [item for chunk in chunks for item in chunk["source_ranges"]]
    covered_lines = [
        line
        for item in source_ranges
        for line in range(item["start_line"], item["end_line"] + 1)
    ]
    assert set(covered_lines) == {101, 102, 103, 104}
    assert all("```bash" in chunk["text"] for chunk in chunks)


def test_markdown_table_repeats_header_and_tracks_each_data_row():
    tokenizer = FakeTokenizer()
    config = _small_config(target=45, overlap=0)
    blocks = [
        {"type": "table_cell", "text": "Condition", "heading_path": ["Pod states"], "start_line": 10, "end_line": 10},
        {"type": "table_cell", "text": "Meaning", "heading_path": ["Pod states"], "start_line": 10, "end_line": 10},
    ]
    for index in range(3):
        line = 12 + index
        blocks.extend(
            [
                {"type": "table_cell", "text": f"State{index}", "heading_path": ["Pod states"], "start_line": line, "end_line": line},
                {"type": "table_cell", "text": f"Description for state number {index}.", "heading_path": ["Pod states"], "start_line": line, "end_line": line},
            ]
        )

    chunks = chunk_document(_document(blocks), tokenizer, config)

    assert len(chunks) >= 2
    assert all(chunk["chunk_type"] == "markdown_table" for chunk in chunks)
    assert all("Condition" in chunk["text"] and "Meaning" in chunk["text"] for chunk in chunks)
    assert all(chunk["token_count"] <= 45 for chunk in chunks)
    data_lines = [line for chunk in chunks for line in chunk["table_row_start_lines"]]
    assert data_lines == [12, 13, 14]


def test_html_table_preserves_header_note_lists_code_and_row_provenance():
    tokenizer = FakeTokenizer()
    config = _small_config(target=120, overlap=0)
    html = """<table>
<caption>Restricted policy specification</caption>
<tbody>
<tr><td><strong>Control</strong></td><td><strong>Policy</strong></td></tr>
<tr><td colspan="2"><em>Everything from the Baseline policy</em></td></tr>
<tr>
<td>Volume Types</td>
<td><p>The Restricted policy only permits these volumes.</p><p><strong>Allowed Values</strong></p><ul><li><code>spec.volumes[*].configMap</code></li><li><code>spec.volumes[*].secret</code></li></ul></td>
</tr>
<tr><td>Privilege Escalation</td><td><p>Escalation must not be allowed.</p><ul><li><code>false</code></li></ul></td></tr>
</tbody>
</table>"""
    block = {
        "type": "html_block",
        "text": html,
        "heading_path": ["Profile Details", "Restricted"],
        "start_line": 347,
        "end_line": 360,
    }

    chunks = chunk_document(_document([block]), tokenizer, config)

    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk["chunk_type"] == "html_table"
    assert "Columns: Control | Policy" in chunk["text"]
    assert "Everything from the Baseline policy" in chunk["text"]
    assert "spec.volumes[*].configMap" in chunk["text"]
    assert "spec.volumes[*].secret" in chunk["text"]
    assert "**Allowed Values**" in chunk["text"]
    assert chunk["table_row_numbers"] == [3, 4]
    assert chunk["start_line"] == 350
    assert chunk["end_line"] == 356
    assert chunk["token_count"] <= 120


def test_oversized_html_row_fails_instead_of_being_silently_split():
    tokenizer = FakeTokenizer()
    config = _small_config(target=45, overlap=0)
    long_policy = "This policy description contains many words. " * 20
    html = (
        "<table><tr><th>Control</th><th>Policy</th></tr>"
        f"<tr><td>Very long control</td><td>{long_policy}</td></tr>"
        "</table>"
    )
    block = {
        "type": "html_block",
        "text": html,
        "heading_path": ["Security"],
        "start_line": 50,
        "end_line": 52,
    }

    config["tables"]["split_oversized_rows"] = False
    with pytest.raises(ChunkingError, match="semantic row splitting is disabled"):
        chunk_document(_document([block]), tokenizer, config)


def test_oversized_html_row_splits_at_section_and_list_item_boundaries():
    tokenizer = FakeTokenizer()
    config = _small_config(target=110, overlap=0)
    html = """<table>
<tr><th>Control</th><th>Policy</th></tr>
<tr><td colspan="2">Baseline policy applies</td></tr>
<tr>
<td>Host Probes / Lifecycle Hooks (v1.34+)</td>
<td>
<p>The Host field in probes and lifecycle hooks must be disallowed.</p>
<p><strong>Restricted Fields</strong></p>
<ul>
<li><code>spec.containers[*].livenessProbe.httpGet.host</code></li>
<li><code>spec.containers[*].readinessProbe.httpGet.host</code></li>
<li><code>spec.containers[*].startupProbe.httpGet.host</code></li>
<li><code>spec.containers[*].livenessProbe.tcpSocket.host</code></li>
<li><code>spec.containers[*].readinessProbe.tcpSocket.host</code></li>
<li><code>spec.containers[*].startupProbe.tcpSocket.host</code></li>
</ul>
<p><code>spec.containers[*].lifecycle.postStart.tcpSocket.host</code></p>
<p><code>spec.containers[*].lifecycle.preStop.tcpSocket.host</code></p>
<p><code>spec.containers[*].lifecycle.postStart.httpGet.host</code></p>
<p><code>spec.containers[*].lifecycle.preStop.httpGet.host</code></p>
<p><code>spec.initContainers[*].livenessProbe.httpGet.host</code></p>
<p><code>spec.initContainers[*].readinessProbe.httpGet.host</code></p>
<p><code>spec.initContainers[*].startupProbe.httpGet.host</code></p>
<p><code>spec.initContainers[*].livenessProbe.tcpSocket.host</code></p>
<p><code>spec.initContainers[*].readinessProbe.tcpSocket.host</code></p>
<p><code>spec.initContainers[*].startupProbe.tcpSocket.host</code></p>
<p><code>spec.initContainers[*].lifecycle.postStart.tcpSocket.host</code></p>
<p><code>spec.initContainers[*].lifecycle.preStop.tcpSocket.host</code></p>
<p><code>spec.initContainers[*].lifecycle.postStart.httpGet.host</code></p>
<p><code>spec.initContainers[*].lifecycle.preStop.httpGet.host</code></p>
<p><strong>Allowed Values</strong></p>
<ul><li>Undefined/nil</li><li>""</li></ul>
</td>
</tr>
</table>"""
    block = {
        "type": "html_block",
        "text": html,
        "heading_path": ["Profile Details", "Baseline"],
        "start_line": 50,
        "end_line": 85,
    }

    chunks = chunk_document(_document([block]), tokenizer, config)

    assert len(chunks) >= 2
    assert all(chunk["token_count"] <= 110 for chunk in chunks)
    assert all(chunk["table_row_fragmented"] for chunk in chunks)
    assert all(chunk["table_row_numbers"] == [3] for chunk in chunks)
    assert all("Host Probes / Lifecycle Hooks" in chunk["text"] for chunk in chunks)
    assert all("Restricted Fields" in chunk["text"] or "Allowed Values" in chunk["text"] for chunk in chunks)
    assert all(
        any(
            source_range.get("source_kind") == "html_table_row_fragment"
            and source_range.get("start_line") == 53
            and source_range.get("end_line", 0) > source_range.get("start_line", 0)
            for source_range in chunk["source_ranges"]
        )
        for chunk in chunks
    )

    expected_fields = [
        "spec.containers[*].livenessProbe.httpGet.host",
        "spec.containers[*].readinessProbe.httpGet.host",
        "spec.containers[*].startupProbe.httpGet.host",
        "spec.containers[*].livenessProbe.tcpSocket.host",
        "spec.containers[*].readinessProbe.tcpSocket.host",
        "spec.containers[*].startupProbe.tcpSocket.host",
        "spec.containers[*].lifecycle.postStart.tcpSocket.host",
        "spec.containers[*].lifecycle.preStop.tcpSocket.host",
        "spec.containers[*].lifecycle.postStart.httpGet.host",
        "spec.containers[*].lifecycle.preStop.httpGet.host",
        "spec.initContainers[*].livenessProbe.httpGet.host",
        "spec.initContainers[*].readinessProbe.httpGet.host",
        "spec.initContainers[*].startupProbe.httpGet.host",
        "spec.initContainers[*].livenessProbe.tcpSocket.host",
        "spec.initContainers[*].readinessProbe.tcpSocket.host",
        "spec.initContainers[*].startupProbe.tcpSocket.host",
        "spec.initContainers[*].lifecycle.postStart.tcpSocket.host",
        "spec.initContainers[*].lifecycle.preStop.tcpSocket.host",
        "spec.initContainers[*].lifecycle.postStart.httpGet.host",
        "spec.initContainers[*].lifecycle.preStop.httpGet.host",
    ]
    reconstructed = []
    for chunk in chunks:
        for field in expected_fields:
            if f"`{field}`" in chunk["text"]:
                reconstructed.append(field)
    assert reconstructed == expected_fields
    assert any("Undefined/nil" in chunk["text"] for chunk in chunks)
    assert any('""' in chunk["text"] for chunk in chunks)
    assert all(
        chunk["table_row_fragment_item_start"] <= chunk["table_row_fragment_item_end"]
        for chunk in chunks
    )
    assert {chunk["table_row_fragment_index"] for chunk in chunks} == set(
        range(1, len(chunks) + 1)
    )



def test_lxml_recovers_omitted_li_end_tags_and_fragment_item_metadata():
    """HTML optional LI end tags must become sibling items, not one nested item."""
    tokenizer = FakeTokenizer()
    config = _small_config(target=110, overlap=0)

    expected_fields = [
        "spec.containers[*].livenessProbe.httpGet.host",
        "spec.containers[*].readinessProbe.httpGet.host",
        "spec.containers[*].startupProbe.httpGet.host",
        "spec.containers[*].livenessProbe.tcpSocket.host",
        "spec.containers[*].readinessProbe.tcpSocket.host",
        "spec.containers[*].startupProbe.tcpSocket.host",
        "spec.containers[*].lifecycle.postStart.tcpSocket.host",
        "spec.containers[*].lifecycle.preStop.tcpSocket.host",
        "spec.containers[*].lifecycle.postStart.httpGet.host",
        "spec.containers[*].lifecycle.preStop.httpGet.host",
        "spec.initContainers[*].livenessProbe.httpGet.host",
        "spec.initContainers[*].readinessProbe.httpGet.host",
        "spec.initContainers[*].startupProbe.httpGet.host",
        "spec.initContainers[*].livenessProbe.tcpSocket.host",
        "spec.initContainers[*].readinessProbe.tcpSocket.host",
        "spec.initContainers[*].startupProbe.tcpSocket.host",
        "spec.initContainers[*].lifecycle.postStart.tcpSocket.host",
        "spec.initContainers[*].lifecycle.preStop.tcpSocket.host",
        "spec.initContainers[*].lifecycle.postStart.httpGet.host",
        "spec.initContainers[*].lifecycle.preStop.httpGet.host",
    ]

    # The source omits </li> at the same four positions as the real
    # Kubernetes document (items 7, 8, 17 and 18).
    list_items = []
    for index, field in enumerate(expected_fields, start=1):
        item = f"<li><code>{field}</code>"
        if index not in {7, 8, 17, 18}:
            item += "</li>"
        list_items.append(item)

    html = (
        "<table>"
        "<tr><th>Control</th><th>Policy</th></tr>"
        "<tr><td>Host Probes / Lifecycle Hooks (v1.34+)</td><td>"
        "<p>The Host field in probes and lifecycle hooks must be disallowed.</p>"
        "<p><strong>Restricted Fields</strong></p>"
        "<ul>" + "".join(list_items) + "</ul>"
        "<p><strong>Allowed Values</strong></p>"
        "<ul><li>Undefined/nil</li><li>\"\"</li></ul>"
        "</td></tr></table>"
    )
    block = {
        "type": "html_block",
        "text": html,
        "heading_path": ["Profile Details", "Baseline"],
        "start_line": 170,
        "end_line": 203,
    }

    chunks = chunk_document(_document([block]), tokenizer, config)

    restricted_chunks = [
        chunk
        for chunk in chunks
        if chunk.get("table_row_fragment_section") == "Restricted Fields"
    ]
    assert restricted_chunks
    assert all(chunk["token_count"] <= 110 for chunk in chunks)

    # Every source field is present exactly once across the resulting chunks.
    reconstructed_fields = [
        field
        for field in expected_fields
        for chunk in chunks
        if f"`{field}`" in chunk["text"]
    ]
    assert reconstructed_fields == expected_fields

    # The 20 HTML list items must be represented as 20 semantic items,
    # rather than one oversized nested <li> containing many fields.
    ranges = sorted(
        (
            chunk["table_row_fragment_item_start"],
            chunk["table_row_fragment_item_end"],
            chunk["table_row_fragment_item_count"],
        )
        for chunk in restricted_chunks
    )
    assert ranges[0][0] == 1
    assert ranges[-1][1] == 20
    assert all(count == end - start + 1 for start, end, count in ranges)
    assert [start for start, _, _ in ranges[1:]] == [
        end + 1 for _, end, _ in ranges[:-1]
    ]
    assert sum(count for _, _, count in ranges) == 20

    assert any("Undefined/nil" in chunk["text"] for chunk in chunks)
    assert any('""' in chunk["text"] for chunk in chunks)
