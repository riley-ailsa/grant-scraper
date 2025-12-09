#!/usr/bin/env python3
"""
Innovate UK Scraper - Production Ready

Scrapes funding competitions from the Innovation Funding Service (IFS).
Uses search listing pages only (individual competition pages return 403).

Usage:
    python innovate_uk.py                    # Full pipeline
    python innovate_uk.py --limit 5          # Test with 5 grants
    python innovate_uk.py --dry-run          # Scrape but don't save
"""

import re
import argparse
import logging
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from urllib.parse import urljoin
from pathlib import Path

from bs4 import BeautifulSoup

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from scrapers.base import BaseScraper
from ailsa_shared import MongoDBClient
from ailsa_shared.normalizers.innovate_uk import normalize_innovate_uk_grant

logger = logging.getLogger(__name__)


class InnovateUKScraper(BaseScraper):
    """Scraper for Innovate UK / Innovation Funding Service competitions.
    
    Extracts data from search listing pages since individual competition
    pages require authentication/return 403.
    """
    
    SOURCE_NAME = "innovate_uk"
    BASE_URL = "https://apply-for-innovation-funding.service.gov.uk"
    SEARCH_URL = f"{BASE_URL}/competition/search?keywords=&innovationAreaId="
    REQUEST_DELAY = 1.0
    
    # Windows UA works better with IFS
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
    }

    def discover_urls(self) -> List[str]:
        """Not used - we extract from search pages directly."""
        return []

    def scrape_page(self, url: str) -> Optional[Dict[str, Any]]:
        """Not used - we extract from search pages directly."""
        return None

    def fetch_page(self, url: str) -> Optional[str]:
        """Not used - we extract from search pages directly."""
        return None

    def parse_page(self, html: str, url: str) -> Dict[str, Any]:
        """Not used - we extract from search pages directly."""
        return {}

    def iter_search_pages(self):
        """Yield BeautifulSoup objects for each search page.
        
        Follows 'NextX to Y' pagination links.
        """
        url = self.SEARCH_URL
        visited = set()
        
        while url and url not in visited:
            visited.add(url)
            logger.info(f"Fetching search page: {url}")
            
            response = self.get(url)
            if not response:
                break
                
            soup = BeautifulSoup(response.text, 'lxml')
            yield soup
            
            # Find "NextX to Y" pagination link (no space after Next)
            next_link = None
            for a in soup.find_all('a'):
                text = a.get_text(strip=True)
                if text.startswith('Next') and ' to ' in text:
                    next_link = a
                    break
            
            if next_link and next_link.get('href'):
                # Use current URL as base for relative links
                next_href = next_link['href']
                if next_href.startswith('?'):
                    # Query-only href - append to search path
                    url = f"{self.BASE_URL}/competition/search{next_href}"
                else:
                    url = urljoin(self.BASE_URL, next_href)
            else:
                url = None

    def parse_listing_item(self, li) -> Optional[Dict[str, Any]]:
        """Parse a single competition listing item.
        
        Extracts: title, url, summary, eligibility, status, dates.
        """
        # Must have competition link
        link = li.select_one('a[href*="/competition/"]')
        if not link:
            return None
        
        href = link.get('href', '')
        if not re.match(r'/competition/\d+/', href):
            return None
        
        # Build full URL
        url = urljoin(self.BASE_URL, href)
        
        # Extract competition ID
        match = re.search(r'/competition/(\d+)/', href)
        competition_id = match.group(1) if match else None
        
        raw = {
            'url': url,
            'competition_id': competition_id,
            'source': 'innovate_uk',
            'scraped_at': datetime.now(timezone.utc).isoformat(),
        }
        
        # Title from h2
        title_elem = li.select_one('h2')
        if title_elem:
            raw['title'] = title_elem.get_text(strip=True)
        
        # Summary - first div after title
        summary_div = li.select_one('h2 + div.wysiwyg-styles')
        if summary_div:
            raw['summary'] = summary_div.get_text(strip=True)
        
        # Eligibility section
        for h3 in li.select('h3'):
            if h3.get_text(strip=True).lower() == 'eligibility':
                elig_div = h3.find_next_sibling('div')
                if elig_div:
                    raw['eligibility'] = elig_div.get_text(' ', strip=True)
                break
        
        # Status - find h3 with status keywords
        for h3 in li.select('h3'):
            text = h3.get_text(strip=True).lower()
            if 'open' in text or 'closing' in text or 'closed' in text or 'upcoming' in text:
                raw['status'] = h3.get_text(strip=True)
                break
        
        # Dates from definition list
        for dt in li.select('dl dt'):
            dd = dt.find_next_sibling('dd')
            if dd:
                label = dt.get_text(strip=True).lower()
                value = dd.get_text(strip=True)
                if 'open' in label:
                    raw['opens_date'] = value
                elif 'close' in label:
                    raw['closes_date'] = value
        
        return raw

    def run_pipeline(self, limit: int = None) -> List[Dict[str, Any]]:
        """Run the Innovate UK scraping pipeline.
        
        Extracts all competition data from search listing pages.
        """
        all_raw = []
        
        for soup in self.iter_search_pages():
            # Find all competition list items
            for li in soup.select('li'):
                raw = self.parse_listing_item(li)
                if raw and raw.get('title'):
                    all_raw.append(raw)
                    
                    if limit and len(all_raw) >= limit:
                        break
            
            if limit and len(all_raw) >= limit:
                break
        
        logger.info(f"Extracted {len(all_raw)} competitions from search listings")
        return all_raw


def run_pipeline(
    limit: int = None,
    dry_run: bool = False,
    save_json: bool = True,
) -> List[Dict[str, Any]]:
    """Run the Innovate UK scraping pipeline."""
    
    scraper = InnovateUKScraper()
    
    # Get raw data from search listings
    raw_grants = scraper.run_pipeline(limit=limit)
    
    if not raw_grants:
        logger.warning("No grants found")
        return []
    
    # Normalize
    logger.info("Normalizing grants...")
    normalized = []
    for raw in raw_grants:
        try:
            grant = normalize_innovate_uk_grant(raw)
            normalized.append(grant)
        except Exception as e:
            logger.error(f"Failed to normalize {raw.get('title', 'unknown')}: {e}")
    
    logger.info(f"Normalized {len(normalized)} grants")
    
    # Save to JSON for debugging
    if save_json:
        import json
        output_path = Path(__file__).parent.parent / "data" / "innovate_uk_grants.json"
        output_path.parent.mkdir(exist_ok=True)
        with open(output_path, 'w') as f:
            json.dump([g.to_dict() for g in normalized], f, indent=2, default=str)
        logger.info(f"Saved to {output_path}")
    
    # Save to database
    if not dry_run and normalized:
        logger.info("Saving to MongoDB...")
        db = MongoDBClient()
        saved = db.upsert_grants(normalized)
        logger.info(f"Saved {saved} grants to database")
    elif dry_run:
        logger.info("DRY RUN - not saving to database")
        for g in normalized[:5]:
            logger.info(f"  {g.grant_id}: {g.title[:50]}... ({g.status})")
    
    return normalized


def main():
    parser = argparse.ArgumentParser(description='Innovate UK Scraper')
    parser.add_argument('--limit', type=int, help='Limit number of grants')
    parser.add_argument('--dry-run', action='store_true', help='Do not save to database')
    args = parser.parse_args()
    
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    
    logger.info("=" * 60)
    logger.info("Innovate UK Scraper - Production Pipeline")
    logger.info("=" * 60)
    
    grants = run_pipeline(
        limit=args.limit,
        dry_run=args.dry_run,
    )
    
    logger.info(f"Pipeline complete: {len(grants)} grants")


if __name__ == "__main__":
    main()
