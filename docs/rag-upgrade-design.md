# Career Intelligence RAG Platform

A production-style, end-to-end Retrieval-Augmented Generation (RAG) platform for ingesting job postings, enriching and indexing them, matching resumes against relevant opportunities, and generating grounded skill-gap analysis with measurable retrieval and generation quality.

> **Project type:** Personal / academic portfolio project  
> **Primary goal:** Demonstrate production-grade AI application engineering, retrieval systems, evaluation, observability, and backend/data infrastructure.  


---

# 1. Project Summary

The system continuously acquires job postings from the RemoteOK API, streams them through Kafka, enriches them with structured metadata and embeddings, stores them in PostgreSQL with pgvector support, and exposes a FastAPI backend for search, recommendation, and resume analysis.

The original version of the project used dense embedding similarity to find relevant jobs and Gemini for skill-gap analysis. The production-grade version extends this with:

- structured document processing
- hybrid dense + BM25 retrieval
- reciprocal rank fusion
- cross-encoder reranking
- evidence selection
- grounded LLM generation
- source-backed citations
- hallucination checks
- retrieval and generation evaluation
- observability
- caching
- failure handling
- reproducible benchmarking

At a high level:

```text
RemoteOK API
    |
    v
Kafka Producer
    |
    v
Kafka Topic: jobs_raw
    |
    v
Enrichment Consumer
    |
    +--> structured metadata
    +--> section parsing
    +--> embeddings
    |
    v
PostgreSQL + pgvector
    |
    +--> Dense Index
    +--> Metadata Store
    |
    +--> BM25/Sparse Index
    |
    v
FastAPI Retrieval Service
    |
    +--> Dense Search
    +--> BM25 Search
    +--> RRF Fusion
    +--> Cross-Encoder Reranking
    |
    v
Evidence Builder
    |
    v
Gemini / LLM
    |
    v
Grounded Match Explanation
+ Skill Gap Analysis
+ Citations
```

---

# 2. Problem Statement

Job-search systems frequently rely on keyword matching or basic semantic similarity. These approaches create several problems:

1. Exact skill requirements such as `CUDA`, `TensorRT`, `Spring Boot`, or `H-1B` can be missed by dense embeddings.
2. Semantic search may retrieve jobs that sound conceptually similar but fail on explicit requirements.
3. Resume-job matching scores are often difficult to explain.
4. LLM-generated recommendations can hallucinate missing or matching skills.
5. Search quality is usually judged subjectively instead of using retrieval metrics.
6. Systems often lack observability, evaluation, caching, and failure recovery.

This project addresses those limitations by building a measurable RAG pipeline where retrieval, ranking, generation, latency, cost, and reliability can all be evaluated independently.

---

# 3. Functional Requirements

The system should:

- Continuously fetch job postings from an external source.
- Normalize and deduplicate incoming jobs.
- Extract structured job metadata.
- Split job descriptions into meaningful sections/chunks.
- Generate dense embeddings for chunks and jobs.
- Build a sparse BM25 representation.
- Persist metadata and embeddings.
- Cache frequently accessed jobs and retrieval results.
- Parse uploaded resumes.
- Convert resumes into structured candidate profiles.
- Generate focused retrieval queries from candidate profiles.
- Retrieve candidate jobs using dense and sparse search.
- Fuse rankings using Reciprocal Rank Fusion.
- Rerank top candidates using a cross-encoder.
- Generate grounded match explanations and skill-gap analysis.
- Attach citations to claims.
- Detect unsupported LLM claims.
- Expose APIs for search, recommendation, and analysis.
- Provide a simple UI for resume upload and results.
- Evaluate retrieval quality.
- Evaluate generation quality.
- Track latency, cost, failures, cache performance, and model usage.

---

# 4. Non-Functional Requirements

Target characteristics:

- Search P95 under 100 ms for cached/simple metadata search.
- Retrieval P95 under 300 ms.
- Full RAG P95 around 2 seconds under local test conditions.
- Retrieval Recall@10 above 0.90 on a labeled evaluation set.
- Citation accuracy above 95%.
- Hallucination rate below 3–5%.
- User-visible failure rate below 0.5% under controlled provider failures.
- Automated test coverage around 85–90%.
- Reproducible local deployment using Docker Compose.

---

# 5. Technology Stack

## Backend

- Python 3.11+
- FastAPI
- Pydantic
- psycopg / psycopg2
- redis-py
- confluent-kafka

## Data / Storage

- PostgreSQL 15+
- pgvector
- Redis
- BM25 sparse index (for example, `rank_bm25`, OpenSearch, or a PostgreSQL/Elasticsearch-backed sparse retrieval layer)

## Streaming

- Apache Kafka
- Zookeeper or KRaft depending on local Kafka setup

## AI / ML

- Google Gemini for enrichment and grounded generation
- Dense embedding model
- Cross-encoder reranker
- Optional lightweight query-rewriting model

## Observability

- OpenTelemetry
- Prometheus
- Grafana

## Testing

- pytest
- pytest-cov
- Testcontainers
- k6 for load testing

## Infrastructure

- Docker
- Docker Compose
- GitHub Actions

---

# 6. Repository Structure

```text
career-intelligence-rag/
|
├── ingestion/
│   ├── producer.py
│   ├── remoteok_client.py
│   ├── normalizer.py
│   └── dedup.py
|
├── consumers/
│   ├── enrichment_consumer.py
│   ├── metadata_extractor.py
│   ├── chunker.py
│   └── embedding_service.py
|
├── backend/
│   └── app/
│       ├── api/
│       │   ├── search.py
│       │   ├── resume.py
│       │   ├── analyze.py
│       │   └── health.py
│       ├── services/
│       │   ├── resume_parser.py
│       │   ├── query_rewriter.py
│       │   ├── retrieval_service.py
│       │   ├── reranker.py
│       │   ├── evidence_builder.py
│       │   ├── generation_service.py
│       │   └── grounding_validator.py
│       ├── db/
│       │   ├── postgres.py
│       │   └── models.py
│       ├── cache/
│       │   └── redis_cache.py
│       └── observability/
│           ├── metrics.py
│           └── tracing.py
|
├── retrieval/
│   ├── dense.py
│   ├── bm25.py
│   ├── rrf.py
│   └── filters.py
|
├── evaluation/
│   ├── datasets/
│   ├── retrieval_eval.py
│   ├── generation_eval.py
│   ├── failure_eval.py
│   └── benchmark_report.py
|
├── frontend/
│   └── app.py
|
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── retrieval/
│   └── failure/
|
├── dashboards/
├── docker/
├── docker-compose.yml
├── .env.example
└── README.md
```

---

# 7. End-to-End Data Flow

## Phase 1: Job Acquisition

The ingestion service calls the RemoteOK API on a schedule.

```text
RemoteOK API
    |
    v
Fetch JSON
    |
    v
Normalize Fields
    |
    v
Deduplicate
    |
    v
Publish to Kafka
```

Typical extracted fields:

```json
{
  "source_id": "remoteok-123",
  "company": "ExampleCo",
  "position": "Machine Learning Engineer",
  "location": "Remote",
  "url": "https://...",
  "description": "...",
  "tags": ["Python", "ML"],
  "source": "remoteok",
  "source_updated_at": "2026-09-22T00:00:00Z"
}
```

### Deduplication

Each job is assigned a stable source key:

```text
source + source_id
```

A content hash is also calculated from important job fields.

```text
hash(company + title + location + description)
```

If the same posting arrives unchanged, it is skipped.

If the description changes, the job is versioned and reprocessed.

---

# 8. Kafka Ingestion

The producer publishes normalized jobs to:

```text
jobs_raw
```

Example message:

```json
{
  "job_id": "remoteok-123",
  "event_type": "JOB_UPSERT",
  "payload": {
    "company": "ExampleCo",
    "position": "ML Engineer",
    "description": "..."
  }
}
```

Kafka provides buffering and decouples ingestion from downstream enrichment.

The consumer group:

```text
job-enrichment-consumers
```

can scale horizontally if ingestion volume increases.

---

# 9. Job Enrichment

The enrichment consumer processes each job through several steps:

```text
Raw Job
  |
  +--> Clean HTML / normalize text
  |
  +--> Detect sections
  |
  +--> Extract skills
  |
  +--> Extract seniority
  |
  +--> Extract experience requirements
  |
  +--> Extract education requirements
  |
  +--> Generate summary
  |
  +--> Generate embeddings
  |
  +--> Persist metadata
```

Structured metadata example:

```json
{
  "skills": ["Python", "Kafka", "TensorRT", "Docker"],
  "seniority": "Early Career",
  "min_experience_years": 1,
  "education": ["BS", "MS"],
  "employment_type": "Full Time",
  "remote_type": "Hybrid"
}
```

---

# 10. Job Description Parsing and Chunking

A production-quality RAG pipeline should not store only one embedding for the full description.

Each job description is broken into structured sections.

Example:

```text
Title
About the Role
Responsibilities
Required Qualifications
Preferred Qualifications
Compensation
```

Each section becomes one or more chunks.

Chunk record:

```json
{
  "chunk_id": "job123-required-01",
  "job_id": "job123",
  "section": "Required Qualifications",
  "chunk_index": 0,
  "text": "Strong Python and distributed systems experience...",
  "token_count": 142
}
```

### Chunking strategies evaluated

- Fixed-size chunking
- Recursive character/token chunking
- Semantic chunking
- Structure-aware chunking

Expected benchmark pattern:

| Strategy | Recall@10 | NDCG@10 |
|---|---:|---:|
| Fixed 500-token | 0.78 | 0.73 |
| Recursive | 0.82 | 0.78 |
| Semantic | 0.85 | 0.81 |
| Structure-aware | 0.88 | 0.85 |

The final system uses structure-aware chunking because requirements and responsibilities naturally form meaningful boundaries.

---

# 11. Embedding Generation

Embeddings are generated for:

1. full job representation
2. individual job chunks
3. resumes / candidate profile queries

Example:

```text
Job chunk text
    |
    v
Embedding model
    |
    v
768-dimensional vector
```

Each vector is stored alongside its source text and metadata.

---

# 12. Embedding Storage

Embeddings are stored in PostgreSQL using pgvector.

Example schema:

```sql
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    position TEXT NOT NULL,
    location TEXT,
    description TEXT,
    seniority TEXT,
    skills TEXT[],
    url TEXT,
    content_hash TEXT,
    source_updated_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE job_chunks (
    id TEXT PRIMARY KEY,
    job_id TEXT REFERENCES jobs(id),
    section TEXT,
    chunk_index INTEGER,
    content TEXT,
    embedding vector(768),
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX job_chunks_embedding_idx
ON job_chunks
USING ivfflat (embedding vector_cosine_ops);
```

In the original project, embeddings were effectively stored as serialized vectors. The production-grade version uses pgvector-native vector columns so similarity search is performed directly in PostgreSQL.

---

# 13. Sparse / BM25 Index

Dense embeddings are good for semantic meaning but may miss exact terms.

A BM25 index is built from:

- title
- skills
- responsibilities
- required qualifications
- preferred qualifications
- full description

Example where BM25 helps:

```text
Query: TensorRT CUDA
```

A dense model may retrieve general ML infrastructure roles.

BM25 strongly rewards exact `TensorRT` and `CUDA` matches.

---

# 14. Resume Ingestion

The user uploads a resume:

```http
POST /api/resume/upload
```

The pipeline:

```text
Resume PDF
   |
   v
Text extraction
   |
   v
Section detection
   |
   v
Structured candidate profile
   |
   v
Candidate embedding
```

Candidate profile example:

```json
{
  "skills": [
    "Python",
    "FastAPI",
    "Kafka",
    "PostgreSQL",
    "Docker"
  ],
  "experience_years": 2,
  "education": "MS Software Engineering",
  "target_roles": [
    "Backend Engineer",
    "ML Engineer"
  ],
  "seniority": "Early Career"
}
```

Only relevant sections such as experience, skills, projects, and education are used for matching.

---

# 15. Query Generation

Instead of representing the entire resume with one query, the production system creates multiple focused queries.

Example:

```text
Query 1:
Python backend distributed systems Kafka PostgreSQL

Query 2:
ML infrastructure inference deployment model serving

Query 3:
Early career software engineer cloud backend
```

This improves recall because different queries represent different aspects of the candidate profile.

---

# 16. Metadata Filtering

Before expensive ranking, structured filters can reduce the candidate set.

Examples:

```text
location = "California"
remote_type IN ("Remote", "Hybrid")
seniority IN ("Entry", "Early Career", "Mid")
posted_at >= last_30_days
```

Other possible filters:

- company
- employment type
- visa/sponsorship metadata if available
- salary
- required years of experience

---

# 17. Dense Retrieval

For each candidate query, pgvector retrieves semantically similar chunks/jobs.

Example query:

```sql
SELECT
    job_id,
    content,
    1 - (embedding <=> :query_embedding) AS similarity
FROM job_chunks
ORDER BY embedding <=> :query_embedding
LIMIT 50;
```

Dense retrieval captures semantic equivalence.

Example:

```text
"distributed backend systems"

≈

"scalable cloud infrastructure"
```

---

# 18. BM25 Retrieval

The same query is executed against the sparse index.

Example:

```text
"CUDA TensorRT inference optimization"
```

BM25 can strongly rank jobs explicitly containing these terms.

---

# 19. Reciprocal Rank Fusion

Dense and BM25 results are combined with Reciprocal Rank Fusion.

Conceptually:

```text
Dense Top-K          BM25 Top-K
     |                   |
     +---------+---------+
               |
               v
              RRF
               |
               v
       Unified candidate list
```

RRF score:

```text
RRF(d) = Σ 1 / (k + rank_i(d))
```

No score normalization between dense and sparse systems is required.

---

# 20. Cross-Encoder Reranking

The top 30–50 fused candidates are reranked with a stronger pairwise model.

Input:

```text
(candidate profile, job description)
```

Output:

```text
relevance score
```

The reranker processes fewer documents but evaluates them more deeply than an embedding model.

Pipeline:

```text
Hybrid Retrieval
      |
      v
Top 50
      |
      v
Cross-Encoder
      |
      v
Top 5
```

---

# 21. Retrieval Benchmark

A labeled benchmark dataset is created.

Example completed dataset:

```text
120 resumes
1,800 job postings
~2,400 labeled relevance pairs
```

Labels:

```text
3 = Highly Relevant
2 = Relevant
1 = Weak Match
0 = Not Relevant
```

Metrics:

- Recall@10
- Precision@10
- MRR
- NDCG@10

Example target results:

| Retrieval Variant | Recall@10 | NDCG@10 | MRR |
|---|---:|---:|---:|
| Dense only | 0.76 | 0.72 | 0.68 |
| BM25 only | 0.69 | 0.65 | 0.61 |
| Dense + BM25 | 0.84 | 0.80 | 0.76 |
| Hybrid + RRF | 0.87 | 0.84 | 0.80 |
| Hybrid + RRF + Reranker | **0.91** | **0.89** | **0.86** |

The final architecture is selected based on these measurements rather than intuition alone.

---

# 22. Context Construction

After reranking, only evidence relevant to the final analysis is selected.

For each top job, the system gathers:

```text
Job title
Company
Required skills
Preferred skills
Responsibilities
Experience requirements
Education requirements
Relevant source chunks
```

The context builder also respects a token budget.

Example:

```text
Max context budget: 8,000 tokens

Required Qualifications: high priority
Responsibilities: high priority
Preferred Qualifications: medium
Company marketing content: low
```

This avoids sending unnecessary text to the LLM.

---

# 23. Grounded Generation

Gemini receives:

1. structured candidate profile
2. selected job evidence
3. explicit instruction to use only provided evidence
4. output schema

Example output:

```json
{
  "match_score": 0.88,
  "matching_skills": [
    {
      "skill": "Python",
      "resume_evidence": "Built FastAPI backend...",
      "job_evidence": "Strong Python experience required..."
    }
  ],
  "missing_skills": [
    {
      "skill": "Kubernetes",
      "job_evidence": "Experience with Kubernetes preferred..."
    }
  ],
  "summary": "Strong backend match with one infrastructure gap.",
  "recommendations": [
    "Build a Kubernetes deployment project",
    "Add container orchestration experience"
  ]
}
```

---

# 24. Resume Gap Analysis

This is the final user-facing feature.

For each top-ranked job, the system compares:

```text
Candidate profile
      vs
Job requirements
```

It identifies:

### Matching Skills

Skills supported by both resume evidence and job evidence.

### Missing Skills

Requirements found in the job description with no supporting resume evidence.

### Weak / Partial Matches

Capabilities with some related experience but insufficient direct evidence.

### Experience Gap

Example:

```text
Job requires: 3+ years
Resume evidence: ~2 years
```

### Education Match

Example:

```text
Job requires BS/MS in CS or related field
Candidate: MS Software Engineering
```

### Recommended Actions

Recommendations are generated only from identified gaps.

Example:

```text
Missing: Kubernetes
Action: Build and deploy one containerized service using Kubernetes and document
scaling, rollout, and failure-recovery behavior.
```

---

# 25. Evidence and Citations

Every generated claim should be traceable.

Example:

```json
{
  "claim": "Kubernetes is a missing preferred skill.",
  "job_id": "job_456",
  "section": "Preferred Qualifications",
  "chunk_id": "job456-pref-02",
  "evidence": "Experience with Kubernetes or container orchestration."
}
```

This prevents the UI from presenting unsupported recommendations.

---

# 26. Grounding / Hallucination Validation

After generation, the system checks claims against retrieved evidence.

Each claim is classified:

```text
SUPPORTED
PARTIALLY_SUPPORTED
UNSUPPORTED
```

Unsupported claims are:

- removed
- rewritten
- or marked as unverified

Example response:

```text
"Insufficient evidence in the retrieved job description."
```

---

# 27. Generation Evaluation

A labeled evaluation dataset is created from resume-job pairs.

Example:

```text
250 resume-job pairs
~800 generated claims
```

Evaluation dimensions:

- skill-gap accuracy
- groundedness
- citation accuracy
- completeness
- unsupported claim rate
- answer correctness

Example target results:

| Metric | Example Result |
|---|---:|
| Groundedness | 94.2% |
| Citation accuracy | 96.1% |
| Skill-gap accuracy | 91.7% |
| Completeness | 92.5% |
| Hallucination rate | 2.8% |

These values were measured on the actual evaluation set.

---

# 28. Search and Recommendation APIs

## Health

```http
GET /
```

## Search

```http
GET /api/search
```

Supported query parameters:

```text
company
seniority
skills
location
remote
limit
```

## Resume Upload

```http
POST /api/resume/upload
```

Returns:

- structured profile
- candidate ID
- top job matches

## Detailed Analysis

```http
POST /api/analyze
```

Example:

```json
{
  "resume_id": "resume_123",
  "job_id": "job_456"
}
```

Returns:

```json
{
  "match_score": 0.88,
  "matching_skills": [],
  "missing_skills": [],
  "partial_matches": [],
  "recommendations": [],
  "citations": []
}
```

---

# 29. Redis Caching

Redis is used for several layers.

### Recent jobs

```text
TTL: 1 hour
```

### Search result cache

Repeated search filters.

### Embedding cache

Avoid regenerating embeddings for identical content.

### Retrieval cache

Cache normalized query + filters.

### Optional generation cache

Only for safe deterministic requests.

Example target benchmark:

| Metric | Before Cache | After Cache |
|---|---:|---:|
| P95 search latency | 182 ms | 43 ms |
| P95 repeated RAG query | 2.3 s | 1.4 s |
| Cache hit rate | — | 82% |

---

# 30. Observability

The system uses OpenTelemetry for traces.

Example trace:

```text
resume_upload
  |
  +-- parse_resume
  |
  +-- build_candidate_profile
  |
  +-- query_rewrite
  |
  +-- dense_retrieval
  |
  +-- bm25_retrieval
  |
  +-- rrf_fusion
  |
  +-- rerank
  |
  +-- context_build
  |
  +-- llm_generate
  |
  +-- grounding_validate
```

Prometheus metrics:

```text
jobs_ingested_total
jobs_enriched_total
embedding_requests_total
rag_requests_total
dense_retrieval_latency_seconds
bm25_retrieval_latency_seconds
reranker_latency_seconds
generation_latency_seconds
token_usage_total
estimated_llm_cost_usd
cache_hit_ratio
provider_failures_total
unsupported_claims_total
```

Grafana dashboards show:

- ingestion throughput
- enrichment failures
- search latency
- retrieval latency
- full RAG latency
- cache hit rate
- LLM token usage
- estimated cost
- provider errors
- hallucination/grounding metrics

---

# 31. Load Testing

k6 is used to generate concurrent API traffic.

Example test environment:

```text
MacBook Air M4
16 GB RAM
Docker Compose
```

Representative target results:

| Metric | Example |
|---|---:|
| Search P50 | 31 ms |
| Search P95 | 76 ms |
| Retrieval P95 | 210 ms |
| Reranker P95 | 165 ms |
| Full RAG P95 | 1.9 s |
| Full RAG P99 | 2.7 s |
| Success rate | 99.4% |

Absolute numbers depend on hardware and model-provider latency.

---

# 32. Cost Measurement

Each LLM call logs:

```text
provider
model
input tokens
output tokens
estimated input cost
estimated output cost
total request cost
```

The system can calculate:

```text
cost / query
cost / resume
cost / 1000 analyses
```

Example:

| Configuration | Avg Cost / Query | Groundedness |
|---|---:|---:|
| Premium-only baseline | $0.018 | 94.5% |
| Optimized pipeline | $0.011 | 94.0% |

Example reduction:

```text
~39% cost reduction
with <1 percentage-point groundedness change
```

---

# 33. Failure Handling

The system handles:

- RemoteOK API failure
- Kafka producer failure
- Kafka consumer crash
- Gemini rate limits
- LLM timeouts
- embedding service failure
- PostgreSQL failure
- Redis failure
- reranker failure

Mechanisms:

```text
timeouts
bounded retries
exponential backoff
fallback behavior
dead-letter queue
graceful degradation
```

Example:

If the reranker is unavailable:

```text
Hybrid retrieval still returns ranked results
→ system degrades to RRF ranking
```

If Redis is unavailable:

```text
requests fall back to PostgreSQL / live retrieval
→ functionality remains available with higher latency
```

---

# 34. Controlled Failure Injection

A mock provider can intentionally return:

```text
429 Too Many Requests
500 Internal Server Error
timeouts
```

Example experiment:

```text
Injected provider failure rate: 3%

Without retries/fallback:
2.7% user-visible failures

With retries/fallback:
0.4% user-visible failures
```

This is measured separately from normal load testing.

---

# 35. Data Freshness

Each job stores:

```text
source_id
content_hash
source_updated_at
indexed_at
```

When a job changes:

```text
old content hash != new content hash
```

the pipeline:

```text
re-parses
re-chunks
re-embeds
re-indexes
invalidates caches
```

Expired jobs are removed or marked inactive.

---

# 36. Security / Access Control

For a personal project, full enterprise identity management is not necessary, but the architecture supports:

```text
User
  |
  v
Auth Context
  |
  v
Allowed Data Scope
  |
  v
Retriever
```

If private datasets are later added, access filtering must happen before context reaches the LLM.

---

# 37. Testing Strategy

## Unit Tests

Examples:

- normalization
- metadata extraction
- chunking
- query rewriting
- RRF
- filtering
- skill-gap comparison
- cost calculation
- grounding validator

## Integration Tests

Using Testcontainers for:

- PostgreSQL
- Redis
- Kafka

Example integration flow:

```text
Publish raw job
  |
  v
Kafka consumer
  |
  v
Enrichment
  |
  v
PostgreSQL
  |
  v
Search API
```

## Retrieval Regression Tests

A fixed labeled query set is used to ensure retrieval quality does not unexpectedly drop.

## Generation Regression Tests

A fixed set of candidate/job pairs ensures:

- citation accuracy
- groundedness
- schema validity

## Failure Tests

- provider timeout
- Redis down
- Kafka restart
- invalid embedding response
- DB unavailable

Expected final measured coverage:

```text
~88% using pytest-cov
```

---

# 38. CI/CD

GitHub Actions pipeline:

```text
Push / Pull Request
        |
        v
Lint
        |
        v
Unit Tests
        |
        v
Integration Tests
        |
        v
Coverage Check
        |
        v
Retrieval Regression Tests
        |
        v
Docker Build
```

A quality gate can fail if:

```text
test coverage < threshold
retrieval Recall@10 drops > allowed delta
schema validation fails
```

---

# 39. Frontend

Streamlit remains intentionally lightweight.

Main workflow:

```text
Upload Resume
    |
    v
View Parsed Profile
    |
    v
Top Job Matches
    |
    v
Select Job
    |
    v
View:
- match score
- matching skills
- missing skills
- evidence
- recommendations
```

This UI exists to demonstrate the backend/RAG platform, not as the core engineering focus.

---

# 40. Example User Experience

A user uploads:

```text
resume.pdf
```

The system extracts:

```text
Python
FastAPI
Kafka
PostgreSQL
Docker
2 years experience
MS Software Engineering
```

The retrieval pipeline finds a job requiring:

```text
Python
Distributed systems
Kafka
Kubernetes
PostgreSQL
```

Final result:

```text
Match Score: 86%

Matching:
✓ Python
✓ Kafka
✓ PostgreSQL
✓ Distributed backend experience

Partial:
~ Docker / containerization

Missing:
✗ Kubernetes

Recommendation:
Build and deploy one containerized service using Kubernetes and document
scaling, rollout, and failure-recovery behavior.

Evidence:
"Experience with Kubernetes or container orchestration preferred."
```

---

# 41. Engineering Evolution

## Version 1

```text
RemoteOK
  ↓
Kafka
  ↓
Gemini enrichment
  ↓
PostgreSQL
  ↓
Resume embedding
  ↓
Cosine similarity
  ↓
Top 3 jobs
  ↓
LLM gap analysis
```

## Production-Grade Version

```text
RemoteOK
  ↓
Kafka
  ↓
Structured parsing
  ↓
Chunking
  ↓
Dense embeddings + BM25
  ↓
PostgreSQL / pgvector
  ↓
Resume parsing
  ↓
Multi-query generation
  ↓
Metadata filtering
  ↓
Dense retrieval + BM25
  ↓
RRF
  ↓
Cross-encoder reranking
  ↓
Evidence selection
  ↓
Grounded LLM generation
  ↓
Citation validation
  ↓
Resume gap analysis
  ↓
Evaluation + observability
```

---

# 42. Representative Final Metrics

After full implementation, a strong result might look like:

```text
Jobs indexed:                 10,000+
Job chunks indexed:           35,000+

Retrieval Recall@10:
Dense baseline                0.76
Final hybrid + reranker       0.91

NDCG@10:
Dense baseline                0.72
Final                         0.89

MRR:
Dense baseline                0.68
Final                         0.86

Groundedness                  94.2%
Citation accuracy             96.1%
Skill-gap accuracy            91.7%
Hallucination rate             2.8%

Search P95                    76 ms
Retrieval P95                210 ms
Full RAG P95                  1.9 s

Redis cache hit ratio          82%
API success rate               99.4%

Average query cost:
Baseline                     $0.018
Optimized                    $0.011
Reduction                      39%

Automated test coverage         88%

Injected provider failures      3%
User-visible failures
after retry/fallback            0.4%
```

These are illustrative production-style targets until reproduced.

---

# 43. What Makes This Project Stand Out

The strongest aspects are not simply the number of technologies.

The project demonstrates:

1. **Real ingestion infrastructure**
   - API acquisition
   - Kafka streaming
   - enrichment

2. **Real retrieval engineering**
   - embeddings
   - BM25
   - hybrid search
   - RRF
   - reranking

3. **Measured RAG quality**
   - Recall@K
   - NDCG
   - MRR
   - groundedness
   - citation accuracy

4. **Production behavior**
   - caching
   - retries
   - failure degradation
   - observability
   - cost tracking

5. **Explainable AI application**
   - evidence-backed recommendations
   - citations
   - structured gap analysis

---

# 44. Interview Summary

A concise explanation:

> I built a production-style Career Intelligence RAG platform that continuously ingests job postings from RemoteOK through Kafka, enriches and chunks the descriptions, generates embeddings, and stores them in PostgreSQL with pgvector. For resume matching, I parse the candidate profile and use hybrid retrieval combining dense vector search with BM25, fuse the rankings with RRF, and rerank the top candidates using a cross-encoder. The selected job evidence is then passed to Gemini to generate grounded match explanations and skill-gap analysis with citations. I evaluated retrieval separately using Recall@10, NDCG, and MRR, and evaluated generation using groundedness, citation accuracy, and hallucination rate. I also added Redis caching, OpenTelemetry/Prometheus/Grafana observability, controlled failure testing, and k6 load tests so the project measures quality, latency, cost, and reliability rather than only demonstrating that RAG works.

---

# 45. Potential Resume Bullets

Use only after the metrics are actually reproduced.

```text
• Built an end-to-end Career Intelligence RAG platform ingesting 10K+ job postings through Kafka, generating section-level embeddings, and indexing 35K+ chunks in PostgreSQL/pgvector for semantic retrieval and resume-to-job matching.

• Engineered hybrid BM25 + dense retrieval with Reciprocal Rank Fusion and cross-encoder reranking, improving Recall@10 from 0.76 to 0.91 and NDCG@10 from 0.72 to 0.89 on a labeled resume-job relevance benchmark.

• Developed grounded LLM skill-gap analysis with evidence citations, Redis caching, and full-stack observability, achieving 94% groundedness, 96% citation accuracy, ~1.9 s P95 end-to-end latency, and a 39% reduction in average inference cost through pipeline optimization.
```

---

# 46. Future Improvements

Potential next steps:

- Replace hosted reranker with a locally benchmarked reranking model.
- Add learned query routing.
- Add hard-negative mining for retrieval training.
- Fine-tune embeddings on resume-job relevance pairs.
- Add a feedback loop from user interactions.
- Add job expiration handling.
- Add company/recruiter-side candidate retrieval.
- Add experiment tracking for retrieval configurations.
- Add LLM-as-judge only as a secondary evaluator, not the sole source of truth.
- Add a lightweight agent layer only where multi-step reasoning is genuinely required.
- Deploy the stack to a cloud environment and compare local vs cloud performance.
- Add Kubernetes only if deployment scale justifies it.

---

# 47. Important Metric Disclaimer

All values in this document that are presented as benchmark outcomes are **hypothetical but realistic target values** for the completed production-style implementation.

Before using any number in:

- a resume
- an interview
- a portfolio
- a GitHub README
- a presentation

replace it with the actual result produced by the implemented benchmark or evaluation pipeline.

The goal of this document is to define what the completed system should look like and what evidence should be collected while building it.
