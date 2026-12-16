import math
from embedding_service import generate_embedding


documents = [{
    "id": "policy-001",
    "title": "remote work policy",
    "text": "employees may work remotely three days per week"
},
{
    "id": "policy-002",
    "title": "vacation policy",
    "text": "employees are entitled to 15 days of paid vacation per year"
},
{
    "id": "policy-003",
    "title": "sick leave policy",
    "text": "employees are entitled to 5 days of paid sick leave per year"
}]


def cosine_similarity(vector_a: list[float], vector_b: list[float]) -> float:
    if len(vector_a) != len(vector_b):
        raise ValueError("Vectors must have the same length")

    dot_product = sum(a * b for a, b in zip(vector_a, vector_b))
    magnitude_a = math.sqrt(sum(a * a for a in vector_a))
    magnitude_b = math.sqrt(sum(b * b for b in vector_b))
    if magnitude_a == 0 or magnitude_b == 0:
        raise ValueError("Vectors must have non-zero magnitude")
    return dot_product / (magnitude_a * magnitude_b)


def build_index():
    indexed_documents=[]
    for doc in documents:
        vector=generate_embedding(doc["text"])

        indexed_documents.append({
            **doc,
            "embedding": vector
        })
    return indexed_documents


def search(query, indexed_documents, top_k=2):
    query_vector=generate_embedding(query)

    results = []

    for doc in indexed_documents:
        similarity=cosine_similarity(query_vector, doc["embedding"])

        results.append({
            "id": doc["id"],
            "title": doc["title"],
            "text": doc["text"],
            "score": similarity

        })

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top_k]


if __name__ == "__main__":
    print("building semantic search index")

    index=build_index()

    question="how often can i work from home"

    for result in search(question, index):
        print(f"ID: {result['id']}, Title: {result['title']}, Score: {result['score']:.4f}, Text: {result['text']}")