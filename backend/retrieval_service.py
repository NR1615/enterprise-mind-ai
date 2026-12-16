import os
from opensearch_service import client, INDEX_NAME
from embedding_service import generate_embedding



def retrieve_documents(question: str, tenant_id: str, top_k: int = 3):

    question_embedding = generate_embedding(question)


    response = client.search(
        index=INDEX_NAME,
        body={
            "size": top_k,
            "_source": [
                "document_id",
                "source",
                "page",
                "text"
            ],
            "query": {
                "bool": {
                    "must": [
                        {
                            "knn": {
                                "embedding": {
                                    "vector": question_embedding,
                                    "k": top_k
                                }
                            }
                        }
                    ],
                    "filter": [
                        {
                            "term": {
                                "tenant_id": tenant_id
                            }
                        }
                    ]
                }
            }
        }
    )
    result=[]

   
    results = []

    for hit in response["hits"]["hits"]:
        document = hit["_source"]

        results.append({
            "document_id": document["document_id"],
            "source": document["source"],
            "page": document["page"],
            "text": document["text"],
            "score": hit["_score"]
        })

    return results

