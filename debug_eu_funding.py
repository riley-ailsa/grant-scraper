#!/usr/bin/env python3
"""
Debug script to trace EU funding grants through the pipeline.

Identifies where grants are being dropped between:
1. API fetch
2. Parsing
3. Enrichment
4. Normalization
5. MongoDB upsert

Run with: python debug_eu_funding.py --source horizon --limit 100
"""

import json
import logging
import argparse
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter

import sys
sys.path.insert(0, str(Path(__file__).parent))

from scrapers.eu_funding import EUFundingScraper
from ailsa_shared.normalizers.eu_funding import normalize_eu_grant
from ailsa_shared import MongoDBClient

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
)
logger = logging.getLogger(__name__)


def debug_pipeline(source: str = 'horizon', limit: int = None, save_json: bool = True):
    """Run pipeline with detailed debugging at each stage."""

    print("=" * 80)
    print(f"DEBUG: EU Funding Pipeline - {source}")
    print("=" * 80)

    scraper = EUFundingScraper(source=source)

    # Determine framework
    if source == 'horizon':
        framework_id = scraper.HORIZON_EUROPE_ID
        programme_name = 'Horizon Europe'
    else:
        framework_id = scraper.DIGITAL_EUROPE_ID
        programme_name = 'Digital Europe'

    # STAGE 1: Fetch from API
    print("\n[STAGE 1] Fetching from API...")
    api_items = scraper.fetch_grants_list(framework_id, programme_name)
    print(f"  -> Fetched {len(api_items)} items from API")

    # Analyze API status distribution
    api_status_codes = []
    for item in api_items:
        codes = item.get('metadata', {}).get('status', [])
        api_status_codes.extend([str(c) for c in codes])

    api_status_counts = Counter(api_status_codes)
    print(f"  -> API status code distribution: {dict(api_status_counts)}")

    # Map to human-readable
    status_map = {"31094501": "forthcoming", "31094502": "open", "31094503": "closed"}
    print(f"  -> Human readable: {[(status_map.get(k, k), v) for k, v in api_status_counts.items()]}")

    if limit:
        api_items = api_items[:limit]
        print(f"  -> Limited to {limit} items for testing")

    # STAGE 2: Parse listings
    print("\n[STAGE 2] Parsing listings...")
    parsed_items = []
    parse_errors = []

    for item in api_items:
        try:
            raw = scraper.parse_listing(item)
            parsed_items.append(raw)
        except Exception as e:
            parse_errors.append({'item': item.get('metadata', {}).get('identifier'), 'error': str(e)})

    print(f"  -> Parsed {len(parsed_items)} items, {len(parse_errors)} errors")
    if parse_errors:
        print(f"  -> First parse errors: {parse_errors[:3]}")

    # Check for duplicate topic_ids in API response
    topic_ids = [p.get('topic_id') for p in parsed_items]
    unique_topic_ids = set(topic_ids)
    if len(topic_ids) != len(unique_topic_ids):
        dup_count = len(topic_ids) - len(unique_topic_ids)
        print(f"  -> WARNING: {dup_count} duplicate topic_ids in API response!")
        print(f"  -> Unique topics: {len(unique_topic_ids)}, Total items: {len(topic_ids)}")

        # Show which ones are duplicated
        topic_counts = Counter(topic_ids)
        duplicates = {k: v for k, v in topic_counts.items() if v > 1}
        print(f"  -> Topics with duplicates: {len(duplicates)}")
        print(f"  -> First 5 duplicated topics: {list(duplicates.items())[:5]}")

        # Analyze why there are duplicates - look at raw API data for a duplicate
        # Pick the one with most duplicates to analyze
        most_dups_id = max(duplicates.keys(), key=lambda k: duplicates[k])
        dup_items = [item for item in api_items if item.get('metadata', {}).get('identifier', [''])[0] == most_dups_id]
        print(f"\n  -> Analyzing duplicate '{most_dups_id}' ({len(dup_items)} entries):")

        # Check if projectIds are unique
        project_ids = [item.get('metadata', {}).get('projectId', [''])[0] for item in dup_items]
        unique_project_ids = set(project_ids)
        print(f"      Unique projectIds: {len(unique_project_ids)} out of {len(project_ids)}")

        for i, item in enumerate(dup_items[:8]):
            meta = item.get('metadata', {})
            # Look for cascade/call identifiers
            print(f"      Entry {i+1}:")
            print(f"        projectId={meta.get('projectId', [''])[0]}")
            print(f"        ccm2Id={meta.get('ccm2Id', [''])[0]}")
            print(f"        callccm2Id={meta.get('callccm2Id', [''])[0]}")
            print(f"        status={meta.get('status', [])}")
            print(f"        budget={meta.get('budget', [])}")
            print(f"        url={meta.get('url', [''])[0]}")

    # Analyze parsed status distribution
    parsed_status_counts = Counter([p.get('status', 'unknown') for p in parsed_items])
    print(f"  -> Parsed status distribution: {dict(parsed_status_counts)}")

    # STAGE 3: Enrich with topic details (skip for speed in debug mode)
    print("\n[STAGE 3] Enrichment (skipping for debug speed)...")
    enriched_items = parsed_items  # Skip enrichment for debugging

    # STAGE 4: Normalize
    print("\n[STAGE 4] Normalizing...")
    normalized_grants = []
    normalize_errors = []

    for raw in enriched_items:
        try:
            grant = normalize_eu_grant(raw)
            normalized_grants.append(grant)
        except Exception as e:
            normalize_errors.append({
                'topic_id': raw.get('topic_id'),
                'status': raw.get('status'),
                'error': str(e),
                'error_type': type(e).__name__,
            })

    print(f"  -> Normalized {len(normalized_grants)} grants, {len(normalize_errors)} errors")
    if normalize_errors:
        print(f"  -> First normalize errors:")
        for err in normalize_errors[:5]:
            print(f"      - {err['topic_id']}: {err['error_type']}: {err['error']}")

    # Analyze normalized status distribution
    normalized_status_counts = Counter([g.status.value for g in normalized_grants])
    print(f"  -> Normalized status distribution: {dict(normalized_status_counts)}")

    # Check for is_active flag
    active_counts = Counter([g.is_active for g in normalized_grants])
    print(f"  -> is_active distribution: {dict(active_counts)}")

    # STAGE 5: Check grant_id uniqueness
    print("\n[STAGE 5] Checking grant_id uniqueness...")
    grant_ids = [g.grant_id for g in normalized_grants]
    unique_ids = set(grant_ids)
    if len(grant_ids) != len(unique_ids):
        duplicates = [gid for gid in grant_ids if grant_ids.count(gid) > 1]
        print(f"  -> WARNING: {len(duplicates)} duplicate grant_ids!")
        print(f"  -> Duplicates: {list(set(duplicates))[:10]}")
    else:
        print(f"  -> All {len(grant_ids)} grant_ids are unique")

    # STAGE 6: Compare with MongoDB
    print("\n[STAGE 6] Comparing with MongoDB...")
    try:
        mongo = MongoDBClient()

        # Get existing grants for this source
        source_value = 'horizon_europe' if source == 'horizon' else 'digital_europe'
        existing_grants = mongo.get_grants_by_source(source_value)
        existing_ids = {g['grant_id'] for g in existing_grants}
        existing_status = Counter([g.get('status', 'unknown') for g in existing_grants])

        print(f"  -> MongoDB has {len(existing_grants)} grants for {source_value}")
        print(f"  -> MongoDB status distribution: {dict(existing_status)}")

        # Find missing grants
        new_ids = set(grant_ids)
        missing_in_db = new_ids - existing_ids
        extra_in_db = existing_ids - new_ids

        print(f"  -> New grants not in DB: {len(missing_in_db)}")
        print(f"  -> DB grants not in API: {len(extra_in_db)}")

        # Check open grants specifically
        open_in_api = [g for g in normalized_grants if g.status.value == 'open']
        open_in_db = [g for g in existing_grants if g.get('status') == 'open']

        print(f"\n  -> OPEN grants comparison:")
        print(f"     API has {len(open_in_api)} open grants")
        print(f"     DB has {len(open_in_db)} open grants")

        # Find open grants missing from DB
        open_ids_api = {g.grant_id for g in open_in_api}
        open_ids_db = {g['grant_id'] for g in open_in_db}
        open_missing = open_ids_api - open_ids_db

        if open_missing:
            print(f"     MISSING open grants: {len(open_missing)}")
            print(f"     First 5: {list(open_missing)[:5]}")

    except Exception as e:
        print(f"  -> MongoDB comparison failed: {e}")

    # STAGE 7: Summary
    print("\n" + "=" * 80)
    print("SUMMARY")
    print("=" * 80)
    print(f"API items:        {len(api_items)}")
    print(f"Parsed items:     {len(parsed_items)} ({len(parse_errors)} errors)")
    print(f"Normalized items: {len(normalized_grants)} ({len(normalize_errors)} errors)")
    print(f"")
    print(f"Status breakdown after normalization:")
    for status, count in sorted(normalized_status_counts.items()):
        print(f"  - {status}: {count}")

    # Analyze duplicates in detail
    duplicate_analysis = {}
    topic_counts = Counter([p.get('topic_id') for p in parsed_items])
    for topic_id, count in topic_counts.items():
        if count > 1:
            entries = [p for p in parsed_items if p.get('topic_id') == topic_id]
            duplicate_analysis[topic_id] = {
                'count': count,
                'entries': [
                    {
                        'deadline': e.get('deadline'),
                        'deadline_dates': e.get('deadline_dates'),
                        'call_identifier': e.get('call_identifier'),
                        'type_of_action': e.get('type_of_action'),
                        'budget': e.get('budget'),
                        'status': e.get('status'),
                    }
                    for e in entries
                ]
            }

    # Save debug output
    if save_json:
        debug_data = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'source': source,
            'api_count': len(api_items),
            'parsed_count': len(parsed_items),
            'normalized_count': len(normalized_grants),
            'unique_topic_count': len(set([p.get('topic_id') for p in parsed_items])),
            'duplicate_topic_count': len(duplicate_analysis),
            'parse_errors': parse_errors,
            'normalize_errors': normalize_errors,
            'status_distribution': {
                'api': dict(api_status_counts),
                'parsed': dict(parsed_status_counts),
                'normalized': dict(normalized_status_counts),
            },
            # Detailed duplicate analysis
            'duplicate_analysis': dict(list(duplicate_analysis.items())[:10]),
            # Sample of open grants for inspection
            'sample_open_grants': [
                {
                    'grant_id': g.grant_id,
                    'title': g.title[:80],
                    'status': g.status.value,
                    'url': g.url,
                }
                for g in normalized_grants if g.status.value == 'open'
            ][:10],
        }

        output_path = Path('data') / f'debug_{source}_{datetime.now().strftime("%Y%m%d_%H%M%S")}.json'
        output_path.parent.mkdir(exist_ok=True)
        with open(output_path, 'w') as f:
            json.dump(debug_data, f, indent=2, default=str)
        print(f"\nDebug data saved to: {output_path}")

    return normalized_grants, normalize_errors


def main():
    parser = argparse.ArgumentParser(description='Debug EU Funding Pipeline')
    parser.add_argument('--source', choices=['horizon', 'digital'], default='horizon')
    parser.add_argument('--limit', type=int, help='Limit API items for faster testing')
    parser.add_argument('--no-save', action='store_true', help='Do not save debug JSON')
    args = parser.parse_args()

    debug_pipeline(
        source=args.source,
        limit=args.limit,
        save_json=not args.no_save,
    )


if __name__ == '__main__':
    main()
