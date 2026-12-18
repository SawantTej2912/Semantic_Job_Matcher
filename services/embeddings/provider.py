"""
Embedding provider. One model embeds both the corpus and the queries; its model_id is
stored with every vector and joined on at search time, so vectors from different models
(or different document-text recipes) can never be compared.

Configuration:
  EMBEDDING_MODEL   Hugging Face model name (default BAAI/bge-base-en-v1.5, 768d)
  EMBEDDING_DEVICE  cpu | mps | cuda (default: mps when available, else cpu)
"""
import hashlib
import os
import threading
from functools import lru_cache
from typing import List, Optional, Sequence

import numpy as np

DEFAULT_MODEL = 'BAAI/bge-base-en-v1.5'
# Bump when job_document_text changes: it becomes part of model_id, so old vectors are not reused.
JOB_TEXT_VERSION = 'jobtext-v1'
MAX_DOCUMENT_CHARS = 4000  # bge truncates at 512 tokens anyway; avoid tokenizing huge postings

# Instruction prefixes recommended by each model family for asymmetric retrieval.
QUERY_INSTRUCTIONS = {
    'BAAI/bge-small-en-v1.5': 'Represent this sentence for searching relevant passages: ',
    'BAAI/bge-base-en-v1.5': 'Represent this sentence for searching relevant passages: ',
    'BAAI/bge-large-en-v1.5': 'Represent this sentence for searching relevant passages: ',
}


def job_document_text(title: str, company: str, description_text: str, department: Optional[str] = None) -> str:
    header = f"{title}\n{company}" + (f" — {department}" if department else '')
    return f"{header}\n\n{description_text or ''}"[:MAX_DOCUMENT_CHARS]


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class EmbeddingProvider:
    def __init__(self, model_name: Optional[str] = None, device: Optional[str] = None):
        from sentence_transformers import SentenceTransformer
        import torch

        self.model_name = model_name or os.getenv('EMBEDDING_MODEL', DEFAULT_MODEL)
        if device is None:
            device = os.getenv('EMBEDDING_DEVICE') or ('mps' if torch.backends.mps.is_available() else 'cpu')
        self.device = device
        self._model = SentenceTransformer(self.model_name, device=device)
        self.dim = self._model.get_sentence_embedding_dimension()
        self.query_instruction = QUERY_INSTRUCTIONS.get(self.model_name, '')
        self._lock = threading.Lock()  # the model is shared by concurrent API requests

    @property
    def model_id(self) -> str:
        return f"{self.model_name}:{JOB_TEXT_VERSION}"

    @property
    def max_tokens(self) -> int:
        return int(self._model.max_seq_length)

    def count_tokens(self, text: str, as_query: bool = False) -> int:
        """Token count the model would see before truncation (as_query adds the instruction prefix)."""
        text = (self.query_instruction + text) if as_query else text
        return len(self._model.tokenizer(text, add_special_tokens=True, truncation=False)['input_ids'])

    def embed_documents(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray:
        with self._lock:
            vectors = self._model.encode(list(texts), batch_size=batch_size, normalize_embeddings=True,
                                         convert_to_numpy=True, show_progress_bar=False)
        self._check(vectors)
        return vectors

    def embed_query(self, text: str) -> List[float]:
        with self._lock:
            vector = self._model.encode([self.query_instruction + text], normalize_embeddings=True,
                                        convert_to_numpy=True, show_progress_bar=False)
        self._check(vector)
        return vector[0].tolist()

    def _check(self, vectors: np.ndarray) -> None:
        # Fail loudly instead of storing or searching with a broken vector.
        if vectors.ndim != 2 or vectors.shape[1] != self.dim or not np.isfinite(vectors).all():
            raise ValueError(f"{self.model_name} produced invalid embeddings with shape {vectors.shape}")


@lru_cache(maxsize=1)
def get_provider() -> EmbeddingProvider:
    return EmbeddingProvider()


def to_pgvector(vector: Sequence[float]) -> str:
    return '[' + ','.join(f"{float(x):.7g}" for x in vector) + ']'
