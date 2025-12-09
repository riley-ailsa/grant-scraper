#!/usr/bin/env python3
"""
EU Funding Scraper - Production Ready

Covers both major EU funding programmes:
- Horizon Europe: €95.5 billion for research and innovation (2021-2027)
- Digital Europe: €7.5 billion for digital transformation (2021-2027)

Usage:
    python eu_funding.py                        # Full pipeline (both programmes)
    python eu_funding.py --source horizon       # Horizon Europe only
    python eu_funding.py --source digital       # Digital Europe only
    python eu_funding.py --limit 5              # Test with 5 grants per source
    python eu_funding.py --dry-run              # Scrape but don't save
"""

import json
import re
import argparse
import logging
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from tqdm import tqdm

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from scrapers.base import BaseScraper
from ailsa_shared import MongoDBClient
from ailsa_shared.normalizers.eu_funding import normalize_eu_grant

logger = logging.getLogger(__name__)


class EUFundingScraper(BaseScraper):
    """Scraper for EU funding opportunities (Horizon Europe & Digital Europe)."""
    
    SOURCE_NAME = "eu_funding"
    BASE_API_URL = "https://api.tech.ec.europa.eu/search-api/prod/rest/search"
    TOPIC_DETAIL_JSON_URL = "https://ec.europa.eu/info/funding-tenders/opportunities/data/topicDetails/{topic_id}.json"
    TOPIC_DETAIL_HTML_URL = "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/topic-details/{topic_id}"
    
    # Framework Programme IDs
    HORIZON_EUROPE_ID = "43108390"
    DIGITAL_EUROPE_ID = "43152860"
    
    REQUEST_DELAY = 0.3
    MAX_WORKERS = 3

    def __init__(self, source: str = None, **kwargs):
        super().__init__(**kwargs)
        self.source_filter = source  # 'horizon', 'digital', or None for both

    def discover_urls(self) -> List[str]:
        """For EU, we use API to get listings directly."""
        return []  # Not used - we use fetch_grants_list instead

    def scrape_page(self, url: str) -> Optional[Dict[str, Any]]:
        """Not used for EU - we fetch from API."""
        return None

    def fetch_grants_list(self, framework_id: str, programme_name: str) -> List[Dict[str, Any]]:
        """Fetch all grant listings for a specific EU programme from the API."""
        logger.info(f"Fetching {programme_name} grant listings from EU API...")
        
        all_items = []
        page = 1
        
        query = {
            "bool": {
                "must": [
                    {"term": {"programmePeriod": "2021 - 2027"}},
                    {"terms": {"frameworkProgramme": [framework_id]}},
                    {"terms": {"status": ["31094501", "31094502", "31094503"]}},  # Open, Forthcoming, Closed
                ]
            }
        }
        
        sort = {"field": "sortStatus", "order": "ASC"}
        languages = ["en"]
        
        while True:
            params = {
                "apiKey": "SEDIA",
                "text": "***",
                "pageSize": "100",
                "pageNumber": str(page)
            }
            
            try:
                response = requests.post(
                    self.BASE_API_URL,
                    params=params,
                    files={
                        "query": ("blob", json.dumps(query), "application/json"),
                        "languages": ("blob", json.dumps(languages), "application/json"),
                        "sort": ("blob", json.dumps(sort), "application/json"),
                    },
                    headers={"User-Agent": self.HEADERS["User-Agent"]},
                    timeout=40,
                )
                response.raise_for_status()
                data = response.json()
            except Exception as e:
                logger.error(f"API request failed on page {page}: {e}")
                break
            
            results = data.get("results", [])
            if not results:
                break
            
            for r in results:
                r['_source_programme'] = programme_name
                r['_framework_id'] = framework_id
            
            all_items.extend(results)
            
            total_results = data.get("totalResults", 0)
            total_pages = (total_results + 99) // 100
            
            logger.info(f"Page {page}/{total_pages}: fetched {len(results)} items (total: {len(all_items)}/{total_results})")
            
            page += 1
            if page > 500:
                break
        
        logger.info(f"Fetched {len(all_items)} total items for {programme_name}")
        return all_items

    def fetch_topic_details(self, topic_id: str) -> Optional[Dict[str, Any]]:
        """Fetch detailed topic information from JSON endpoint.
        
        Note: Older/archived topics return 404 - this is expected and handled gracefully.
        The endpoint requires lowercase topic IDs.
        """
        # Topic detail endpoint requires lowercase
        url = self.TOPIC_DETAIL_JSON_URL.format(topic_id=topic_id.lower())
        
        try:
            # Use requests directly to avoid logging 404s as warnings
            response = self.session.get(
                url,
                headers=self.HEADERS,
                timeout=15,
            )
            if response.status_code == 200:
                return response.json()
            # Log first few failures to debug
            elif not hasattr(self, '_debug_logged'):
                self._debug_logged = True
                logger.debug(f"Topic detail fetch failed: {url} -> {response.status_code}")
        except Exception as e:
            if not hasattr(self, '_debug_logged'):
                self._debug_logged = True
                logger.debug(f"Topic detail fetch error: {url} -> {e}")
        
        return None

    def parse_listing(self, item: Dict) -> Dict[str, Any]:
        """Parse an API listing item into raw grant format.
        
        The search API returns rich metadata - we extract everything available here
        so we don't need to fetch individual topic detail pages.
        """
        metadata = item.get("metadata", {})
        
        def get_first(field):
            """Helper to get first value from list or return as-is."""
            val = metadata.get(field, [])
            if isinstance(val, list):
                return val[0] if val else ''
            return val or ''
        
        def get_all(field):
            """Helper to get all values as list."""
            val = metadata.get(field, [])
            if isinstance(val, list):
                return val
            return [val] if val else []
        
        # Extract topic ID and cascade call identifiers
        topic_id = get_first("identifier")
        ccm2_id = get_first("ccm2Id")  # Project/grant agreement ID
        call_ccm2_id = get_first("callccm2Id")  # Cascade call ID (not unique alone)
        project_id = get_first("projectId")

        # Generate unique_id by combining call_ccm2_id with topic_id
        # - For cascade calls: same topic_id, different call_ccm2_id → "10381_TOPIC" is unique
        # - For standard calls: different topic_id, same call_ccm2_id → "CALL_TOPIC-A" vs "CALL_TOPIC-B"
        # - Fall back to topic_id alone if no call_ccm2_id
        if call_ccm2_id:
            unique_id = f"{call_ccm2_id}_{topic_id}"
        else:
            unique_id = topic_id

        # Build the URL - use cascade call URL if we have callccm2Id
        if call_ccm2_id:
            url = f"https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/competitive-calls-cs/{call_ccm2_id}"
        else:
            url = self.TOPIC_DETAIL_HTML_URL.format(topic_id=topic_id)

        raw = {
            'topic_id': topic_id,
            'identifier': topic_id,
            'ccm2_id': ccm2_id,  # Project/grant agreement ID
            'call_ccm2_id': call_ccm2_id,  # Cascade call ID
            'project_id': project_id,
            'unique_id': unique_id,  # Used for grant_id generation (call_ccm2_id + topic_id)
            'title': get_first("title") or item.get("content", ""),
            'status': self._parse_status(metadata.get("status", [])),
            'framework_programme': item.get('_source_programme', ''),
            'url': url,
            'scraped_at': datetime.now(timezone.utc),
            # Project info for cascade calls
            'project_name': get_first("projectName"),
            'project_acronym': get_first("projectAcronym"),
        }
        
        # Dates - extract all available
        raw['deadline'] = get_first("deadlineDates")
        raw['deadline_dates'] = get_all("deadlineDates")
        raw['opening_date'] = get_first("startDate")
        raw['closing_date'] = get_first("deadlineDates")  # alias
        
        # Budget
        raw['budget'] = get_first("budget")
        raw['budget_topic'] = get_first("budgetTopicAction")
        
        # Type and action
        raw['action_type'] = get_first("actionType")
        raw['type_of_action'] = get_first("typeOfAction") 
        raw['funding_type'] = get_first("fundingType")
        
        # Description and content
        raw['description'] = get_first("description")
        raw['keywords'] = get_all("keywords")
        raw['tags'] = get_all("tags")
        
        # Programme info
        raw['programme_name'] = get_first("programmeName")
        raw['programme_period'] = get_first("programmePeriod")
        raw['call_identifier'] = get_first("callIdentifier")
        raw['call_title'] = get_first("callTitle")
        
        # Destination/cluster
        raw['destination'] = get_first("destination")
        raw['destination_details'] = get_first("destinationDetails")
        
        # Additional fields
        raw['topic_type'] = get_first("topicType")
        raw['topic_mbp'] = get_first("topicMbp")
        raw['expected_grants'] = get_first("expectedGrants")
        raw['deadline_model'] = get_first("deadlineModel")
        
        # Conditions
        raw['max_contribution'] = get_first("maxContribution")
        raw['min_contribution'] = get_first("minContribution")
        
        return raw

    def enrich_with_details(self, raw: Dict) -> Dict:
        """Enrich raw data with topic detail page information.
        
        The topicDetails JSON contains rich data:
        - description: Full HTML description/scope
        - conditions: Eligibility, evaluation criteria, documents
        - supportInfo: Contact and help info
        - budgetOverviewJSONItem: Detailed budget breakdown
        - keywords, tags: Searchable terms
        - actions: Status and deadline details
        
        Returns raw dict with _enriched=True if successful.
        """
        topic_id = raw.get('topic_id')
        if not topic_id:
            return raw
        
        details = self.fetch_topic_details(topic_id)
        if not details:
            return raw
        
        topic_details = details.get('TopicDetails', {})
        if not topic_details:
            return raw
        
        # Mark as enriched
        raw['_enriched'] = True
        
        # Core content
        if topic_details.get('description'):
            raw['description'] = topic_details['description']
        
        if topic_details.get('conditions'):
            raw['conditions'] = topic_details['conditions']
        
        if topic_details.get('supportInfo'):
            raw['support_info'] = topic_details['supportInfo']
        
        # Keywords and tags from detail page (more complete than search API)
        if topic_details.get('keywords'):
            raw['keywords'] = topic_details['keywords']
        
        if topic_details.get('tags'):
            raw['tags'] = topic_details['tags']
        
        # Call info
        if topic_details.get('callIdentifier'):
            raw['call_identifier'] = topic_details['callIdentifier']
        if topic_details.get('callTitle'):
            raw['call_title'] = topic_details['callTitle']
        
        # Framework/programme info
        framework = topic_details.get('frameworkProgramme', {})
        if framework:
            raw['framework_abbreviation'] = framework.get('abbreviation', '')
            raw['framework_description'] = framework.get('description', '')
        
        # Programme division
        divisions = topic_details.get('programmeDivision', [])
        if divisions:
            raw['programme_divisions'] = [d.get('description', '') for d in divisions]
        
        # Budget overview
        budget_overview = topic_details.get('budgetOverviewJSONItem', {})
        if budget_overview and isinstance(budget_overview, dict):
            raw['budget_overview'] = budget_overview
            
            # Extract total budget from budgetTopicActionMap
            budget_map = budget_overview.get('budgetTopicActionMap', {})
            if isinstance(budget_map, dict):
                for actions in budget_map.values():
                    if isinstance(actions, list):
                        for action in actions:
                            if not isinstance(action, dict):
                                continue
                            budget_years = action.get('budgetYearMap', {})
                            if isinstance(budget_years, dict) and budget_years:
                                try:
                                    total = sum(int(v) for v in budget_years.values() if v)
                                    if total and (not raw.get('budget') or total > 0):
                                        raw['budget'] = str(total)
                                except (ValueError, TypeError):
                                    pass
                            
                            if action.get('deadlineModel'):
                                raw['deadline_model'] = action['deadlineModel']
                            if action.get('expectedGrants'):
                                raw['expected_grants'] = action['expectedGrants']
                            if action.get('minContribution'):
                                raw['min_contribution'] = action['minContribution']
                            if action.get('maxContribution'):
                                raw['max_contribution'] = action['maxContribution']
                    elif isinstance(actions, dict):
                        # Single action object instead of list
                        action = actions
                        budget_years = action.get('budgetYearMap', {})
                        if isinstance(budget_years, dict) and budget_years:
                            try:
                                total = sum(int(v) for v in budget_years.values() if v)
                                if total and (not raw.get('budget') or total > 0):
                                    raw['budget'] = str(total)
                            except (ValueError, TypeError):
                                pass
        
        # Actions (status details)
        actions = topic_details.get('actions', [])
        if actions and isinstance(actions, list) and len(actions) > 0:
            action = actions[0]
            if isinstance(action, dict):
                status_info = action.get('status', {})
                if isinstance(status_info, dict) and status_info:
                    raw['status_detail'] = status_info.get('description', '')

                # Type of action
                types = action.get('types', [])
                if types and isinstance(types, list) and len(types) > 0:
                    if isinstance(types[0], dict):
                        raw['type_of_action'] = types[0].get('typeOfAction', '')
        
        # Latest updates/news
        latest_infos = topic_details.get('latestInfos', [])
        if latest_infos:
            raw['latest_updates'] = [info.get('content', '') for info in latest_infos[:3]]
        
        return raw

    def _parse_status(self, status_codes: List) -> str:
        """Convert status codes to status string."""
        # Verified against EU portal counts Dec 2024:
        # 31094501 = Forthcoming (11), 31094502 = Open (170), 31094503 = Closed (3274)
        status_map = {
            "31094501": "forthcoming",
            "31094502": "open",
            "31094503": "closed",
        }

        if not status_codes:
            logger.warning("No status codes provided")
            return "unknown"

        for code in status_codes:
            # Handle both int and string codes from API
            code_str = str(code).strip()
            if code_str in status_map:
                return status_map[code_str]

        # Log unknown status codes for debugging
        logger.warning(f"Unknown status codes: {status_codes} (types: {[type(c).__name__ for c in status_codes]})")
        return "unknown"

    def run_pipeline(self, limit: int = None) -> List[Dict[str, Any]]:
        """Run the EU funding pipeline."""
        all_raw = []
        
        # Determine which programmes to fetch
        programmes = []
        if self.source_filter is None or self.source_filter == 'horizon':
            programmes.append((self.HORIZON_EUROPE_ID, 'Horizon Europe'))
        if self.source_filter is None or self.source_filter == 'digital':
            programmes.append((self.DIGITAL_EUROPE_ID, 'Digital Europe'))
        
        # Fetch listings from each programme
        for framework_id, programme_name in programmes:
            items = self.fetch_grants_list(framework_id, programme_name)
            
            if limit:
                items = items[:limit]
            
            # Parse each item
            for item in items:
                raw = self.parse_listing(item)
                all_raw.append(raw)
        
        logger.info(f"Parsed {len(all_raw)} total grant listings")

        # Deduplicate by unique_id (API sometimes returns duplicates)
        seen_ids = set()
        deduped = []
        for raw in all_raw:
            uid = raw.get('unique_id')
            if uid and uid not in seen_ids:
                seen_ids.add(uid)
                deduped.append(raw)
            elif not uid:
                deduped.append(raw)  # Keep items without unique_id

        if len(deduped) < len(all_raw):
            logger.info(f"Removed {len(all_raw) - len(deduped)} duplicate API entries")
        all_raw = deduped

        # Optionally enrich with topicDetails JSON (gracefully handles 404s)
        # The search API already has: title, status, deadline, keywords, budget
        # TopicDetails adds: description, conditions, scope, supportInfo
        logger.info("Enriching grants with topic details (404s expected for archived topics)...")
        
        enriched = []
        success_count = 0
        for raw in tqdm(all_raw, desc="Processing"):
            enriched_raw = self.enrich_with_details(raw)
            enriched.append(enriched_raw)
            if enriched_raw.get('_enriched'):
                success_count += 1
        
        logger.info(f"Enrichment complete: {success_count}/{len(all_raw)} topics had detail pages")
        return enriched


def run_pipeline(
    source: str = None,
    limit: int = None,
    dry_run: bool = False,
    output_dir: str = None
):
    """Run the full EU funding pipeline."""
    logger.info("=" * 60)
    logger.info("EU Funding Scraper - Production Pipeline")
    logger.info(f"Source filter: {source or 'all'}")
    logger.info("=" * 60)
    
    scraper = EUFundingScraper(source=source)
    
    # Fetch and enrich
    raw_grants = scraper.run_pipeline(limit=limit)
    
    if not raw_grants:
        logger.warning("No grants fetched")
        return
    
    # Normalize
    logger.info("Normalizing grants...")
    grants = []
    normalization_errors = []

    # Track status distribution before normalization
    status_counts_raw = {}
    for raw in raw_grants:
        status = raw.get('status', 'unknown')
        status_counts_raw[status] = status_counts_raw.get(status, 0) + 1
    logger.info(f"Raw status distribution: {status_counts_raw}")

    for raw in raw_grants:
        try:
            grant = normalize_eu_grant(raw)
            grants.append(grant)
        except Exception as e:
            normalization_errors.append({
                'topic_id': raw.get('topic_id'),
                'error': str(e),
                'status': raw.get('status'),
            })
            logger.error(f"Error normalizing {raw.get('topic_id')}: {e}")

    # Log normalization stats
    logger.info(f"Normalized {len(grants)} grants, {len(normalization_errors)} errors")
    if normalization_errors:
        logger.warning(f"First 5 normalization errors: {normalization_errors[:5]}")

    # Track status distribution after normalization
    status_counts_normalized = {}
    for g in grants:
        status = g.status.value if hasattr(g.status, 'value') else str(g.status)
        status_counts_normalized[status] = status_counts_normalized.get(status, 0) + 1
    logger.info(f"Normalized status distribution: {status_counts_normalized}")
    
    # Save
    if dry_run:
        logger.info("DRY RUN - not saving to database")
        for g in grants[:3]:
            logger.info(f"  {g.grant_id}: {g.title[:60]}...")
    else:
        logger.info("Saving to MongoDB...")
        mongo = MongoDBClient()
        success, errors = mongo.upsert_grants(grants)
        logger.info(f"MongoDB: {success} saved, {errors} errors")
    
    # Save raw JSON
    if output_dir:
        output_path = Path(output_dir) / 'eu_funding_grants.json'
        with open(output_path, 'w') as f:
            json.dump([g.to_dict() for g in grants], f, indent=2, default=str)
        logger.info(f"Saved to {output_path}")
    
    return grants


def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
    )
    
    parser = argparse.ArgumentParser(description='EU Funding Scraper')
    parser.add_argument('--source', choices=['horizon', 'digital'], help='Source programme')
    parser.add_argument('--limit', type=int, help='Limit number of grants per source')
    parser.add_argument('--dry-run', action='store_true', help='Don\'t save to database')
    parser.add_argument('--output', type=str, default='data', help='Output directory')
    args = parser.parse_args()
    
    run_pipeline(
        source=args.source,
        limit=args.limit,
        dry_run=args.dry_run,
        output_dir=args.output,
    )


if __name__ == '__main__':
    main()
