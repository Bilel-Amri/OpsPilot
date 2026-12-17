# OpsPilot RAG benchmark — draft v0.1

## Purpose
This is the first 50-question retrieval benchmark draft for the OpsPilot Kubernetes documentation RAG experiment. It compares V1 and V2 chunk corpora using the same questions, the same target Kubernetes minor version, and source-based relevance judgments.

## Dataset layout
- `benchmark_master_50.jsonl`: all 50 question records and answer outlines.
- `development_35.jsonl`: 35 questions for retrieval development and parameter tuning.
- `holdout_15.jsonl`: 15 questions reserved for the final frozen evaluation. Do not tune on these.
- `benchmark_master_50.csv`: human-readable review sheet.
- `provisional_qrels_source_candidates.jsonl`: source-level candidates and provisional grades. These are NOT finalized qrels.
- `validate_benchmark_sources.py`: local validator for candidate paths and section headings against your manifest and parsed corpus.
- `summary.json`: dataset counts and split summary.

## Design
- 50 questions total, matching the project specification target.
- 35 development / 15 holdout.
- 25 target Kubernetes v1.36 and 25 target Kubernetes v1.37.
- All six scenario folders are represented.
- SC-01, SC-02 and SC-04 are marked `mandatory_mvp`.
- SC-03 Pending Pod, SC-05 Missing ConfigMap and SC-06 Failed Liveness Probe are marked `conditional_extension`, consistent with the project specification. Their current scenario YAMLs must be reviewed before treating scenario-specific questions as final.

## Important distinction: question set vs gold qrels
Questions and answer outlines are drafted. `candidate_relevance_grade` values are provisional source-document candidates (2 = likely primary, 1 = supporting). They are not verified passage-level relevance judgments. Before final evaluation:
1. Run `validate_benchmark_sources.py` from the repository root to check that each candidate `source_path` exists in `docs/corpus/manifest.full.json` for the required version and that expected section headings appear in parsed JSON.
2. Review the automated report; it is only a path/heading check, not a relevance judgment. Open each candidate document and identify the exact supporting passage and source line range.
3. Confirm whether the passage actually supports the answer outline; remove or adjust weak candidates.
4. Convert the verified passage annotations into final qrels.
5. Freeze the qrels and then run V1/V2 on the same 35 development questions. Use the 15 holdout questions only once the retrieval configuration is frozen.

## Version rule
`cluster_kubernetes_version` is the version used for the incident context. `retrieval_version_filter` is set to the same minor version. The retriever must not return the other minor version in a version-filtered run. Do not mix v1.36 and v1.37 qrels when calculating version-sensitive retrieval metrics.

## Answerability labels
- `documentation_answerable`: the question asks for Kubernetes behavior or investigation guidance that official documentation can explain.
- `must_abstain_on_cause` / `must_not_assume_value` / related labels: documentation can explain what to inspect, but a specific incident claim requires operational evidence. The answer outline explicitly describes the safe response.

## Current limitations
- The benchmark was drafted from saved project specification, scenario-contract excerpts, the six folder names and the documentation corpus context already reviewed.
- SC-03/SC-05/SC-06 exact scenario YAML details were not available in the saved material inspected for this draft; those rows are intentionally marked for scenario-YAML review.
- Some candidate paths for scheduler, ConfigMap and dedicated probe pages are plausible official Kubernetes paths but have not yet been confirmed in the local 795-document manifest. Their `path_status` says so.
- This is a retrieval benchmark, not a root-cause accuracy benchmark. Retrieval metrics do not validate EQG or live MCP evidence collection.

## Install and validate in the OpsPilot repository
Copy the dataset files into `docs/research/rag-benchmark/` and copy `validate_benchmark_sources.py` into `scripts/`. Then run:

```cmd
.\.venv-embedding-lab\Scripts\python.exe scripts\validate_benchmark_sources.py
```

The validator writes `docs/research/rag-benchmark/source-validation-report.json`. It checks manifest paths, parsed-file existence and expected heading anchors. It deliberately leaves `final_qrels_ready` false until a human checks exact supporting passages.

## Suggested metrics
- Recall@5: fraction of questions with at least one relevant gold passage in the top five.
- MRR@10: reciprocal rank of the first relevant passage, averaged across questions.
- nDCG@10: graded ranking quality using finalized qrels.
- Version contamination: fraction of retrieved passages from a documentation minor version different from the requested cluster version. Target 0 for strict version-filtered runs.
- Citation support: proportion of returned answer citations that resolve to the judged source passage and support the associated claim.

## Suggested run protocol
1. Freeze query text, target versions and verified qrels.
2. Index V1 and V2 with the same embedding model, tokenizer, preprocessing, distance metric, and retrieval settings.
3. Run both with identical version filters and top-k values.
4. Tune only on `development_35.jsonl`.
5. Freeze configuration and run `holdout_15.jsonl` once.
6. Report per-scenario as well as aggregate results; 50 questions are exploratory and do not support broad generalization to all Kubernetes incidents.
