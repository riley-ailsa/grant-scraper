#!/usr/bin/env python3
"""
Ailsa Grant Pipeline - Master Orchestrator

Runs all scrapers and re-embeds grants in Pinecone.

Usage:
    python run_all.py                    # Full pipeline (all sources)
    python run_all.py --sources iuk nihr # Specific sources only
    python run_all.py --skip-embed       # Skip embedding step
    python run_all.py --dry-run          # Don't save anything
    python run_all.py --limit 5          # Limit per source (for testing)
"""

import os
import sys
import argparse
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from ailsa_shared import MongoDBClient, PineconeClient, Grant
from scrapers.innovate_uk import run_pipeline as run_innovate_uk
from scrapers.nihr import run_pipeline as run_nihr
from scrapers.eu_funding import run_pipeline as run_eu_funding
from scrapers.eureka import run_pipeline as run_eureka

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(name)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(f'logs/pipeline_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log'),
    ]
)
logger = logging.getLogger(__name__)

# Source configuration
SOURCES = {
    'iuk': {
        'name': 'Innovate UK',
        'runner': run_innovate_uk,
        'enabled': True,
    },
    'nihr': {
        'name': 'NIHR',
        'runner': run_nihr,
        'enabled': True,
    },
    'horizon': {
        'name': 'Horizon Europe',
        'runner': lambda **kwargs: run_eu_funding(source='horizon', **kwargs),
        'enabled': True,
    },
    'digital': {
        'name': 'Digital Europe',
        'runner': lambda **kwargs: run_eu_funding(source='digital', **kwargs),
        'enabled': True,
    },
    'eureka': {
        'name': 'Eureka Network',
        'runner': run_eureka,
        'enabled': True,
    },
}


def run_scrapers(
    sources: List[str] = None,
    limit: int = None,
    dry_run: bool = False,
) -> dict:
    """
    Run scrapers for specified sources.
    
    Args:
        sources: List of source keys to run, or None for all
        limit: Limit grants per source (for testing)
        dry_run: Don't save to database
        
    Returns:
        Dict with results per source
    """
    if sources is None:
        sources = [k for k, v in SOURCES.items() if v['enabled']]
    
    results = {}
    total_grants = 0
    
    for source_key in sources:
        if source_key not in SOURCES:
            logger.warning(f"Unknown source: {source_key}")
            continue
        
        source_config = SOURCES[source_key]
        logger.info("=" * 60)
        logger.info(f"Running {source_config['name']} scraper")
        logger.info("=" * 60)
        
        try:
            grants = source_config['runner'](
                limit=limit,
                dry_run=dry_run,
            )
            
            count = len(grants) if grants else 0
            results[source_key] = {
                'success': True,
                'count': count,
                'grants': grants,
            }
            total_grants += count
            logger.info(f"✓ {source_config['name']}: {count} grants")
            
        except Exception as e:
            logger.error(f"✗ {source_config['name']} failed: {e}")
            results[source_key] = {
                'success': False,
                'error': str(e),
                'count': 0,
            }
    
    logger.info("=" * 60)
    logger.info(f"Scraping complete: {total_grants} total grants")
    logger.info("=" * 60)
    
    return results


def run_embeddings(
    sources: List[str] = None,
    dry_run: bool = False,
):
    """
    Re-embed all grants in Pinecone.
    
    Args:
        sources: List of source keys to embed, or None for all
        dry_run: Don't actually embed
    """
    logger.info("=" * 60)
    logger.info("Running embedding pipeline")
    logger.info("=" * 60)
    
    if dry_run:
        logger.info("DRY RUN - skipping embeddings")
        return
    
    try:
        mongo = MongoDBClient()
        pinecone = PineconeClient()
        
        # Ensure index exists
        pinecone.ensure_index()
        
        # Get grants to embed
        if sources:
            source_values = [SOURCES[s]['name'].lower().replace(' ', '_') for s in sources if s in SOURCES]
            grants_docs = []
            for source in source_values:
                grants_docs.extend(mongo.get_grants_by_source(source))
        else:
            grants_docs = mongo.get_all_grants()
        
        logger.info(f"Embedding {len(grants_docs)} grants...")
        
        total_vectors = 0
        errors = 0
        
        for i, doc in enumerate(grants_docs):
            try:
                # Convert doc to Grant object
                grant = Grant.from_dict(doc) if isinstance(doc, dict) else doc
                count = pinecone.upsert_grant(grant)
                total_vectors += count
            except Exception as e:
                logger.error(f"Error embedding {doc.get('grant_id', 'unknown')}: {e}")
                errors += 1
            
            if (i + 1) % 50 == 0:
                logger.info(f"Progress: {i + 1}/{len(grants_docs)} ({total_vectors} vectors)")
        
        logger.info(f"✓ Embedded {total_vectors} vectors ({errors} errors)")
        
    except Exception as e:
        logger.error(f"Embedding pipeline failed: {e}")
        raise


def update_stale_grants():
    """Mark grants with passed deadlines as closed."""
    logger.info("Updating stale grant statuses...")
    
    try:
        mongo = MongoDBClient()
        updated = mongo.update_stale_status()
        logger.info(f"✓ Updated {updated} stale grants to closed")
    except Exception as e:
        logger.error(f"Error updating stale grants: {e}")


def print_stats():
    """Print database statistics."""
    try:
        mongo = MongoDBClient()
        stats = mongo.get_stats()
        
        logger.info("=" * 60)
        logger.info("Database Statistics")
        logger.info("=" * 60)
        logger.info(f"Total grants: {stats['total_grants']}")
        logger.info(f"Active grants: {stats['active_grants']}")
        logger.info("By source:")
        for source, data in stats.get('by_source', {}).items():
            logger.info(f"  {source}: {data['total']} total, {data['active']} active")
        
    except Exception as e:
        logger.error(f"Error getting stats: {e}")


def main():
    parser = argparse.ArgumentParser(description='Ailsa Grant Pipeline')
    parser.add_argument(
        '--sources',
        nargs='+',
        choices=list(SOURCES.keys()),
        help='Specific sources to run (default: all)'
    )
    parser.add_argument(
        '--skip-embed',
        action='store_true',
        help='Skip embedding step'
    )
    parser.add_argument(
        '--embed-only',
        action='store_true',
        help='Only run embedding (no scraping)'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Don\'t save to database or embed'
    )
    parser.add_argument(
        '--limit',
        type=int,
        help='Limit grants per source (for testing)'
    )
    parser.add_argument(
        '--stats',
        action='store_true',
        help='Print stats and exit'
    )
    
    args = parser.parse_args()
    
    # Ensure logs directory exists
    Path('logs').mkdir(exist_ok=True)
    
    start_time = datetime.now(timezone.utc)
    logger.info(f"Pipeline started at {start_time.isoformat()}")
    
    try:
        if args.stats:
            print_stats()
            return
        
        if not args.embed_only:
            # Run scrapers
            results = run_scrapers(
                sources=args.sources,
                limit=args.limit,
                dry_run=args.dry_run,
            )
            
            # Update stale grants
            if not args.dry_run:
                update_stale_grants()
        
        if not args.skip_embed and not args.dry_run:
            # Run embeddings
            run_embeddings(
                sources=args.sources,
                dry_run=args.dry_run,
            )
        
        # Print final stats
        if not args.dry_run:
            print_stats()
        
        end_time = datetime.now(timezone.utc)
        duration = (end_time - start_time).total_seconds()
        logger.info(f"Pipeline completed in {duration:.1f} seconds")
        
    except KeyboardInterrupt:
        logger.info("Pipeline interrupted by user")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Pipeline failed: {e}")
        raise


if __name__ == '__main__':
    main()
