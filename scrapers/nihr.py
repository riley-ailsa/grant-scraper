#!/usr/bin/env python3
"""
NIHR Scraper - Production Ready

Scrapes funding opportunities from the National Institute for Health and Care Research.

Usage:
    python nihr.py                    # Full pipeline
    python nihr.py --limit 5          # Test with 5 grants
    python nihr.py --dry-run          # Scrape but don't save
"""

import re
import argparse
import logging
import json
import requests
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
from ailsa_shared.normalizers.nihr import normalize_nihr_grant

logger = logging.getLogger(__name__)


class NIHRScraper(BaseScraper):
    """Scraper for NIHR funding opportunities."""
    
    SOURCE_NAME = "nihr"
    BASE_URL = "https://www.nihr.ac.uk"
    FUNDING_URL = "https://www.nihr.ac.uk/funding-opportunities"
    REQUEST_DELAY = 0.5
    
    # Windows UA works better with NIHR Cloudfront
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
    }
    
    def _direct_get(self, url: str):
        """Direct request without session - works better with CloudFront."""
        self._rate_limit()  # Use inherited rate limiting
        try:
            resp = requests.get(url, headers=self.HEADERS, timeout=30)
            resp.raise_for_status()
            return resp
        except Exception as e:
            logger.warning(f"GET failed for {url}: {e}")
            return None

    def _extract_nihr_overview(self, soup: BeautifulSoup) -> str:
        """Extract overview content specifically for NIHR page structure.
        
        NIHR pages have: Overview h2 -> metadata ul -> buttons div -> CONTENT divs
        We want the content divs that have substantial text.
        """
        # Find Overview heading
        overview_h2 = None
        for h in soup.find_all(['h2', 'h3']):
            if h.get_text(strip=True).lower() == 'overview':
                overview_h2 = h
                break
        
        if not overview_h2:
            return ''
        
        content_parts = []
        skip_phrases = [
            'ready to apply', 'apply now', 'opportunity status', 
            'opening date', 'closing date', 'reference id',
            'next section', 'previous section', 'key dates'
        ]
        
        for sib in overview_h2.next_siblings:
            # Stop at next major heading
            if hasattr(sib, 'name') and sib.name in ['h2', 'h3']:
                break
            
            if hasattr(sib, 'name') and sib.name == 'div':
                text = sib.get_text(' ', strip=True)
                text_lower = text.lower()
                
                # Skip metadata/button divs
                if any(skip in text_lower for skip in skip_phrases):
                    continue
                
                # Keep divs with substantial content
                if len(text) > 100:
                    content_parts.append(text)
        
        return '\n\n'.join(content_parts)

    def discover_urls(self) -> List[str]:
        """Discover all NIHR funding opportunity URLs from the main listing page."""
        logger.info("Discovering NIHR funding opportunities...")
        
        urls = set()
        url = self.FUNDING_URL
        visited = set()
        
        while url and url not in visited:
            visited.add(url)
            logger.info(f"Fetching {url}...")
            
            response = self._direct_get(url)
            if not response or response.status_code != 200:
                break
            
            soup = BeautifulSoup(response.text, 'lxml')
            
            # Find funding opportunity links - match /funding/<slug>/<digits>
            page_urls = set()
            for link in soup.select('a[href]'):
                href = link.get('href', '')
                # Match pattern like /funding/some-slug/123456
                if re.match(r'^/funding/[^/]+/\d+/?$', href):
                    full_url = urljoin(self.BASE_URL, href)
                    page_urls.add(full_url)
            
            new_urls = page_urls - urls
            if new_urls:
                urls.update(page_urls)
                logger.info(f"Found {len(new_urls)} new opportunities (total: {len(urls)})")
            
            # Find "Next page" pagination link
            next_url = None
            for a in soup.find_all('a', href=True):
                text = a.get_text(' ', strip=True)
                if 'Next page' in text:
                    href = a['href']
                    # Handle relative URLs properly
                    if href.startswith('?'):
                        next_url = f"{self.FUNDING_URL}{href}"
                    else:
                        next_url = urljoin(self.FUNDING_URL, href)
                    break
            
            url = next_url
        
        # Also try the fundingawards portal
        logger.info("Checking NIHR Funding Awards portal...")
        try:
            awards_url = "https://fundingawards.nihr.ac.uk/search?search=&docType=opportunity"
            response = self._direct_get(awards_url)
            if response and response.status_code == 200:
                soup = BeautifulSoup(response.text, 'lxml')
                for link in soup.select('a[href*="/opportunity/"], a[href*="/award/"]'):
                    href = link.get('href', '')
                    if href:
                        full_url = urljoin("https://fundingawards.nihr.ac.uk", href)
                        urls.add(full_url)
                logger.info(f"Found {len(urls)} total after awards portal")
        except Exception as e:
            logger.warning(f"Error checking awards portal: {e}")
        
        logger.info(f"Discovered {len(urls)} funding opportunity URLs")
        return list(urls)

    def scrape_page(self, url: str) -> Optional[Dict[str, Any]]:
        """Scrape a single NIHR funding opportunity page."""
        response = self._direct_get(url)
        if not response:
            return None
        
        soup = BeautifulSoup(response.text, 'lxml')
        
        raw = {
            'url': url,
            'scraped_at': datetime.now(timezone.utc),
        }
        
        # Title
        title_elem = soup.select_one('h1, .page-title, .opportunity-title, [class*="title"]')
        raw['title'] = title_elem.get_text(strip=True) if title_elem else ''
        
        if not raw['title']:
            return None
        
        # Reference ID
        raw['reference_id'] = self._extract_reference_id(url, soup)
        
        # Programme name
        programme_elem = soup.select_one('.programme-name, [class*="programme"], .funding-stream')
        if programme_elem:
            raw['programme_name'] = programme_elem.get_text(strip=True)
        else:
            raw['programme_name'] = self._extract_programme_from_url(url)
        
        # Status
        status_elem = soup.select_one('.status, [class*="status"], .opportunity-status')
        if status_elem:
            raw['status'] = status_elem.get_text(strip=True)
        
        # Type
        type_elem = soup.select_one('.type, [class*="type"], .opportunity-type')
        if type_elem:
            raw['type'] = type_elem.get_text(strip=True)
        
        # Dates
        self._extract_dates(soup, raw)
        
        # Content sections
        self._extract_sections(soup, raw)
        
        # Supporting documents
        documents = []
        for link in soup.select('a[href$=".pdf"], a[href*=".pdf?"], a[href*="/document/"]'):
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
        
        return raw

    def _extract_reference_id(self, url: str, soup: BeautifulSoup) -> str:
        """Extract NIHR reference ID."""
        match = re.search(r'/(\d{5,})', url)
        if match:
            return match.group(1)
        
        ref_elem = soup.select_one('.reference, [class*="reference"], .ref-id')
        if ref_elem:
            ref_text = ref_elem.get_text(strip=True)
            match = re.search(r'(\d{5,}|\w+/\d+)', ref_text)
            if match:
                return match.group(1)
        
        return url.rstrip('/').split('/')[-1]

    def _extract_programme_from_url(self, url: str) -> str:
        """Extract programme name from URL."""
        url_lower = url.lower()
        
        programme_map = {
            'hsdr': 'Health and Social Care Delivery Research',
            'eme': 'Efficacy and Mechanism Evaluation',
            'hta': 'Health Technology Assessment',
            'phr': 'Public Health Research',
            'pgfar': 'Programme Grants for Applied Research',
            'rfpb': 'Research for Patient Benefit',
            'i4i': 'Invention for Innovation',
            'ghr': 'Global Health Research',
        }
        
        for abbrev, full_name in programme_map.items():
            if abbrev in url_lower:
                return full_name
        
        return 'NIHR'

    def _extract_dates(self, soup: BeautifulSoup, raw: Dict):
        """Extract dates from page."""
        raw['opening_date'] = None
        raw['closing_date'] = None

        # Method 1: NIHR-specific structure - div.label followed by div sibling
        for label_elem in soup.select('div.label, .meta-label, dt'):
            label = label_elem.get_text(strip=True).lower()
            # Look for next sibling that's a div, dd, span, or p
            value_elem = label_elem.find_next_sibling(['div', 'dd', 'span', 'p'])
            if value_elem:
                value = value_elem.get_text(strip=True)
                # Only accept if it looks like a date
                if value and re.search(r'\d{1,2}\s+\w+\s+\d{4}|\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4}', value):
                    if any(x in label for x in ['opening date', 'open', 'start', 'launch']):
                        if not raw['opening_date']:
                            raw['opening_date'] = value
                    elif any(x in label for x in ['closing date', 'close', 'deadline', 'end']):
                        if not raw['closing_date']:
                            raw['closing_date'] = value

        # Method 2: Date patterns in full page text as fallback
        if not raw['opening_date'] or not raw['closing_date']:
            text = soup.get_text()

            patterns = [
                (r'opening date[:\s]*(\d{1,2}\s+\w+\s+\d{4}(?:\s+at\s+[\d:]+\s*[ap]m)?)', 'opening_date'),
                (r'closing date[:\s]*(\d{1,2}\s+\w+\s+\d{4}(?:\s+at\s+[\d:]+\s*[ap]m)?)', 'closing_date'),
                (r'opens?[:\s]+(\d{1,2}\s+\w+\s+\d{4})', 'opening_date'),
                (r'closes?[:\s]+(\d{1,2}\s+\w+\s+\d{4})', 'closing_date'),
                (r'deadline[:\s]+(\d{1,2}\s+\w+\s+\d{4})', 'closing_date'),
            ]

            for pattern, field in patterns:
                if not raw.get(field):
                    match = re.search(pattern, text, re.IGNORECASE)
                    if match:
                        raw[field] = match.group(1)

    def _extract_sections(self, soup: BeautifulSoup, raw: Dict):
        """Extract content sections from page."""
        # Overview/summary - NIHR-specific extraction
        raw['overview_text'] = self._extract_nihr_overview(soup)
        raw['overview_html'] = ''
        
        # If NIHR-specific failed, try generic selectors
        if not raw.get('overview_text'):
            overview_selectors = [
                '.overview', '.summary', '.description',
                '#overview', '#summary', '.opportunity-summary',
                'article .content', '.page-content > div:first-child',
            ]
            raw['overview_text'] = self._extract_section_text(soup, overview_selectors)
            raw['overview_html'] = self._extract_section_html(soup, overview_selectors)
        
        # If still no overview, try by header
        if not raw.get('overview_text'):
            raw['overview_text'] = self._extract_section_by_header(
                soup, ['overview', 'summary', 'about this opportunity']
            )
        
        # Research specification (scope)
        spec_selectors = [
            '.research-specification', '#research-specification',
            '.scope', '#scope', '[class*="specification"]',
        ]
        raw['research_specification'] = self._extract_section_text(soup, spec_selectors)
        
        # Also try finding by header
        if not raw['research_specification']:
            raw['research_specification'] = self._extract_section_by_header(
                soup, ['research specification', 'scope', 'research questions']
            )
        
        # Eligibility
        elig_selectors = [
            '.eligibility', '#eligibility',
            '[class*="eligibility"]', '.who-can-apply',
        ]
        raw['eligibility_text'] = self._extract_section_text(soup, elig_selectors)
        
        if not raw['eligibility_text']:
            raw['eligibility_text'] = self._extract_section_by_header(
                soup, ['eligibility', 'who can apply', 'eligible']
            )
        
        # Application guidance
        guidance_selectors = [
            '.application-guidance', '#application-guidance',
            '.guidance', '[class*="guidance"]',
        ]
        raw['application_guidance'] = self._extract_section_text(soup, guidance_selectors)
        
        # Application process
        process_selectors = [
            '.application-process', '#how-to-apply',
            '.how-to-apply', '[class*="apply"]',
        ]
        raw['application_process'] = self._extract_section_text(soup, process_selectors)
        
        if not raw['application_process']:
            raw['application_process'] = self._extract_section_by_header(
                soup, ['how to apply', 'application process', 'submit']
            )
        
        # Funding
        funding_selectors = [
            '.funding', '#funding', '.funding-available',
            '[class*="funding"]', '.budget',
        ]
        raw['funding_text'] = self._extract_section_text(soup, funding_selectors)
        
        # Contact
        contact_selectors = [
            '.contact', '#contact', '.contact-us',
            '[class*="contact"]',
        ]
        raw['contact_text'] = self._extract_section_text(soup, contact_selectors)
        
        # Extract email
        for link in soup.select('a[href^="mailto:"]'):
            raw['contact_email'] = link['href'].replace('mailto:', '')
            break
        
        # Fallback: if no sections found, parse full page
        if not any([raw.get('overview_text'), raw.get('research_specification'), raw.get('eligibility_text')]):
            main_content = soup.select_one('main, article, .content, #content, .page-content')
            if main_content:
                full_text = main_content.get_text(separator='\n', strip=True)
                raw['overview_text'] = full_text[:2000]

    def _extract_section_text(self, soup: BeautifulSoup, selectors: List[str]) -> str:
        """Try multiple selectors to find section content."""
        for selector in selectors:
            try:
                elem = soup.select_one(selector)
                if elem:
                    text = elem.get_text(separator='\n', strip=True)
                    if len(text) > 30:
                        return text
            except Exception:
                continue
        return ''

    def _extract_section_html(self, soup: BeautifulSoup, selectors: List[str]) -> str:
        """Try multiple selectors to find section HTML."""
        for selector in selectors:
            try:
                elem = soup.select_one(selector)
                if elem:
                    return str(elem)
            except Exception:
                continue
        return ''

    def _extract_section_by_header(self, soup: BeautifulSoup, keywords: List[str]) -> str:
        """Extract section by finding header keywords."""
        for keyword in keywords:
            for header in soup.select('h2, h3, h4, .section-title'):
                if keyword.lower() in header.get_text().lower():
                    content_parts = []
                    sibling = header.find_next_sibling()
                    while sibling and sibling.name not in ['h2', 'h3', 'h4']:
                        if sibling.name in ['p', 'ul', 'ol', 'div']:
                            text = sibling.get_text(separator='\n', strip=True)
                            # Skip short metadata divs (buttons, status, etc.)
                            if len(text) > 50 and not any(skip in text.lower() for skip in [
                                'ready to apply', 'apply now', 'opportunity status', 
                                'opening date', 'closing date', 'next section', 'previous section'
                            ]):
                                content_parts.append(text)
                        sibling = sibling.find_next_sibling()
                    
                    if content_parts:
                        return '\n'.join(content_parts)
        return ''


def run_pipeline(limit: int = None, dry_run: bool = False, output_dir: str = None):
    """Run the full NIHR pipeline."""
    logger.info("=" * 60)
    logger.info("NIHR Scraper - Production Pipeline")
    logger.info("=" * 60)
    
    scraper = NIHRScraper()
    
    # Discover
    urls = scraper.discover_urls()
    if limit:
        urls = urls[:limit]
    
    if not urls:
        logger.warning("No URLs discovered")
        return
    
    # Scrape
    logger.info(f"Scraping {len(urls)} funding opportunities...")
    raw_grants = []
    for url in tqdm(urls, desc="Scraping"):
        raw = scraper.scrape_page(url)
        if raw and raw.get('title'):
            raw_grants.append(raw)
    
    logger.info(f"Successfully scraped {len(raw_grants)} grants")
    
    # Normalize
    logger.info("Normalizing grants...")
    grants = []
    for raw in raw_grants:
        try:
            grant = normalize_nihr_grant(raw)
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
    
    parser = argparse.ArgumentParser(description='NIHR Scraper')
    parser.add_argument('--limit', type=int, help='Limit number of grants')
    parser.add_argument('--dry-run', action='store_true', help='Don\'t save to database')
    parser.add_argument('--output', type=str, default='data', help='Output directory')
    args = parser.parse_args()
    
    run_pipeline(limit=args.limit, dry_run=args.dry_run, output_dir=args.output)


if __name__ == '__main__':
    main()
