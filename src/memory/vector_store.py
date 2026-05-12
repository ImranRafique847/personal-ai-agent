"""
Long-term vector memory using FAISS + Bedrock embeddings.

Stores and retrieves:
- Past email interactions
- Contact profiles
- Conversation summaries
- Decision history

Uses Amazon Bedrock Titan Embeddings (free, no extra dependencies).
"""

import json
import logging
import pickle
import hashlib
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional, Any

import numpy as np

logger = logging.getLogger(__name__)

MEMORY_DIR  = Path("memory_store")
INDEX_FILE  = MEMORY_DIR / "faiss.index"
META_FILE   = MEMORY_DIR / "metadata.pkl"
EMBED_DIM   = 1536  # Titan Embeddings v2 dimension


def _get_bedrock_client():
    """Get Bedrock client for embeddings."""
    import boto3
    from src.config import BEDROCK_REGION
    return boto3.client("bedrock-runtime", region_name=BEDROCK_REGION)


def _embed(text: str) -> np.ndarray:
    """Generate embedding for text using Amazon Titan Embeddings."""
    try:
        import json
        client = _get_bedrock_client()
        response = client.invoke_model(
            modelId="amazon.titan-embed-text-v2:0",
            body=json.dumps({"inputText": text[:8000]}),  # Titan limit
            contentType="application/json",
            accept="application/json"
        )
        result = json.loads(response["body"].read())
        return np.array(result["embedding"], dtype=np.float32)
    except Exception as e:
        logger.error(f"Embedding error: {e}")
        # Return zero vector as fallback
        return np.zeros(EMBED_DIM, dtype=np.float32)


class VectorStore:
    """FAISS-based long-term memory store."""

    def __init__(self):
        import faiss
        MEMORY_DIR.mkdir(exist_ok=True)
        self.faiss = faiss

        if INDEX_FILE.exists() and META_FILE.exists():
            self.index    = faiss.read_index(str(INDEX_FILE))
            with open(META_FILE, "rb") as f:
                self.metadata = pickle.load(f)
            logger.info(f"Loaded vector store: {self.index.ntotal} entries")
        else:
            self.index    = faiss.IndexFlatL2(EMBED_DIM)
            self.metadata = []  # list of dicts parallel to index
            logger.info("Created new vector store")

    def add(self, text: str, meta: Dict[str, Any]) -> bool:
        """Add a text entry with metadata to the store."""
        try:
            # Deduplicate by content hash
            content_hash = hashlib.md5(text.encode()).hexdigest()
            if any(m.get("hash") == content_hash for m in self.metadata):
                return False  # already exists

            vec = _embed(text)
            self.index.add(vec.reshape(1, -1))
            self.metadata.append({
                **meta,
                "text": text,
                "hash": content_hash,
                "stored_at": datetime.now().isoformat(),
            })
            self._save()
            return True
        except Exception as e:
            logger.error(f"VectorStore.add error: {e}")
            return False

    def search(self, query: str, top_k: int = 5, filter_type: str = "") -> List[Dict]:
        """Search for similar entries."""
        try:
            if self.index.ntotal == 0:
                return []

            vec = _embed(query)
            k   = min(top_k * 3, self.index.ntotal)  # fetch more, then filter
            distances, indices = self.index.search(vec.reshape(1, -1), k)

            results = []
            for dist, idx in zip(distances[0], indices[0]):
                if idx < 0 or idx >= len(self.metadata):
                    continue
                meta = self.metadata[idx]
                if filter_type and meta.get("type") != filter_type:
                    continue
                results.append({**meta, "score": float(dist)})
                if len(results) >= top_k:
                    break

            return results
        except Exception as e:
            logger.error(f"VectorStore.search error: {e}")
            return []

    def _save(self):
        """Persist index and metadata to disk."""
        try:
            self.faiss.write_index(self.index, str(INDEX_FILE))
            with open(META_FILE, "wb") as f:
                pickle.dump(self.metadata, f)
        except Exception as e:
            logger.error(f"VectorStore._save error: {e}")

    def count(self) -> int:
        return self.index.ntotal

    def get_by_type(self, entry_type: str, limit: int = 20) -> List[Dict]:
        """Get recent entries of a specific type."""
        results = [m for m in self.metadata if m.get("type") == entry_type]
        return sorted(results, key=lambda x: x.get("stored_at",""), reverse=True)[:limit]


# Singleton instance
_store: Optional[VectorStore] = None


def get_store() -> VectorStore:
    global _store
    if _store is None:
        _store = VectorStore()
    return _store
