"""
Pinecone Vector Client for Ailsa Grant System - Production Ready

Handles embedding and vector search operations.
Uses OpenAI embeddings and Pinecone vector database.
"""

import os
import logging
import hashlib
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

# Optional imports - gracefully handle if not installed
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    logger.warning("OpenAI not installed. Run: pip install openai")

try:
    from pinecone import Pinecone, ServerlessSpec
    PINECONE_AVAILABLE = True
except ImportError:
    PINECONE_AVAILABLE = False
    logger.warning("Pinecone not installed. Run: pip install pinecone-client")


# =============================================================================
# CONFIGURATION
# =============================================================================

DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_EMBEDDING_DIMENSIONS = 1536
DEFAULT_INDEX_NAME = "ailsa-grants"
DEFAULT_NAMESPACE = "grants"

SECTION_WEIGHTS = {
    'summary': 1.0,
    'eligibility': 0.9,
    'scope': 0.9,
    'funding': 0.8,
    'dates': 0.6,
    'how_to_apply': 0.5,
    'assessment': 0.5,
    'supporting_info': 0.3,
    'contacts': 0.2,
}


@dataclass
class SearchResult:
    """A single search result."""
    grant_id: str
    score: float
    section: str
    title: str
    url: str
    source: str
    metadata: Dict[str, Any]


# =============================================================================
# PINECONE CLIENT
# =============================================================================

class PineconeClient:
    """
    Pinecone vector database client for grant embeddings.
    
    Usage:
        client = PineconeClient()
        client.upsert_grant(grant)
        results = client.search("AI health research grants", top_k=10)
    """

    def __init__(
        self,
        api_key: str = None,
        openai_api_key: str = None,
        index_name: str = None,
        namespace: str = None,
        embedding_model: str = None,
    ):
        self.api_key = api_key or os.getenv('PINECONE_API_KEY')
        self.openai_api_key = openai_api_key or os.getenv('OPENAI_API_KEY')
        self.index_name = index_name or os.getenv('PINECONE_INDEX') or os.getenv('PINECONE_INDEX_NAME', DEFAULT_INDEX_NAME)
        self.namespace = namespace or os.getenv('PINECONE_NAMESPACE', DEFAULT_NAMESPACE)
        self.embedding_model = embedding_model or DEFAULT_EMBEDDING_MODEL
        
        self._pc = None
        self._index = None
        self._openai = None

    @property
    def pc(self):
        """Lazy-load Pinecone client."""
        if self._pc is None:
            if not PINECONE_AVAILABLE:
                raise ImportError("Pinecone not installed. Run: pip install pinecone-client")
            if not self.api_key:
                raise ValueError("PINECONE_API_KEY not set")
            self._pc = Pinecone(api_key=self.api_key)
        return self._pc

    @property
    def index(self):
        """Lazy-load Pinecone index."""
        if self._index is None:
            self._index = self.pc.Index(self.index_name)
        return self._index

    @property
    def openai(self):
        """Lazy-load OpenAI client."""
        if self._openai is None:
            if not OPENAI_AVAILABLE:
                raise ImportError("OpenAI not installed. Run: pip install openai")
            if not self.openai_api_key:
                raise ValueError("OPENAI_API_KEY not set")
            self._openai = OpenAI(api_key=self.openai_api_key)
        return self._openai

    def ensure_index(self, dimension: int = DEFAULT_EMBEDDING_DIMENSIONS):
        """Create index if it doesn't exist."""
        try:
            existing_indexes = [idx.name for idx in self.pc.list_indexes()]
            
            if self.index_name not in existing_indexes:
                logger.info(f"Creating Pinecone index: {self.index_name}")
                self.pc.create_index(
                    name=self.index_name,
                    dimension=dimension,
                    metric="cosine",
                    spec=ServerlessSpec(
                        cloud="aws",
                        region=os.getenv('PINECONE_REGION', 'us-east-1')
                    )
                )
                logger.info(f"Index {self.index_name} created")
            else:
                logger.info(f"Index {self.index_name} already exists")
                
        except Exception as e:
            logger.error(f"Error ensuring index: {e}")
            raise

    # -------------------------------------------------------------------------
    # EMBEDDING
    # -------------------------------------------------------------------------

    def embed_text(self, text: str) -> List[float]:
        """Generate embedding for text using OpenAI."""
        if not text or not text.strip():
            return [0.0] * DEFAULT_EMBEDDING_DIMENSIONS
            
        try:
            response = self.openai.embeddings.create(
                model=self.embedding_model,
                input=text[:8000],  # Truncate to model limit
            )
            return response.data[0].embedding
        except Exception as e:
            logger.error(f"Error generating embedding: {e}")
            return [0.0] * DEFAULT_EMBEDDING_DIMENSIONS

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        """Batch embed multiple texts."""
        if not texts:
            return []
            
        # Filter empty texts
        valid_texts = [t[:8000] if t and t.strip() else " " for t in texts]
        
        try:
            response = self.openai.embeddings.create(
                model=self.embedding_model,
                input=valid_texts,
            )
            return [r.embedding for r in response.data]
        except Exception as e:
            logger.error(f"Error batch embedding: {e}")
            return [[0.0] * DEFAULT_EMBEDDING_DIMENSIONS] * len(texts)

    # -------------------------------------------------------------------------
    # UPSERT OPERATIONS
    # -------------------------------------------------------------------------

    def upsert_grant(self, grant, sections_to_embed: List[str] = None) -> int:
        """
        Embed and upsert a single grant's sections.
        
        Args:
            grant: Grant object
            sections_to_embed: List of section names to embed, or None for all
            
        Returns:
            Number of vectors upserted
        """
        from .models import get_section_embedding_text
        
        if sections_to_embed is None:
            sections_to_embed = list(SECTION_WEIGHTS.keys())
        
        vectors = []
        
        for section_name in sections_to_embed:
            text = get_section_embedding_text(grant, section_name)
            if not text or len(text.strip()) < 20:
                continue
                
            vector_id = f"{grant.grant_id}_{section_name}"
            embedding = self.embed_text(text)
            
            metadata = {
                'grant_id': grant.grant_id,
                'section': section_name,
                'title': grant.title,
                'url': grant.url,
                'source': grant.source.value if hasattr(grant.source, 'value') else str(grant.source),
                'status': grant.status.value if hasattr(grant.status, 'value') else str(grant.status),
                'is_active': grant.is_active,
                'text': text[:1000],  # Store truncated text for retrieval
                'embedded_at': datetime.now(timezone.utc).isoformat(),
            }
            
            # Add dates if available
            if grant.sections.dates.closes_at:
                metadata['closes_at'] = grant.sections.dates.closes_at.isoformat() if hasattr(grant.sections.dates.closes_at, 'isoformat') else str(grant.sections.dates.closes_at)
            
            # Add funding if available
            if grant.sections.funding.total_pot_gbp:
                metadata['funding_gbp'] = grant.sections.funding.total_pot_gbp
                
            vectors.append({
                'id': vector_id,
                'values': embedding,
                'metadata': metadata,
            })
        
        if vectors:
            try:
                self.index.upsert(vectors=vectors, namespace=self.namespace)
                logger.debug(f"Upserted {len(vectors)} vectors for {grant.grant_id}")
            except Exception as e:
                logger.error(f"Error upserting vectors for {grant.grant_id}: {e}")
                return 0
                
        return len(vectors)

    def upsert_grants(self, grants: List, batch_size: int = 50) -> Tuple[int, int]:
        """
        Batch upsert multiple grants.
        
        Returns:
            (success_count, error_count)
        """
        total_vectors = 0
        errors = 0
        
        for i, grant in enumerate(grants):
            try:
                count = self.upsert_grant(grant)
                total_vectors += count
            except Exception as e:
                logger.error(f"Error upserting grant {grant.grant_id}: {e}")
                errors += 1
                
            if (i + 1) % 10 == 0:
                logger.info(f"Processed {i + 1}/{len(grants)} grants ({total_vectors} vectors)")
        
        return total_vectors, errors

    def delete_grant(self, grant_id: str) -> bool:
        """Delete all vectors for a grant."""
        try:
            # Delete all section vectors for this grant
            vector_ids = [f"{grant_id}_{section}" for section in SECTION_WEIGHTS.keys()]
            self.index.delete(ids=vector_ids, namespace=self.namespace)
            logger.debug(f"Deleted vectors for {grant_id}")
            return True
        except Exception as e:
            logger.error(f"Error deleting vectors for {grant_id}: {e}")
            return False

    def delete_grants_by_source(self, source: str) -> int:
        """Delete all vectors for a source using metadata filter."""
        try:
            # Pinecone doesn't support bulk delete by metadata in all tiers
            # This is a workaround using query + delete
            results = self.index.query(
                vector=[0.0] * DEFAULT_EMBEDDING_DIMENSIONS,
                top_k=10000,
                filter={"source": source},
                namespace=self.namespace,
                include_metadata=False,
            )
            
            if results.matches:
                ids_to_delete = [m.id for m in results.matches]
                self.index.delete(ids=ids_to_delete, namespace=self.namespace)
                return len(ids_to_delete)
            return 0
        except Exception as e:
            logger.error(f"Error deleting vectors for source {source}: {e}")
            return 0

    # -------------------------------------------------------------------------
    # SEARCH OPERATIONS
    # -------------------------------------------------------------------------

    def search(
        self,
        query: str,
        top_k: int = 10,
        filter_source: str = None,
        filter_active_only: bool = True,
        filter_sections: List[str] = None,
        min_score: float = 0.5,
    ) -> List[SearchResult]:
        """
        Search for grants matching a query.
        
        Args:
            query: Search query text
            top_k: Number of results to return
            filter_source: Filter to specific source (e.g., 'innovate_uk')
            filter_active_only: Only return active grants
            filter_sections: Only search specific sections
            min_score: Minimum similarity score
            
        Returns:
            List of SearchResult objects
        """
        query_embedding = self.embed_text(query)
        
        # Build filter
        filter_dict = {}
        if filter_source:
            filter_dict['source'] = filter_source
        if filter_active_only:
            filter_dict['is_active'] = True
        if filter_sections:
            filter_dict['section'] = {'$in': filter_sections}
            
        try:
            results = self.index.query(
                vector=query_embedding,
                top_k=top_k * 2,  # Get extra to filter by score
                filter=filter_dict if filter_dict else None,
                namespace=self.namespace,
                include_metadata=True,
            )
            
            search_results = []
            seen_grants = set()
            
            for match in results.matches:
                if match.score < min_score:
                    continue
                    
                grant_id = match.metadata.get('grant_id', '')
                
                # Deduplicate by grant (keep highest scoring section)
                if grant_id in seen_grants:
                    continue
                seen_grants.add(grant_id)
                
                search_results.append(SearchResult(
                    grant_id=grant_id,
                    score=match.score,
                    section=match.metadata.get('section', ''),
                    title=match.metadata.get('title', ''),
                    url=match.metadata.get('url', ''),
                    source=match.metadata.get('source', ''),
                    metadata=match.metadata,
                ))
                
                if len(search_results) >= top_k:
                    break
                    
            return search_results
            
        except Exception as e:
            logger.error(f"Error searching: {e}")
            return []

    def search_similar_grants(self, grant_id: str, top_k: int = 5) -> List[SearchResult]:
        """Find grants similar to a given grant."""
        try:
            # Get the summary vector for this grant
            vector_id = f"{grant_id}_summary"
            fetch_result = self.index.fetch(ids=[vector_id], namespace=self.namespace)
            
            if vector_id not in fetch_result.vectors:
                logger.warning(f"No vector found for {grant_id}")
                return []
                
            query_vector = fetch_result.vectors[vector_id].values
            
            results = self.index.query(
                vector=query_vector,
                top_k=top_k + 1,  # +1 to exclude self
                filter={'grant_id': {'$ne': grant_id}},
                namespace=self.namespace,
                include_metadata=True,
            )
            
            return [
                SearchResult(
                    grant_id=m.metadata.get('grant_id', ''),
                    score=m.score,
                    section=m.metadata.get('section', ''),
                    title=m.metadata.get('title', ''),
                    url=m.metadata.get('url', ''),
                    source=m.metadata.get('source', ''),
                    metadata=m.metadata,
                )
                for m in results.matches[:top_k]
            ]
            
        except Exception as e:
            logger.error(f"Error finding similar grants: {e}")
            return []

    # -------------------------------------------------------------------------
    # STATS
    # -------------------------------------------------------------------------

    def get_stats(self) -> Dict[str, Any]:
        """Get index statistics."""
        try:
            stats = self.index.describe_index_stats()
            return {
                'total_vectors': stats.total_vector_count,
                'namespaces': stats.namespaces,
                'dimension': stats.dimension,
            }
        except Exception as e:
            logger.error(f"Error getting stats: {e}")
            return {}


# =============================================================================
# CONVENIENCE FUNCTIONS
# =============================================================================

_default_client = None


def get_pinecone_client() -> PineconeClient:
    """Get the default Pinecone client (singleton)."""
    global _default_client
    if _default_client is None:
        _default_client = PineconeClient()
    return _default_client
