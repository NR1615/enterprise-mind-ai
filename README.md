# EnterpriseMind AI

[![CI](https://github.com/NR1615/enterprise-mind-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/NR1615/enterprise-mind-ai/actions/workflows/ci.yml)

A retrieval-augmented generation (RAG) assistant for company documents, built on AWS.
Admins upload PDFs; an event-driven pipeline chunks, embeds and indexes them; signed-in
users ask questions and get answers grounded in those documents, with page-level citations.

**Stack:** FastAPI · Amazon Bedrock (Nova, Titan Embeddings V2) · OpenSearch Serverless
(vector search) · Cognito · S3 · EventBridge · SQS · React + TypeScript + Vite · Docker ·
GitHub Actions

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI["React app"]
    end

    subgraph API["FastAPI backend"]
        AUTH["JWT check: Cognito access token"]
        UP["POST /api/documents/upload-url"]
        RAG["POST /rag/chat"]
    end

    subgraph Ingestion["Ingestion worker"]
        W["Validate event and PDF signature"]
        P["Chunk, embed, index"]
    end

    COG["Cognito"]
    S3[("S3")]
    EB["EventBridge"]
    SQS[("SQS")]
    BR["Amazon Bedrock"]
    OS[("OpenSearch Serverless kNN index")]

    UI -- "1. sign in (OAuth code + PKCE)" --> COG
    UI -- "2. request upload" --> UP
    UP -- "presigned POST" --> UI
    UI -- "3. upload PDF directly" --> S3
    S3 -- "Object Created" --> EB
    EB --> SQS
    SQS -- "long poll" --> W
    W --> P
    P -- "embed chunks" --> BR
    P -- "index chunks" --> OS

    UI -- "4. ask a question" --> RAG
    RAG -- "embed question, generate answer" --> BR
    RAG -- "kNN search with tenant filter" --> OS
    RAG -- "answer + citations" --> UI

    AUTH -. "guards" .-> UP
    AUTH -. "guards" .-> RAG
```

### Question flow

1. The browser sends the question with a Cognito **access token**. The API verifies its
   RS256 signature against Cognito's JWKS, plus issuer, expiry, `token_use` and `client_id`.
   The user's tenant comes from a `tenant_id` claim in that signed token, never from the request.
2. The question is embedded with Titan Text Embeddings V2 (512 dimensions, normalized).
3. OpenSearch Serverless returns the top-k nearest chunks for the tenant.
4. The chunks are numbered `[1]`, `[2]`… and sent to Bedrock with a system prompt that
   allows only the retrieved context, treats documents as untrusted input
   (prompt-injection defence), and requires citations.
5. If nothing is retrieved, the API answers "not found" **without calling the LLM**.

### Upload and ingestion flow

1. An admin asks the API for an upload URL. The API builds the S3 key itself (a UUID, never
   the filename) and returns a **presigned POST** limited to `application/pdf`, at most
   10 MiB, valid for 5 minutes.
2. The browser uploads straight to S3, so file bytes never pass through the API.
3. S3 emits an `Object Created` event → EventBridge → SQS.
4. The worker checks the bucket, the key prefix and the `%PDF-` magic bytes (with a ranged GET,
   not a full download), then extracts text per page, chunks it, embeds each chunk and indexes it.
5. The SQS message is deleted **only after every chunk is indexed**. A crash means SQS
   delivers the message again. Document IDs are deterministic, so a retry overwrites
   chunks instead of duplicating them.

## Design decisions

| Decision | Why |
|---|---|
| Presigned POST instead of uploading through the API | The API never holds file bytes: no memory spikes, no request timeouts, and S3 enforces type and size. |
| Server-generated S3 keys | A filename like `../../company/x.pdf` can't choose where a file lands. Covered by a test. |
| Queue between upload and indexing | Uploads stay fast, a slow or failed ingestion retries on its own, and the worker can scale separately from the API. |
| Tenant as a signed token claim | A Pre Token Generation Lambda copies `custom:tenant_id` into the access token, so the API trusts it with no lookup. Users can't write that attribute (app client `WriteAttributes`), and a token without a tenant gets 403: fail closed, never a default. |
| Access tokens only, `client_id` checked | ID tokens are for the client, not for API authorization. Checking `client_id` rejects tokens from other apps in the same user pool. |
| Layered backend (`api` → `services` → `core`) | HTTP concerns, business logic and AWS wiring change independently. Swapping the vector store touches one file. |
| One typed `Settings` object (pydantic-settings) | One place for every config value; a missing value fails at startup, not in the middle of a request. |
| AWS clients created lazily | Importing a module never contacts AWS, so the whole test suite runs offline, including in CI. |

## Project structure

```
backend/
  app/
    api/routes/    HTTP only: auth, chat, documents
    services/      rag, vector_store, embeddings, llm, pdf, storage, ingestion
    core/          config, AWS clients, JWT security, logging
    workers/       SQS ingestion worker
    schemas.py     request/response contracts
    main.py        app factory
  scripts/         one-off admin tasks (create the vector index)
  tests/           offline unit + API tests
frontend/          React + TypeScript (Vite), Cognito via Amplify
docker-compose.yml
.github/workflows/ci.yml
```

## Running locally

### Prerequisites

The AWS resources are provisioned outside this repo for now (infrastructure as code is
on the roadmap). You need:

- A **Cognito** user pool, app client and hosted domain, with callback
  `http://localhost:5173/auth/callback` and sign-out URL `http://localhost:5173/`.
  Put admins in a group named `Admins`.
- An **S3** bucket with EventBridge notifications on, and a CORS rule allowing `POST`
  from `http://localhost:5173`.
- An **EventBridge** rule sending the bucket's `Object Created` events to an **SQS** queue.
- An **OpenSearch Serverless** vector search collection.
- **Bedrock** model access for Titan Text Embeddings V2 and your chat model (default
  Amazon Nova Micro).
- A local AWS profile with access to all of the above (`aws sso login --profile <name>`).

Copy the example config files and fill them in:

```bash
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env.local
```

### With Docker

```bash
docker compose up --build                    # API on :8000, web app on :5173
docker compose --profile worker up --build   # also start the ingestion worker
```

### Without Docker

```bash
# backend
cd backend
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m scripts.create_index documents-v1 --apply   # once: create the vector index
uvicorn app.main:app --reload                # API on :8000
python -m app.workers.ingestion_worker       # in a second terminal

# frontend
cd frontend
npm ci
npm run dev                                  # http://localhost:5173
```

API docs (OpenAPI) are at http://localhost:8000/docs.

## Testing

```bash
cd backend
pytest                       # unit + API tests, fully offline
ruff check . && ruff format --check .
```

CI runs the same checks, plus the frontend lint and type-checked build and both Docker
image builds, on every pull request.

## Known limitations

These are deliberate next steps, not hidden problems. Each is marked `TODO(phase-1)`
in the code.

- **Ingestion doesn't record the uploader's tenant yet.** Questions are already scoped to
  the signed `tenant_id` claim in the user's access token, but the worker still writes
  every document under the `demo` tenant.
- **Private uploads aren't indexed yet.** They're stored in S3 under the user's prefix, but
  the worker only ingests `company/` documents.
- **The tenant filter runs after the kNN search**, so it can return fewer than k results.
  The fix is to filter inside the kNN query.
- **Invalid SQS messages are retried** instead of being dropped right away.
- **Ingestion is sequential.** Chunks are embedded and indexed one at a time, not in batches.

## Roadmap

- **Phase 1, correctness and security:** real tenant and owner access control, private
  document indexing, filtering inside the kNN query, batched ingestion, document status
  tracking.
- **Phase 2, retrieval quality:** an evaluation harness (golden question set, recall@k,
  MRR, faithfulness), then better chunking, hybrid keyword + vector search, reranking,
  conversation memory and streamed answers, each judged by its measured effect.
- **Phase 3, production:** infrastructure as code, cloud deployment, structured logs with
  request IDs, per-request latency and token-cost metrics, rate limiting.
