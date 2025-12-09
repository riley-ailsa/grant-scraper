#!/usr/bin/env python3
"""
Eureka Network Scraper - Production Ready

Covers Globalstars, Eurostars, Network Projects, Clusters, and Innowwide.

Usage:
    python eureka.py                    # Full pipeline
    python eureka.py --limit 5          # Test with 5 grants
    python eureka.py --dry-run          # Scrape but don't save
"""

import re
import argparse
import logging
import json
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from urllib.parse import urljoin
from pathlib import Path

from bs4 import BeautifulSoup
from tqdm import tqdm

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from scrapers.base import BaseScraper
from ailsa_shared import MongoDBClient
from ailsa_shared.normalizers.eureka import normalize_eureka_grant

logger = logging.getLogger(__name__)


class EurekaScraper(BaseScraper):
    """Scraper for Eureka Network funding calls."""
    
    SOURCE_NAME = "eureka"
    BASE_URL = "https://www.eurekanetwork.org"
    CALLS_URL = f"{BASE_URL}/programmes-and-calls/"
    REQUEST_DELAY = 0.5

    # Known call URL patterns
    CALL_URL_PATTERNS = [
        r'/programmes-and-calls/[^/]+/[^/]+-\d{4}',
        r'/programmes-and-calls/[^/]+/[^/]+-call',
        r'/opencalls/',
        r'/globalstars/[^/]+-\d{4}',
        r'/eurostars/[^/]+-\d{4}',
    ]

    def discover_urls(self) -> List[str]:
        """Discover all Eureka call URLs using status filters."""
        logger.info("Discovering Eureka calls...")

        # Store url -> status mapping
        self._url_status_map = {}
        urls = set()

        # Use the status filter pages - much cleaner than guessing
        status_pages = [
            (f"{self.BASE_URL}/programmes-and-calls/?status=open", "open"),
            (f"{self.BASE_URL}/programmes-and-calls/?status=upcoming", "upcoming"),
            (f"{self.BASE_URL}/programmes-and-calls/?status=closed", "closed"),
        ]

        for status_url, status_label in status_pages:
            logger.info(f"Fetching {status_url}")
            response = self.get(status_url)
            if not response:
                continue
            
            soup = BeautifulSoup(response.text, 'lxml')
            page_count = 0
            
            # Extract call links from the listing
            for link in soup.select('a[href*="/programmes-and-calls/"]'):
                href = link.get('href', '')
                
                # Skip the status filter pages themselves
                if '?status=' in href or 'paged=' in href:
                    continue
                
                # Skip pure programme overview pages (not actual calls)
                skip_endings = (
                    '/programmes-and-calls',
                    '/network-projects',
                    '/globalstars',
                    '/eurostars',
                    '/innowwide',
                    '/eureka-clusters',
                    '/fast-track-to-the-eic-accelerator',
                    '/investment-readiness',
                )
                if href.rstrip('/').endswith(skip_endings):
                    continue

                # Skip pagination pages and investment-readiness events
                if '/page/' in href or 'investment-readiness/' in href:
                    continue
                
                # Normalize URL
                if href.startswith('/'):
                    full_url = f"{self.BASE_URL}{href}"
                elif href.startswith('http'):
                    full_url = href
                else:
                    continue
                
                # Must be on eurekanetwork.org
                if 'eurekanetwork.org' in full_url:
                    clean_url = full_url.rstrip('/')
                    if clean_url not in urls:
                        urls.add(clean_url)
                        self._url_status_map[clean_url] = status_label
                        page_count += 1
            
            logger.info(f"  Page 1: found {page_count} calls")
            
            # Check for pagination on each status page
            page = 2
            while page <= 10:
                # Eureka uses 'paged=' parameter, not 'page='
                paginated_url = f"{status_url}&paged={page}"
                page_response = self.get(paginated_url)
                if not page_response:
                    break
                
                page_soup = BeautifulSoup(page_response.text, 'lxml')
                page_links = page_soup.select('a[href*="/programmes-and-calls/"]')
                
                page_count = 0
                for link in page_links:
                    href = link.get('href', '')
                    if '?status=' in href or 'paged=' in href:
                        continue
                    if href.startswith('/'):
                        full_url = f"{self.BASE_URL}{href}"
                    elif href.startswith('http'):
                        full_url = href
                    else:
                        continue
                    
                    clean_url = full_url.rstrip('/')
                    if 'eurekanetwork.org' in clean_url and clean_url not in urls:
                        urls.add(clean_url)
                        self._url_status_map[clean_url] = status_label
                        page_count += 1
                
                if page_count == 0:
                    break
                    
                logger.info(f"  Page {page}: found {page_count} more calls")
                page += 1
        
        logger.info(f"Discovered {len(urls)} call URLs")
        return list(urls)

    def _is_call_url(self, href: str) -> bool:
        """Check if URL looks like a call page."""
        if not href:
            return False
        
        # Must not be a pure programme overview
        overview_patterns = [
            r'/programmes-and-calls/$',
            r'/programmes-and-calls/network-projects/$',
            r'/programmes-and-calls/globalstars/$',
            r'/programmes-and-calls/eurostars/$',
            r'/programmes-and-calls/innowwide/$',
            r'/programmes-and-calls/eureka-clusters/$',
        ]
        
        for pattern in overview_patterns:
            if re.search(pattern, href):
                return False
        
        # Check if matches call pattern
        for pattern in self.CALL_URL_PATTERNS:
            if re.search(pattern, href):
                return True
        
        # Also accept URLs with call-like keywords
        call_keywords = ['call', 'open-call', 'deadline', 'apply']
        href_lower = href.lower()
        if any(kw in href_lower for kw in call_keywords):
            if '/programmes-and-calls/' in href and href.count('/') > 4:
                return True
        
        return False

    def scrape_page(self, url: str) -> Optional[Dict[str, Any]]:
        """Scrape a single Eureka call page."""
        response = self.get(url)
        if not response:
            return None

        soup = BeautifulSoup(response.text, 'lxml')

        # Get status from discovery phase if available
        status_from_page = getattr(self, '_url_status_map', {}).get(url)

        raw = {
            'url': url,
            'scraped_at': datetime.now(timezone.utc),
            'status': status_from_page,  # Pass status discovered from listing page
        }
        
        # Title
        title_elem = soup.select_one('h1, .page-title, .entry-title')
        raw['title'] = title_elem.get_text(strip=True) if title_elem else ''
        
        if not raw['title'] or len(raw['title']) < 5:
            return None
        
        # Generate call ID from URL
        raw['call_id'] = self._generate_call_id(url)
        
        # Extract programme type
        raw['programme_type'] = self._detect_programme_type(url, raw['title'])
        
        # Extract content sections
        self._extract_sections(soup, raw)
        
        # Extract dates
        self._extract_dates(soup, raw)
        
        # Extract documents
        documents = []
        for link in soup.select('a[href$=".pdf"], a[href*="/document/"], a[href*="/download/"]'):
            href = link.get('href', '')
            title = link.get_text(strip=True)
            if href and title:
                full_url = urljoin(url, href)
                documents.append({
                    'title': title,
                    'url': full_url,
                    'type': 'PDF' if '.pdf' in href else 'Document',
                })
        raw['documents'] = documents
        
        # Contact info
        for link in soup.select('a[href^="mailto:"]'):
            raw['contact_email'] = link['href'].replace('mailto:', '')
            break
        
        return raw

    def _generate_call_id(self, url: str) -> str:
        """Generate call ID from URL."""
        slug = url.rstrip('/').split('/')[-1]
        return slug.replace(' ', '_')

    def _detect_programme_type(self, url: str, title: str) -> str:
        """Detect Eureka programme type."""
        combined = (url + title).lower()
        
        programme_map = {
            'globalstars': 'Globalstars',
            'eurostars': 'Eurostars',
            'network': 'Network Projects',
            'cluster': 'Clusters',
            'innowwide': 'Innowwide',
        }
        
        for key, name in programme_map.items():
            if key in combined:
                return name
        
        return 'Network Projects'

    def _extract_sections(self, soup: BeautifulSoup, raw: Dict):
        """Extract content sections from page."""
        # Main content
        main_content = soup.select_one('main, article, .entry-content, .page-content, #content')
        if main_content:
            raw['description'] = main_content.get_text(separator='\n', strip=True)[:3000]
        
        # Try to find specific sections
        raw['eligibility_text'] = self._extract_section_by_keywords(
            soup, ['eligibility', 'who can apply', 'eligible', 'participants']
        )
        
        raw['funding_text'] = self._extract_section_by_keywords(
            soup, ['funding', 'budget', 'financial', 'support']
        )
        
        raw['how_to_apply_text'] = self._extract_section_by_keywords(
            soup, ['how to apply', 'application', 'submit', 'process']
        )
        
        raw['scope'] = self._extract_section_by_keywords(
            soup, ['scope', 'topics', 'themes', 'areas', 'objectives']
        )
        
        # Country information (important for Globalstars)
        raw['country_info'] = self._extract_section_by_keywords(
            soup, ['countries', 'partner countries', 'participating']
        )

    def _extract_section_by_keywords(self, soup: BeautifulSoup, keywords: List[str]) -> str:
        """Extract section by looking for header keywords."""
        for keyword in keywords:
            for header in soup.select('h2, h3, h4, strong, b'):
                if keyword.lower() in header.get_text().lower():
                    content_parts = []
                    sibling = header.find_next_sibling()
                    
                    # If header is in a div, get siblings of parent
                    if sibling is None and header.parent:
                        sibling = header.parent.find_next_sibling()
                    
                    count = 0
                    while sibling and count < 10:
                        if sibling.name in ['h2', 'h3'] and sibling != header:
                            break
                        if sibling.name in ['p', 'ul', 'ol', 'div', 'table']:
                            text = sibling.get_text(separator='\n', strip=True)
                            if text:
                                content_parts.append(text)
                        sibling = sibling.find_next_sibling()
                        count += 1
                    
                    if content_parts:
                        return '\n'.join(content_parts)
        
        return ''

    def _extract_dates(self, soup: BeautifulSoup, raw: Dict):
        """Extract dates from page."""
        text = soup.get_text().lower()
        
        # Opening date patterns
        open_patterns = [
            r'opens?[:\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
            r'opens?[:\s]+(\d{1,2}\s+\w+\s+\d{4})',
            r'start[:\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
            r'start[:\s]+(\d{1,2}\s+\w+\s+\d{4})',
        ]
        
        for pattern in open_patterns:
            match = re.search(pattern, text)
            if match:
                raw['start_date'] = match.group(1)
                break
        
        # Closing date patterns
        close_patterns = [
            r'deadline[:\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
            r'deadline[:\s]+(\d{1,2}\s+\w+\s+\d{4})',
            r'closes?[:\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
            r'closes?[:\s]+(\d{1,2}\s+\w+\s+\d{4})',
            r'submission[:\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
            r'submission[:\s]+(\d{1,2}\s+\w+\s+\d{4})',
        ]
        
        for pattern in close_patterns:
            match = re.search(pattern, text)
            if match:
                raw['end_date'] = match.group(1)
                raw['deadline'] = match.group(1)
                break


def run_pipeline(limit: int = None, dry_run: bool = False, output_dir: str = None):
    """Run the full Eureka pipeline."""
    logger.info("=" * 60)
    logger.info("Eureka Network Scraper - Production Pipeline")
    logger.info("=" * 60)
    
    scraper = EurekaScraper()
    
    # Discover
    urls = scraper.discover_urls()
    if limit:
        urls = urls[:limit]
    
    if not urls:
        logger.warning("No URLs discovered")
        return
    
    # Scrape
    logger.info(f"Scraping {len(urls)} calls...")
    raw_grants = []
    for url in tqdm(urls, desc="Scraping"):
        raw = scraper.scrape_page(url)
        if raw and raw.get('title'):
            raw_grants.append(raw)
    
    logger.info(f"Successfully scraped {len(raw_grants)} calls")
    
    # Normalize
    logger.info("Normalizing grants...")
    grants = []
    for raw in raw_grants:
        try:
            grant = normalize_eureka_grant(raw)
            grants.append(grant)
        except Exception as e:
            logger.error(f"Error normalizing {raw.get('url')}: {e}")
    
    logger.info(f"Normalized {len(grants)} grants")
    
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
    
    return grants


def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
    )
    
    parser = argparse.ArgumentParser(description='Eureka Network Scraper')
    parser.add_argument('--limit', type=int, help='Limit number of grants')
    parser.add_argument('--dry-run', action='store_true', help='Don\'t save to database')
    parser.add_argument('--output', type=str, default='data', help='Output directory')
    args = parser.parse_args()
    
    run_pipeline(limit=args.limit, dry_run=args.dry_run, output_dir=args.output)


if __name__ == '__main__':
    main()
