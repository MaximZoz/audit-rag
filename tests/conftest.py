from pathlib import Path

import pytest

from audit_rag.embeddings import HashEmbedder
from audit_rag.ingest import ingest_directory
from audit_rag.store import MemoryStore

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def embedder() -> HashEmbedder:
    return HashEmbedder()


@pytest.fixture
def store(embedder: HashEmbedder) -> MemoryStore:
    memory = MemoryStore()
    ingest_directory(memory, FIXTURES, subject="irina")
    memory.index_vectors(embedder)
    return memory
