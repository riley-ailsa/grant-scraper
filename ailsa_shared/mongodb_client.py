"""
MongoDB Client for Ailsa Grant System - Production Ready

Handles all MongoDB operations with the sectioned grant schema.
Includes utility functions for date parsing, HTML cleaning, etc.
"""

import os
import re
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any, Tuple
from dataclasses import asdict

from pymongo import MongoClient, UpdateOne, ASCENDING, DESCENDING, TEXT
from pymongo.errors import BulkWriteError, ConnectionFailure, ServerSelectionTimeoutError
from dotenv import load_dotenv

from .models import Grant, GrantStatus

load_dotenv()
logger = logging.getLogger(__name__)


# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

def clean_html(html: str) -> str:
    """Remove HTML tags and clean up whitespace."""
    if not html:
        return ""
    text = re.sub(r'<[^>]+>', ' ', html)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def parse_date(date_str: str, formats: List[str] = None) -> Optional[datetime]:
    """
    Parse various date formats to datetime.

    Handles formats like:
    - "14 October 2025"
    - "14 October 2025 at 1:00 pm"
    - "Wednesday 4 February 2026 11:00am"
    - "01 April 2026 12:00 (Brussels time)"
    - "2025-12-01"
    - ISO format
    - EU API format: "2023-12-14T00:00:00.000+0000"
    """
    if not date_str:
        return None

    if isinstance(date_str, datetime):
        return date_str

    date_str = date_str.strip()
    date_str = re.sub(r'\s+', ' ', date_str)
    date_str = re.sub(r'\s*\([^)]+\)', '', date_str)
    date_str = re.sub(
        r'^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+',
        '', date_str, flags=re.IGNORECASE
    )

    # Handle EU API timezone format: +0000 -> +00:00 for fromisoformat compatibility
    if re.search(r'[+-]\d{4}$', date_str):
        date_str = date_str[:-2] + ':' + date_str[-2:]

    # Try fromisoformat first (handles most ISO formats including timezone)
    try:
        return datetime.fromisoformat(date_str)
    except (ValueError, TypeError):
        pass

    if formats is None:
        formats = [
            "%d %B %Y at %I:%M %p",
            "%d %B %Y at %I:%M%p",
            "%d %B %Y %H:%M",
            "%d %B %Y %I:%M%p",
            "%d %B %Y",
            "%d %b %Y",
            "%Y-%m-%d",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%dT%H:%M:%S.%fZ",
            "%d/%m/%Y",
            "%m/%d/%Y",
        ]

    for fmt in formats:
        try:
            dt = datetime.strptime(date_str, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue

    logger.debug(f"Could not parse date: {date_str}")
    return None


def parse_money(amount_str: str, currency: str = "GBP") -> Optional[int]:
    """
    Parse money string to integer.
    
    Handles:
    - "£10 million" → 10000000
    - "£500,000" → 500000
    - "4 000 000,00 €" → 4000000
    - "up to £10 million" → 10000000
    """
    if not amount_str:
        return None

    text = amount_str.lower().strip()
    numbers = []

    patterns = [
        (r'([\d,.\s]+)\s*(million|m\b)', 1_000_000),
        (r'([\d,.\s]+)\s*(billion|bn\b)', 1_000_000_000),
        (r'([\d,.\s]+)\s*(thousand|k\b)', 1_000),
        (r'[£€$]([\d,.\s]+)', 1),
        (r'([\d,.\s]+)\s*[£€$]', 1),
    ]

    for pattern, multiplier in patterns:
        matches = re.findall(pattern, text)
        for match in matches:
            try:
                num_str = match[0] if isinstance(match, tuple) else match
                num_str = re.sub(r'[,\s]', '', num_str)
                num = float(num_str)

                mult_text = match[1].lower() if isinstance(match, tuple) and len(match) > 1 else ''
                if mult_text in ['million', 'm']:
                    num *= 1_000_000
                elif mult_text in ['billion', 'bn']:
                    num *= 1_000_000_000
                elif mult_text in ['thousand', 'k']:
                    num *= 1_000
                else:
                    num *= multiplier

                numbers.append(int(num))
            except (ValueError, IndexError):
                continue

    return max(numbers) if numbers else None


def infer_status_from_dates(
    opens_at: Optional[datetime],
    closes_at: Optional[datetime],
    status_text: Optional[str] = None
) -> GrantStatus:
    """Infer grant status from dates and/or status text."""
    now = datetime.now(timezone.utc)

    if status_text:
        text = status_text.lower().strip()
        # "Open now", "Closing soon" are both open competitions
        if 'open' in text or 'closing soon' in text:
            return GrantStatus.OPEN
        elif 'closed' in text:
            return GrantStatus.CLOSED
        elif any(x in text for x in ['forthcoming', 'upcoming', 'opening soon']):
            return GrantStatus.FORTHCOMING

    if closes_at:
        if closes_at.tzinfo is None:
            closes_at = closes_at.replace(tzinfo=timezone.utc)
        if closes_at < now:
            return GrantStatus.CLOSED

    if opens_at:
        if opens_at.tzinfo is None:
            opens_at = opens_at.replace(tzinfo=timezone.utc)
        if opens_at > now:
            return GrantStatus.FORTHCOMING
        elif closes_at is None or closes_at >= now:
            return GrantStatus.OPEN

    # Default to OPEN when no dates are specified (most grants without dates are open)
    return GrantStatus.OPEN


def convert_eur_to_gbp(eur_amount: int, rate: float = None) -> int:
    """Convert EUR to GBP."""
    if rate is None:
        rate = float(os.getenv('EUR_TO_GBP_RATE', '0.85'))
    return int(eur_amount * rate)


# =============================================================================
# MONGODB CLIENT
# =============================================================================

class MongoDBClient:
    """
    MongoDB client for grant operations.
    
    Usage:
        client = MongoDBClient()
        client.upsert_grant(grant)
        grants = client.get_active_grants()
    """

    def __init__(
        self,
        uri: str = None,
        db_name: str = None,
        collection_name: str = None
    ):
        self.uri = uri or os.getenv('MONGO_URI', 'mongodb://localhost:27017')
        self.db_name = db_name or os.getenv('MONGO_DB_NAME', 'ailsa_grants')
        self.collection_name = collection_name or os.getenv('MONGO_COLLECTION', 'grants')

        self._client = None
        self._db = None
        self._collection = None

    @property
    def client(self) -> MongoClient:
        if self._client is None:
            self._client = MongoClient(
                self.uri,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
            )
        return self._client

    @property
    def db(self):
        if self._db is None:
            self._db = self.client[self.db_name]
        return self._db

    @property
    def collection(self):
        if self._collection is None:
            self._collection = self.db[self.collection_name]
        return self._collection

    def close(self):
        """Close the MongoDB connection."""
        if self._client:
            self._client.close()
            self._client = None
            self._db = None
            self._collection = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def ping(self) -> bool:
        """Test database connection."""
        try:
            self.client.admin.command('ping')
            return True
        except (ConnectionFailure, ServerSelectionTimeoutError) as e:
            logger.error(f"MongoDB connection failed: {e}")
            return False

    def ensure_indexes(self):
        """Create necessary indexes for performance."""
        try:
            self.collection.create_index("grant_id", unique=True)
            self.collection.create_index("source")
            self.collection.create_index("status")
            self.collection.create_index("is_active")
            self.collection.create_index("sections.dates.closes_at")
            self.collection.create_index("sections.dates.opens_at")
            self.collection.create_index("tags")
            self.collection.create_index([
                ("title", TEXT),
                ("sections.summary.text", TEXT),
                ("sections.scope.text", TEXT),
            ])
            logger.info("MongoDB indexes created/verified")
        except Exception as e:
            logger.error(f"Error creating indexes: {e}")

    # -------------------------------------------------------------------------
    # WRITE OPERATIONS
    # -------------------------------------------------------------------------

    def upsert_grant(self, grant: Grant) -> bool:
        """Insert or update a single grant."""
        try:
            doc = self._grant_to_doc(grant)

            result = self.collection.update_one(
                {"grant_id": grant.grant_id},
                {
                    "$set": doc,
                    "$setOnInsert": {"created_at": datetime.now(timezone.utc).isoformat()}
                },
                upsert=True
            )

            return result.acknowledged
        except Exception as e:
            logger.error(f"Error upserting grant {grant.grant_id}: {e}")
            return False

    def upsert_grants(self, grants: List[Grant]) -> Tuple[int, int]:
        """Bulk upsert multiple grants."""
        if not grants:
            return 0, 0

        # Check for duplicate grant_ids before upserting
        grant_ids = [g.grant_id for g in grants]
        duplicates = [gid for gid in grant_ids if grant_ids.count(gid) > 1]
        if duplicates:
            unique_dups = list(set(duplicates))
            logger.warning(f"Found {len(unique_dups)} duplicate grant_ids in batch: {unique_dups[:5]}")

        operations = []
        for grant in grants:
            doc = self._grant_to_doc(grant)
            operations.append(
                UpdateOne(
                    {"grant_id": grant.grant_id},
                    {
                        "$set": doc,
                        "$setOnInsert": {"created_at": datetime.now(timezone.utc).isoformat()}
                    },
                    upsert=True
                )
            )

        try:
            result = self.collection.bulk_write(operations, ordered=False)
            upserted = result.upserted_count
            modified = result.modified_count
            matched = result.matched_count
            logger.info(f"Bulk write: {upserted} inserted, {modified} modified, {matched} matched (unchanged: {matched - modified})")
            return upserted + modified, 0
        except BulkWriteError as e:
            upserted = e.details.get('nUpserted', 0)
            modified = e.details.get('nModified', 0)
            matched = e.details.get('nMatched', 0)
            errors = len(e.details.get('writeErrors', []))
            logger.error(f"Bulk write errors: {errors} (upserted: {upserted}, modified: {modified}, matched: {matched})")
            for err in e.details.get('writeErrors', [])[:5]:
                logger.error(f"  - {err.get('errmsg', 'Unknown error')} (op: {err.get('op', {}).get('q', {})})")
            return upserted + modified, errors

    def _grant_to_doc(self, grant: Grant) -> Dict[str, Any]:
        """Convert Grant to MongoDB document."""
        doc = grant.to_dict()
        doc['updated_at'] = datetime.now(timezone.utc).isoformat()
        # Remove created_at from $set - we handle it in $setOnInsert
        doc.pop('created_at', None)
        return doc

    def delete_grant(self, grant_id: str) -> bool:
        """Delete a single grant."""
        try:
            result = self.collection.delete_one({"grant_id": grant_id})
            return result.deleted_count > 0
        except Exception as e:
            logger.error(f"Error deleting grant {grant_id}: {e}")
            return False

    def delete_grants_by_source(self, source: str) -> int:
        """Delete all grants from a specific source."""
        try:
            result = self.collection.delete_many({"source": source})
            return result.deleted_count
        except Exception as e:
            logger.error(f"Error deleting grants for source {source}: {e}")
            return 0

    # -------------------------------------------------------------------------
    # READ OPERATIONS
    # -------------------------------------------------------------------------

    def get_grant(self, grant_id: str) -> Optional[Dict[str, Any]]:
        """Get a single grant by ID."""
        return self.collection.find_one({"grant_id": grant_id})

    def get_grant_by_url(self, url: str) -> Optional[Dict[str, Any]]:
        """Get a single grant by URL."""
        return self.collection.find_one({"url": url})

    def get_active_grants(self, source: str = None) -> List[Dict[str, Any]]:
        """Get all active grants, optionally filtered by source."""
        query = {"is_active": True}
        if source:
            query["source"] = source
        return list(self.collection.find(query))

    def get_grants_by_source(self, source: str, limit: int = None) -> List[Dict[str, Any]]:
        """Get all grants from a specific source."""
        cursor = self.collection.find({"source": source})
        if limit:
            cursor = cursor.limit(limit)
        return list(cursor)

    def get_all_grants(self, limit: int = None) -> List[Dict[str, Any]]:
        """Get all grants."""
        cursor = self.collection.find({})
        if limit:
            cursor = cursor.limit(limit)
        return list(cursor)

    def get_existing_grant_ids(self, source: str = None) -> set:
        """Get set of existing grant IDs."""
        query = {"source": source} if source else {}
        cursor = self.collection.find(query, {"grant_id": 1})
        return {doc["grant_id"] for doc in cursor}

    def get_existing_urls(self, source: str = None) -> set:
        """Get set of existing URLs."""
        query = {"source": source} if source else {}
        cursor = self.collection.find(query, {"url": 1})
        return {doc["url"] for doc in cursor if doc.get("url")}

    def get_grants_closing_soon(self, days: int = 30, source: str = None) -> List[Dict[str, Any]]:
        """Get grants closing within N days."""
        now = datetime.now(timezone.utc)
        future = now + timedelta(days=days)

        query = {
            "is_active": True,
            "sections.dates.closes_at": {
                "$gte": now.isoformat(),
                "$lte": future.isoformat()
            }
        }
        if source:
            query["source"] = source

        return list(self.collection.find(query).sort("sections.dates.closes_at", ASCENDING))

    def search_grants(
        self,
        query_text: str = None,
        source: str = None,
        status: str = None,
        min_funding: int = None,
        max_funding: int = None,
        sectors: List[str] = None,
        themes: List[str] = None,
        tags: List[str] = None,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Search grants with various filters."""
        query = {}

        if query_text:
            query["$text"] = {"$search": query_text}

        if source:
            query["source"] = source

        if status:
            query["status"] = status

        if min_funding:
            query["sections.funding.total_pot_gbp"] = {"$gte": min_funding}

        if max_funding:
            if "sections.funding.total_pot_gbp" in query:
                query["sections.funding.total_pot_gbp"]["$lte"] = max_funding
            else:
                query["sections.funding.total_pot_gbp"] = {"$lte": max_funding}

        if sectors:
            query["sections.scope.sectors"] = {"$in": sectors}

        if themes:
            query["sections.scope.themes"] = {"$in": themes}

        if tags:
            query["tags"] = {"$in": tags}

        cursor = self.collection.find(query)

        if query_text:
            cursor = cursor.sort([("score", {"$meta": "textScore"})])
        else:
            cursor = cursor.sort("sections.dates.closes_at", ASCENDING)

        return list(cursor.limit(limit))

    # -------------------------------------------------------------------------
    # STATS & MAINTENANCE
    # -------------------------------------------------------------------------

    def get_stats(self) -> Dict[str, Any]:
        """Get collection statistics."""
        pipeline = [
            {
                "$group": {
                    "_id": "$source",
                    "total": {"$sum": 1},
                    "active": {"$sum": {"$cond": ["$is_active", 1, 0]}},
                }
            }
        ]

        by_source = {doc["_id"]: doc for doc in self.collection.aggregate(pipeline)}

        return {
            "total_grants": self.collection.count_documents({}),
            "active_grants": self.collection.count_documents({"is_active": True}),
            "by_source": by_source,
        }

    def update_stale_status(self) -> int:
        """Update status of grants where deadline has passed."""
        now = datetime.now(timezone.utc).isoformat()

        result = self.collection.update_many(
            {
                "is_active": True,
                "sections.dates.closes_at": {"$lt": now}
            },
            {
                "$set": {
                    "status": "closed",
                    "is_active": False,
                    "updated_at": now
                }
            }
        )

        return result.modified_count

    def get_grants_needing_recheck(self, hours: int = 24) -> List[Dict[str, Any]]:
        """Get grants that haven't been checked recently."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()

        return list(self.collection.find({
            "is_active": True,
            "$or": [
                {"processing.last_checked_at": {"$lt": cutoff}},
                {"processing.last_checked_at": None}
            ]
        }))


# =============================================================================
# CONVENIENCE FUNCTIONS
# =============================================================================

_default_client = None


def get_mongodb_client() -> MongoDBClient:
    """Get the default MongoDB client (singleton)."""
    global _default_client
    if _default_client is None:
        _default_client = MongoDBClient()
    return _default_client
