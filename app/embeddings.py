import hashlib
import math
import re
from functools import lru_cache

from app.settings import get_settings

DIMENSIONS = 384
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"


@lru_cache
def fastembed_model():
    """Load the small local embedding model once (about 70 MB, runs on CPU)."""
    from fastembed import TextEmbedding

    return TextEmbedding(EMBED_MODEL, threads=1)


@lru_cache
def rerank_model():
    """Load the small local cross-encoder used for re-ranking."""
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    return TextCrossEncoder(RERANK_MODEL, threads=1)


def hash_embedding(text: str) -> list[float]:
    """Offline fallback: hash each word into a fixed-size vector (feature hashing)."""
    vector = [0.0] * DIMENSIONS
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        bucket = int(hashlib.md5(word.encode()).hexdigest(), 16) % DIMENSIONS
        vector[bucket] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def embed(texts: list[str]) -> list[list[float]]:
    """Turn texts into vectors with the configured provider."""
    if get_settings().embedding_provider == "hash":
        return [hash_embedding(text) for text in texts]
    return [vector.tolist() for vector in fastembed_model().embed(texts, batch_size=8)]


def rerank(query: str, documents: list[str]) -> list[float]:
    """Score how well each document answers the query (higher is better)."""
    return [float(score) for score in rerank_model().rerank(query, documents)]
