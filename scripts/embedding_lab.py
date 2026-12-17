
"""
OpsPilot Embedding Lab - Lesson 01

Purpose:
1. Load a pretrained embedding model.
2. Encode three Kubernetes documentation passages.
3. Encode three incident questions.
4. Calculate cosine similarities.
5. Inspect vector dimensions and retrieval ranking.

This is a learning experiment, not the full corpus pipeline.
"""

from __future__ import annotations

from sentence_transformers import SentenceTransformer


# ---------------------------------------------------------
# 1. Model configuration
# ---------------------------------------------------------

MODEL_NAME = "BAAI/bge-small-en-v1.5"

# BGE recommends this instruction for short queries
# searching for relevant passages.
QUERY_INSTRUCTION = (
    "Represent this sentence for searching relevant passages: "
)


# ---------------------------------------------------------
# 2. Small Kubernetes documentation corpus
# ---------------------------------------------------------

DOCUMENTS = [
    {
        "id": "DOC-01",
        "title": "CrashLoopBackOff",
        "text": (
            "CrashLoopBackOff means a container repeatedly "
            "fails to start. Kubernetes waits before attempting "
            "to restart the container again, increasing the "
            "delay between attempts."
        ),
    },
    {
        "id": "DOC-02",
        "title": "ImagePullBackOff",
        "text": (
            "ImagePullBackOff means Kubernetes cannot pull "
            "the requested container image from its registry. "
            "Check the image name, registry availability, "
            "and imagePullSecrets."
        ),
    },
    {
        "id": "DOC-03",
        "title": "OOMKilled",
        "text": (
            "OOMKilled means the container was terminated "
            "after exceeding its memory limit. Investigate "
            "container memory usage and configured resource limits."
        ),
    },
]


# ---------------------------------------------------------
# 3. Incident questions
# ---------------------------------------------------------

QUERIES = [
    {
        "id": "Q-01",
        "text": (
            "Why does my application container keep "
            "restarting after it exits?"
        ),
    },
    {
        "id": "Q-02",
        "text": (
            "Why does my Pod fail when Kubernetes tries "
            "to download its image?"
        ),
    },
    {
        "id": "Q-03",
        "text": (
            "Was my container killed because it used "
            "more memory than allowed?"
        ),
    },
]


# ---------------------------------------------------------
# 4. Main experiment
# ---------------------------------------------------------

def main() -> None:
    print("=" * 65)
    print("OPS PILOT - EMBEDDING LAB")
    print("=" * 65)

    # Load the pretrained model on CPU.
    print(f"\nLoading model: {MODEL_NAME}")

    model = SentenceTransformer(
        MODEL_NAME,
        device="cpu",
    )

    # Inspect actual model properties.
    print("\nMODEL INFORMATION")
    print("-" * 65)
    print("Model name:", MODEL_NAME)
    print("Embedding dimensions:", model.get_sentence_embedding_dimension())
    print("Maximum sequence length:", model.max_seq_length)
    print("Similarity function:", model.similarity_fn_name)

    # Prepare document texts.
    document_texts = [
        document["text"] for document in DOCUMENTS
    ]

    # Encode all documentation passages.
    # normalize_embeddings=True produces unit-length vectors.
    print("\nEncoding documentation passages...")

    document_embeddings = model.encode(
        document_texts,
        normalize_embeddings=True,
        convert_to_tensor=True,
        show_progress_bar=False,
    )

    # Add the BGE retrieval instruction to queries only.
    query_texts = [
        QUERY_INSTRUCTION + query["text"]
        for query in QUERIES
    ]

    print("Encoding incident questions...")

    query_embeddings = model.encode(
        query_texts,
        normalize_embeddings=True,
        convert_to_tensor=True,
        show_progress_bar=False,
    )

    # Inspect vector shapes.
    print("\nEMBEDDING SHAPES")
    print("-" * 65)
    print("Document embeddings:", tuple(document_embeddings.shape))
    print("Query embeddings:", tuple(query_embeddings.shape))

    # Show a few coordinates from the first document vector.
    first_vector = document_embeddings[0].cpu().tolist()

    print("\nFIRST DOCUMENT VECTOR")
    print("-" * 65)
    print("Document:", DOCUMENTS[0]["title"])
    print("First 8 dimensions:")
    print(first_vector[:8])

    # Calculate cosine similarities between every query
    # and every documentation passage.
    scores = model.similarity(
        query_embeddings,
        document_embeddings,
    )

    print("\nRETRIEVAL RESULTS")
    print("=" * 65)

    for query_index, query in enumerate(QUERIES):
        print(f"\nQuestion {query['id']}: {query['text']}")
        print("-" * 65)

        # Sort document indices by descending similarity.
        ranking = sorted(
            range(len(DOCUMENTS)),
            key=lambda index: scores[query_index][index].item(),
            reverse=True,
        )

        for rank, document_index in enumerate(ranking, start=1):
            score = scores[query_index][document_index].item()
            document = DOCUMENTS[document_index]

            print(
                f"{rank}. {document['id']} | "
                f"{document['title']} | "
                f"Cosine similarity: {score:.4f}"
            )

    print("\n" + "=" * 65)
    print("EXPERIMENT COMPLETED")
    print("=" * 65)


if __name__ == "__main__":
    main()
