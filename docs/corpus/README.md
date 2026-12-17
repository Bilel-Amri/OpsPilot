# OpsPilot Kubernetes Documentation Corpus

## Purpose

This directory stores official Kubernetes documentation used by
the OpsPilot version-aware RAG system.

## Source

Official repository:

https://github.com/kubernetes/website

We use pinned documentation snapshots:

- Kubernetes v1.36: snapshot-initial-v1.36
- Kubernetes v1.37: snapshot-initial-v1.37

## Directory structure

- `raw/kubernetes/v1.36/`: original v1.36 Markdown documents.
- `raw/kubernetes/v1.37/`: original v1.37 Markdown documents.
- `manifest.json`: source URLs, versions, local paths and hashes.

## Important rules

1. Raw documents must remain unchanged after download.
2. Each document must keep its original source URL.
3. Kubernetes versions must not be mixed.
4. Every downloaded file must have a SHA-256 hash.
5. Processing and chunking must produce separate files.
6. Do not replace original documents with cleaned or generated text.

## Downloading

Run from the OpsPilot repository root:

```cmd
.venv\Scripts\python.exe scripts\download_corpus.py