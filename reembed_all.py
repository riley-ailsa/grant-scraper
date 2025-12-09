#!/usr/bin/env python3
"""
Re-embed All Grants in Pinecone

Fetches grants from MongoDB and embeds/re-embeds them in Pinecone.
Useful for:
- Initial embedding after schema changes
- Re-embedding after model updates
- Fixing embedding issues

Usage:
    python reembed_all.py                    # Re-embed all grants
    python reembed_all.py --source iuk       # Re-embed specific source
    python reembed_all.py --active-only      # Only active grants
    python reembed_all.py --delete-first     # Clear vectors before embedding
    python reembed_all.py --dry-run          # Show what would be embedded
"""

import os
import sys
import argparse
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from tqdm import tqdm

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from ailsa_shared import MongoDBClient, PineconeClient, Grant, GrantSource
from ailsa_shared.models import get_all_section_embeddings

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
)
logger = logging.getLogger(__name__)

# Source key to GrantSource mapping
SOURCE_MAP = {
    'iuk': 'innovate_uk',
    'innovate_uk': 'innovate_uk',
    'nihr': 'nihr',
    'horizon': 'horizon_europe',
    'horizon_europe': 'horizon_europe',
    'digital': 'digital_europe',
    'digital_europe': 'digital_europe',
    'eureka': 'eureka',
}


def reembed_grants(
    source: str = None,
    active_only: bool = False,
    delete_first: bool = False,
    batch_size: int = 50,
    dry_run: bool = False,
) -> dict:
    """
    Re-embed grants from MongoDB into Pinecone.
    
    Args:
        source: Source key to filter by (e.g., 'iuk', 'nihr')
        active_only: Only embed active grants
        delete_first: Delete existing vectors before embedding
        batch_size: Number of grants to process at once
        dry_run: Don't actually embed, just show what would be done
        
    Returns:
        Dict with embedding statistics
    """
    logger.info("=" * 60)
    logger.info("Re-embedding Pipeline")
    logger.info("=" * 60)
    
    # Initialize clients
    mongo = MongoDBClient()
    
    if not dry_run:
        pinecone = PineconeClient()
        pinecone.ensure_index()
    
    # Build query
    query_source = None
    if source:
        query_source = SOURCE_MAP.get(source, source)
        logger.info(f"Filtering by source: {query_source}")
    
    # Fetch grants from MongoDB
    if active_only:
        logger.info("Fetching active grants only...")
        grants_docs = mongo.get_active_grants(source=query_source)
    elif query_source:
        logger.info(f"Fetching all grants for {query_source}...")
        grants_docs = mongo.get_grants_by_source(query_source)
    else:
        logger.info("Fetching all grants...")
        grants_docs = mongo.get_all_grants()
    
    logger.info(f"Found {len(grants_docs)} grants to embed")
    
    if not grants_docs:
        logger.warning("No grants found")
        return {'total': 0, 'embedded': 0, 'errors': 0}
    
    if dry_run:
        logger.info("DRY RUN - showing first 5 grants:")
        for doc in grants_docs[:5]:
            logger.info(f"  - {doc.get('grant_id')}: {doc.get('title', '')[:50]}...")
        return {'total': len(grants_docs), 'embedded': 0, 'errors': 0, 'dry_run': True}
    
    # Delete existing vectors if requested
    if delete_first:
        if query_source:
            logger.info(f"Deleting existing vectors for {query_source}...")
            deleted = pinecone.delete_grants_by_source(query_source)
            logger.info(f"Deleted {deleted} vectors")
        else:
            logger.warning("delete_first without source filter would delete ALL vectors. Skipping.")
    
    # Embed grants
    logger.info("Embedding grants...")
    total_vectors = 0
    errors = 0
    
    for i, doc in enumerate(tqdm(grants_docs, desc="Embedding")):
        try:
            # Convert to Grant object if needed
            if isinstance(doc, dict):
                # Handle source enum conversion
                if isinstance(doc.get('source'), str):
                    doc['source'] = GrantSource(doc['source'])
                grant = doc  # Use dict directly for embedding
            else:
                grant = doc
            
            # Create Grant-like object for embedding
            count = pinecone.upsert_grant(create_grant_from_doc(doc))
            total_vectors += count
            
        except Exception as e:
            logger.error(f"Error embedding {doc.get('grant_id', 'unknown')}: {e}")
            errors += 1
        
        # Log progress
        if (i + 1) % batch_size == 0:
            logger.info(f"Progress: {i + 1}/{len(grants_docs)} ({total_vectors} vectors, {errors} errors)")
    
    # Final stats
    stats = {
        'total': len(grants_docs),
        'embedded': total_vectors,
        'errors': errors,
    }
    
    logger.info("=" * 60)
    logger.info(f"Embedding complete:")
    logger.info(f"  Total grants: {stats['total']}")
    logger.info(f"  Vectors created: {stats['embedded']}")
    logger.info(f"  Errors: {stats['errors']}")
    logger.info("=" * 60)
    
    # Get Pinecone stats
    try:
        pc_stats = pinecone.get_stats()
        logger.info(f"Pinecone index stats:")
        logger.info(f"  Total vectors: {pc_stats.get('total_vectors', 'unknown')}")
    except Exception as e:
        logger.warning(f"Could not get Pinecone stats: {e}")
    
    return stats


def create_grant_from_doc(doc: dict) -> Grant:
    """Create a Grant object from a MongoDB document for embedding."""
    from ailsa_shared.models import (
        Grant, GrantSource, GrantStatus, GrantSections,
        SummarySection, EligibilitySection, ScopeSection,
        DatesSection, FundingSection, HowToApplySection,
        AssessmentSection, SupportingInfoSection, ContactsSection,
        ProgrammeInfo, ProcessingInfo,
    )
    
    # Parse source
    source = doc.get('source', 'innovate_uk')
    if isinstance(source, str):
        source = GrantSource(source)
    
    # Parse status
    status = doc.get('status', 'unknown')
    if isinstance(status, str):
        status = GrantStatus(status)
    
    # Build sections from doc
    sections_doc = doc.get('sections', {})
    
    sections = GrantSections(
        summary=SummarySection(
            text=sections_doc.get('summary', {}).get('text', ''),
        ),
        eligibility=EligibilitySection(
            text=sections_doc.get('eligibility', {}).get('text', ''),
            who_can_apply=sections_doc.get('eligibility', {}).get('who_can_apply', []),
        ),
        scope=ScopeSection(
            text=sections_doc.get('scope', {}).get('text', ''),
            themes=sections_doc.get('scope', {}).get('themes', []),
            sectors=sections_doc.get('scope', {}).get('sectors', []),
        ),
        dates=DatesSection(
            closes_at=sections_doc.get('dates', {}).get('closes_at'),
            opens_at=sections_doc.get('dates', {}).get('opens_at'),
        ),
        funding=FundingSection(
            text=sections_doc.get('funding', {}).get('text', ''),
            total_pot_gbp=sections_doc.get('funding', {}).get('total_pot_gbp'),
        ),
        how_to_apply=HowToApplySection(
            text=sections_doc.get('how_to_apply', {}).get('text', ''),
        ),
        assessment=AssessmentSection(
            text=sections_doc.get('assessment', {}).get('text', ''),
        ),
        supporting_info=SupportingInfoSection(
            text=sections_doc.get('supporting_info', {}).get('text', ''),
        ),
        contacts=ContactsSection(
            text=sections_doc.get('contacts', {}).get('text', ''),
        ),
    )
    
    # Build programme info
    programme_doc = doc.get('programme', {})
    programme = ProgrammeInfo(
        funder=programme_doc.get('funder'),
        name=programme_doc.get('name'),
    )
    
    return Grant(
        grant_id=doc.get('grant_id', ''),
        source=source,
        external_id=doc.get('external_id'),
        title=doc.get('title', ''),
        url=doc.get('url', ''),
        status=status,
        is_active=doc.get('is_active', False),
        sections=sections,
        programme=programme,
        tags=doc.get('tags', []),
    )


def main():
    parser = argparse.ArgumentParser(description='Re-embed Grants in Pinecone')
    parser.add_argument(
        '--source',
        choices=['iuk', 'nihr', 'horizon', 'digital', 'eureka'],
        help='Filter by source'
    )
    parser.add_argument(
        '--active-only',
        action='store_true',
        help='Only embed active grants'
    )
    parser.add_argument(
        '--delete-first',
        action='store_true',
        help='Delete existing vectors before embedding'
    )
    parser.add_argument(
        '--batch-size',
        type=int,
        default=50,
        help='Batch size for progress logging'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Show what would be embedded without actually embedding'
    )
    
    args = parser.parse_args()
    
    reembed_grants(
        source=args.source,
        active_only=args.active_only,
        delete_first=args.delete_first,
        batch_size=args.batch_size,
        dry_run=args.dry_run,
    )


if __name__ == '__main__':
    main()
