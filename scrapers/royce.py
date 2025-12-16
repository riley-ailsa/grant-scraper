#!/usr/bin/env python3
"""
Henry Royce Institute Scraper - Production Ready

Scrapes funding opportunities from the Henry Royce Institute.
Handles Access Schemes, Industrial Collaboration Programme, and periodic calls.

Usage:
    python royce.py                    # Full pipeline
    python royce.py --limit 5          # Test with 5 grants
    python royce.py --dry-run          # Scrape but don't save
"""

import re
import argparse
import logging
import json
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Set
from urllib.parse import urljoin, urlparse
from pathlib import Path

from bs4 import BeautifulSoup

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from scrapers.base import BaseScraper

logger = logging.getLogger(__name__)


# Date patterns for UK formats
DATE_PATTERNS = [
    # "16 February 2026", "16th February 2026"
    r'(\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})',
    # "February 16, 2026"
    r'((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})',
    # "16/02/2026", "16-02-2026"
    r'(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{4})',
]

# Money patterns (primarily GBP for Royce)
# Order matters - check millions/k BEFORE bare amounts
MONEY_PATTERNS = [
    # Millions: £4 million, £18.8 Million, £60 million
    (r'£\s*([\d,]+(?:\.\d{1,2})?)\s*(?:m(?:illion)?|M(?:illion)?)\b', 1_000_000),
    # Thousands: £50k, £100K
    (r'£\s*([\d,]+(?:\.\d{1,2})?)\s*(?:k|K)\b', 1000),
    # Bare amounts: £50,000, £130,000
    (r'£\s*([\d,]+(?:\.\d{1,2})?)\b', 1),
]


def extract_dates(text: str) -> List[str]:
    """Extract all dates from text."""
    dates = []
    for pattern in DATE_PATTERNS:
        matches = re.findall(pattern, text, re.IGNORECASE)
        dates.extend(matches)
    return dates


def extract_money(text: str) -> List[Dict[str, Any]]:
    """Extract monetary amounts from text."""
    amounts = []
    seen_positions = set()  # Track positions to avoid duplicates

    for pattern, multiplier in MONEY_PATTERNS:
        for match in re.finditer(pattern, text):
            # Skip if this position was already captured by a more specific pattern
            start_pos = match.start()
            if any(abs(start_pos - pos) < 5 for pos in seen_positions):
                continue

            try:
                value = float(match.group(1).replace(',', ''))
                final_value = int(value * multiplier)

                # Skip very small amounts (likely part of larger numbers)
                if final_value < 100:
                    continue

                # Skip small bare amounts (< £1000) that appear near "million"
                # These are likely partial matches of "£4 million" -> "£4"
                if multiplier == 1 and final_value < 1000:
                    # Check if "million" appears within 20 chars after this match
                    context_after = text[match.end():match.end()+20].lower()
                    if 'million' in context_after or 'm ' in context_after:
                        continue

                amounts.append({
                    'value': final_value,
                    'raw': match.group(0),
                    'currency': 'GBP',
                })
                seen_positions.add(start_pos)
            except (ValueError, IndexError):
                pass

    return amounts


def extract_emails(text: str) -> List[str]:
    """Extract email addresses from text."""
    pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
    return list(set(re.findall(pattern, text)))


class RoyceScraper(BaseScraper):
    """
    Scraper for Henry Royce Institute funding opportunities.
    
    Handles multiple funding types:
    - Access Schemes (SME + Academic)
    - Industrial Collaboration Programme (ICP rounds)
    - Periodic funding calls
    """
    
    SOURCE_NAME = "royce"
    BASE_URL = "https://www.royce.ac.uk"
    REQUEST_DELAY = 1.5  # Be polite to their server
    
    # Known funding page patterns
    FUNDING_LISTING_URL = f"{BASE_URL}/funding/"
    ACCESS_SCHEMES_URL = f"{BASE_URL}/access-schemes/"
    ICP_URL = f"{BASE_URL}/industrial-collaboration-programme/"
    
    # URLs to always include (access schemes are ongoing)
    ALWAYS_INCLUDE = [
        f"{BASE_URL}/access-schemes/",
        f"{BASE_URL}/industrial-collaboration-programme/",
    ]
    
    # URL patterns to skip (not funding opportunities)
    SKIP_PATTERNS = [
        '/equipment-and-facilities/',
        '/news/',
        '/events/',
        '/about/',
        '/research/',
        '/our-people/',
        '/partners/',
        '/contact/',
        '/training/',
        '/services/',
        '/outreach/',
        '/terms-conditions',
        '/technology-platforms/',
        '/icp-resources',  # Resources page, not a funding call itself
    ]
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._discovered_urls: Set[str] = set()

    def _should_skip_url(self, url: str) -> bool:
        """Check if URL should be skipped."""
        url_lower = url.lower()
        for pattern in self.SKIP_PATTERNS:
            if pattern in url_lower:
                return True
        return False

    def _is_funding_url(self, url: str) -> bool:
        """Check if URL is likely a funding opportunity."""
        url_lower = url.lower()

        # Must be on royce.ac.uk
        if 'royce.ac.uk' not in url_lower:
            return False

        # Skip document files (PDFs, Word docs, Excel) - these aren't HTML pages
        if any(url_lower.endswith(ext) for ext in ['.pdf', '.docx', '.doc', '.xlsx', '.xls']):
            return False

        # Check for funding-related paths (no trailing slashes - URLs are normalized)
        funding_indicators = [
            '/funding',
            '/access-schemes',
            '/industrial-collaboration-programme',
            '/icp',
            'proof-of-market',
            'rapid-access',
            'analysis-for-innovators',
        ]

        for indicator in funding_indicators:
            if indicator in url_lower:
                return True

        return False

    def discover_urls(self) -> List[str]:
        """
        Discover all funding opportunity URLs.
        
        Crawls:
        - Main funding page
        - Access schemes page
        - ICP main page and rounds
        - Any linked funding sub-pages
        """
        discovered = set()
        to_visit = [
            self.FUNDING_LISTING_URL,
            self.ACCESS_SCHEMES_URL,
            self.ICP_URL,
        ]
        visited = set()
        
        while to_visit:
            url = to_visit.pop(0)
            
            # Normalize URL (remove trailing slash for comparison)
            url_normalized = url.rstrip('/')
            if url_normalized in visited:
                continue
            visited.add(url_normalized)
            
            logger.info(f"Discovering from: {url}")
            response = self.get(url)
            if not response:
                continue
                
            soup = BeautifulSoup(response.text, 'lxml')
            
            # Find all links
            for a in soup.find_all('a', href=True):
                href = a['href']
                
                # Build full URL
                if href.startswith('/'):
                    full_url = urljoin(self.BASE_URL, href)
                elif href.startswith('http'):
                    full_url = href
                else:
                    full_url = urljoin(url, href)
                
                # Normalize URL - remove fragments, query strings, then trailing slash
                if '#' in full_url:
                    full_url = full_url.split('#')[0]
                if '?' in full_url:
                    full_url = full_url.split('?')[0]
                full_url = full_url.rstrip('/')
                
                # Skip non-funding URLs
                if self._should_skip_url(full_url):
                    continue
                    
                # Check if it's a funding URL worth visiting
                if self._is_funding_url(full_url):
                    discovered.add(full_url)
                    
                    # Add ICP sub-pages to crawl queue (icp5, icp6, metamaterials-icp, etc)
                    full_url_normalized = full_url.rstrip('/')
                    if full_url_normalized not in visited:
                        if '/industrial-collaboration-programme/' in full_url.lower():
                            to_visit.append(full_url)
        
        # Add always-include URLs (normalized)
        for url in self.ALWAYS_INCLUDE:
            discovered.add(url.rstrip('/'))
        
        # Remove duplicates and sort
        urls = sorted(discovered)
        logger.info(f"Discovered {len(urls)} funding URLs")
        
        return urls

    def scrape_page(self, url: str) -> Optional[Dict[str, Any]]:
        """
        Scrape a single funding opportunity page.
        
        Extracts:
        - Title and summary
        - Eligibility criteria
        - Funding amounts
        - Dates and deadlines
        - Application process
        - Contact information
        - Supporting documents
        """
        logger.info(f"Scraping: {url}")
        
        response = self.get(url)
        if not response:
            return None
            
        soup = BeautifulSoup(response.text, 'lxml')
        
        # Remove navigation, footer, cookie banners
        for elem in soup.select('nav, footer, .cookie-banner, .gdpr-cookie-compliance, header'):
            elem.decompose()
        
        raw = {
            'url': url,
            'source': 'royce',
            'scraped_at': datetime.now(timezone.utc).isoformat(),
        }
        
        # Extract title
        title = self._extract_title(soup)
        if not title:
            logger.warning(f"No title found for {url}")
            return None
        raw['title'] = title
        
        # Extract meta description
        meta_desc = soup.find('meta', attrs={'name': 'description'})
        if meta_desc and meta_desc.get('content'):
            raw['meta_description'] = meta_desc['content']
        
        # Get main content area
        main_content = soup.select_one('main, .content, article, .page-content')
        if not main_content:
            main_content = soup.find('body')
        
        # Extract full text for analysis
        full_text = main_content.get_text(separator='\n', strip=True) if main_content else ''
        raw['full_text'] = full_text[:10000]  # Limit for storage
        
        # Extract sections by heading
        raw['sections'] = self._extract_sections(main_content, full_text)
        
        # Extract dates
        raw['dates'] = self._extract_date_info(full_text, soup)
        
        # Extract funding info
        raw['funding'] = self._extract_funding_info(full_text)
        
        # Extract eligibility
        raw['eligibility'] = self._extract_eligibility(full_text, raw['sections'])
        
        # Extract contacts
        raw['contacts'] = {
            'emails': extract_emails(full_text),
        }
        
        # Extract documents (PDFs, downloads)
        raw['documents'] = self._extract_documents(main_content, url)
        
        # Extract apply URL
        raw['apply_url'] = self._extract_apply_url(soup, url)
        
        # Determine opportunity type
        raw['opportunity_type'] = self._determine_opportunity_type(url, title)
        
        # Check if currently open
        raw['is_open'] = self._determine_if_open(full_text, raw['dates'], url=url, title=title)

        return raw

    def _extract_title(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract page title."""
        # Try h1 first
        h1 = soup.find('h1')
        if h1:
            return h1.get_text(strip=True)
        
        # Fall back to title tag
        title = soup.find('title')
        if title:
            text = title.get_text(strip=True)
            # Remove site name suffix
            text = text.replace(' - Henry Royce Institute', '')
            return text
        
        return None

    def _extract_sections(self, content, full_text: str) -> Dict[str, str]:
        """Extract content sections by heading."""
        sections = {
            'summary': '',
            'eligibility': '',
            'scope': '',
            'funding': '',
            'how_to_apply': '',
            'assessment': '',
            'timeline': '',
        }
        
        if not content:
            return sections
        
        # Section keyword mapping
        section_keywords = {
            'summary': ['overview', 'about', 'introduction', 'summary'],
            'eligibility': ['eligibility', 'who can apply', 'eligible', 'criteria'],
            'scope': ['scope', 'scope areas', 'themes', 'what we fund', 'focus areas'],
            'funding': ['funding', 'costs', 'budget', 'grant', 'award'],
            'how_to_apply': ['how to apply', 'application', 'apply', 'submit'],
            'assessment': ['assessment', 'evaluation', 'review', 'how we assess'],
            'timeline': ['timeline', 'key dates', 'deadlines', 'schedule'],
        }
        
        # Find all headings and their content
        for heading in content.find_all(['h2', 'h3', 'h4']):
            heading_text = heading.get_text(strip=True).lower()
            
            # Get content until next heading
            content_parts = []
            for sibling in heading.find_next_siblings():
                if sibling.name in ['h2', 'h3', 'h4']:
                    break
                text = sibling.get_text(strip=True)
                if text:
                    content_parts.append(text)
            
            section_text = '\n'.join(content_parts)
            
            # Match to section
            for section_name, keywords in section_keywords.items():
                for keyword in keywords:
                    if keyword in heading_text:
                        if not sections[section_name] or len(section_text) > len(sections[section_name]):
                            sections[section_name] = section_text[:3000]
                        break
        
        # If no summary found, use first paragraph
        if not sections['summary']:
            first_p = content.find('p')
            if first_p:
                sections['summary'] = first_p.get_text(strip=True)[:1000]
        
        return sections

    def _extract_date_info(self, text: str, soup) -> Dict[str, Any]:
        """Extract date information."""
        dates_info = {
            'opens': None,
            'closes': None,
            'decision_date': None,
            'project_start': None,
            'project_end': None,
            'all_dates': [],
            'raw_dates': [],
        }
        
        # Extract all dates
        all_dates = extract_dates(text)
        dates_info['raw_dates'] = all_dates[:20]
        
        # Look for specific date patterns - prioritize OPEN calls
        text_lower = text.lower()
        
        # Opening date - look for current/active opening
        opens_patterns = [
            r'(?:applications?\s+)?(?:are\s+)?open\s+(?:from|between)\s+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            r'open(?:s|ing)?[:\s]+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            r'applications?\s+open[:\s]+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
        ]
        for pattern in opens_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                dates_info['opens'] = match.group(1)
                break
        
        # Closing date - prioritize future/active deadlines over past ones
        # First look for explicit deadline patterns
        closes_patterns = [
            # "close at 5pm on 16 February 2026" or "will close at"
            r'(?:will\s+)?close(?:s)?\s+(?:at\s+\d+(?:pm|am)\s+)?on\s+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            # "applications close 16 February 2026"
            r'applications?\s+close[:\s]+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            # "deadline: 16 February 2026" or "deadline is"
            r'deadline(?:\s+is)?[:\s]+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            # "submit by 16 February 2026"  
            r'submit(?:\s+applications?)?\s+by[:\s]+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            # "between X and 16 February 2026"
            r'between\s+\d{1,2}\s+\w+\s+\d{4}\s+and\s+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
        ]
        
        for pattern in closes_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                dates_info['closes'] = match.group(1)
                break
        
        # AVOID picking up "closed on X" for past rounds
        # Only use this pattern if we haven't found a closing date yet
        if not dates_info['closes']:
            # Check for closing soon/upcoming patterns but NOT "closed on" (past)
            upcoming_close_patterns = [
                r'closing[:\s]+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            ]
            for pattern in upcoming_close_patterns:
                match = re.search(pattern, text, re.IGNORECASE)
                if match:
                    dates_info['closes'] = match.group(1)
                    break
        
        # Project dates
        project_patterns = [
            r'projects?\s+(?:must\s+)?start[^\d]*(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            r'start(?:\s+date)?[:\s]+(\d{1,2}\s+\w+\s+\d{4})',
        ]
        for pattern in project_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                dates_info['project_start'] = match.group(1)
                break
        
        end_patterns = [
            r'projects?\s+(?:must\s+)?(?:finish|end)[^\d]*(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            r'(?:finish|end)(?:\s+date)?[:\s]+(\d{1,2}\s+\w+\s+\d{4})',
        ]
        for pattern in end_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                dates_info['project_end'] = match.group(1)
                break
        
        return dates_info

    def _extract_funding_info(self, text: str) -> Dict[str, Any]:
        """Extract funding amount information."""
        funding = {
            'total_pot': None,
            'per_project_min': None,
            'per_project_max': None,
            'currency': 'GBP',
            'amounts': [],
        }
        
        # Extract all money mentions
        amounts = extract_money(text)
        funding['amounts'] = amounts
        
        if not amounts:
            return funding
        
        # Try to identify specific amounts
        text_lower = text.lower()
        
        # Total pot
        pot_patterns = [
            r'(?:up\s+to|total(?:ling)?|award(?:ing)?)\s+£([\d,]+(?:\.\d{2})?)\s*(?:m|million)',
            r'£([\d,]+(?:\.\d{2})?)\s*(?:m|million)\s+(?:in\s+)?(?:funding|grant)',
            r'award\s+up\s+to\s+£([\d,]+)',
        ]
        for pattern in pot_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                try:
                    value = match.group(1).replace(',', '')
                    if 'million' in match.group(0).lower() or 'm' in match.group(0).lower():
                        funding['total_pot'] = int(float(value) * 1_000_000)
                    else:
                        funding['total_pot'] = int(float(value))
                except:
                    pass
                break
        
        # Per-project amounts
        project_patterns = [
            r'(?:between|from)\s+£([\d,]+)\s+(?:and|to|-)\s+£([\d,]+)',
            r'£([\d,]+)\s+to\s+£([\d,]+)',
            r'up\s+to\s+(?:total\s+project\s+costs\s+of\s+)?£([\d,]+)',
            r'maximum\s+(?:of\s+)?£([\d,]+)',
        ]

        for pattern in project_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                groups = match.groups()
                try:
                    if len(groups) == 2:
                        min_val = int(groups[0].replace(',', ''))
                        max_val = int(groups[1].replace(',', ''))
                        # Skip unreasonably small amounts (likely parsing errors)
                        if min_val >= 1000 and max_val >= 1000:
                            funding['per_project_min'] = min_val
                            funding['per_project_max'] = max_val
                    else:
                        max_val = int(groups[0].replace(',', ''))
                        # Skip unreasonably small amounts (likely parsing errors)
                        if max_val >= 1000:
                            funding['per_project_max'] = max_val
                except:
                    pass
                break

        return funding

    def _extract_eligibility(self, text: str, sections: Dict) -> Dict[str, Any]:
        """Extract eligibility information."""
        eligibility = {
            'who_can_apply': [],
            'geographic_scope': 'UK',
            'organisation_types': [],
            'requirements': [],
        }
        
        # Use eligibility section if available
        elig_text = sections.get('eligibility', '') or text[:3000]
        
        # Organisation types
        org_patterns = [
            (r'UK[- ]?(?:based\s+)?(?:SMEs?|small\s+(?:and\s+medium\s+)?enterprises?)', 'UK SMEs'),
            (r'(?:spin[- ]?outs?|start[- ]?ups?)', 'Spin-outs and Start-ups'),
            (r'(?:universit(?:y|ies)|HEI)', 'Universities/HEIs'),
            (r'(?:research\s+(?:and\s+)?technology\s+organi[sz]ations?|RTOs?)', 'RTOs'),
            (r'(?:compan(?:y|ies)|business(?:es)?)', 'Companies'),
            (r'(?:charit(?:y|ies)|not[- ]?for[- ]?profit)', 'Charities/Not-for-profit'),
            (r'(?:doctoral|PhD|research\s+)?students?', 'Students'),
            (r'(?:researchers?|academics?)', 'Researchers/Academics'),
        ]
        
        for pattern, org_type in org_patterns:
            if re.search(pattern, elig_text, re.IGNORECASE):
                if org_type not in eligibility['organisation_types']:
                    eligibility['organisation_types'].append(org_type)
        
        # Geographic scope
        if 'uk' in elig_text.lower():
            eligibility['geographic_scope'] = 'UK'
        if 'international' in elig_text.lower():
            eligibility['geographic_scope'] = 'UK + International'
        
        # Requirements (bullet points)
        must_patterns = [
            r'(?:must|should|need\s+to)[:\s]+([^.]+)',
            r'to\s+be\s+eligible[^:]*:\s*([^.]+)',
        ]
        for pattern in must_patterns:
            matches = re.findall(pattern, elig_text, re.IGNORECASE)
            for match in matches[:10]:
                req = match.strip()
                if len(req) > 15 and len(req) < 300:
                    eligibility['requirements'].append(req)
        
        return eligibility

    def _extract_documents(self, content, base_url: str) -> List[Dict[str, str]]:
        """Extract links to supporting documents."""
        documents = []
        
        if not content:
            return documents
        
        seen_urls = set()
        
        for a in content.find_all('a', href=True):
            href = a['href']
            title = a.get_text(strip=True)
            
            # Skip empty titles
            if not title or len(title) < 3:
                continue
            
            # Build full URL
            if href.startswith('/'):
                full_url = urljoin(self.BASE_URL, href)
            elif href.startswith('http'):
                full_url = href
            else:
                full_url = urljoin(base_url, href)
            
            # Skip duplicates
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)
            
            # Identify document type
            href_lower = href.lower()
            if href_lower.endswith('.pdf'):
                doc_type = 'PDF'
            elif href_lower.endswith(('.xlsx', '.xls')):
                doc_type = 'Excel'
            elif href_lower.endswith(('.docx', '.doc')):
                doc_type = 'Word'
            elif 'guidance' in title.lower() or 'guidance' in href_lower:
                doc_type = 'Guidance'
            else:
                continue  # Skip non-document links
            
            documents.append({
                'title': title[:200],
                'url': full_url,
                'type': doc_type,
            })
        
        return documents[:20]  # Limit

    def _extract_apply_url(self, soup: BeautifulSoup, page_url: str) -> Optional[str]:
        """Extract application URL."""
        # Look for apply buttons/links
        apply_patterns = [
            'apply now',
            'start your application',
            'apply online',
            'apply to',
            'apply for',
            'submit application',
        ]
        
        for a in soup.find_all('a', href=True):
            text = a.get_text(strip=True).lower()
            for pattern in apply_patterns:
                if pattern in text:
                    href = a['href']
                    if href.startswith('http'):
                        return href
                    elif href.startswith('/'):
                        return urljoin(self.BASE_URL, href)
        
        # Check for forms.office.com links (Microsoft Forms)
        for a in soup.find_all('a', href=True):
            if 'forms.office.com' in a['href'] or 'flexigrant' in a['href']:
                return a['href']
        
        return None

    def _determine_opportunity_type(self, url: str, title: str) -> str:
        """Determine the type of funding opportunity."""
        url_lower = url.lower()
        title_lower = title.lower() if title else ''
        
        if 'access-scheme' in url_lower or 'access scheme' in title_lower:
            if 'sme' in url_lower or 'sme' in title_lower:
                return 'SME Equipment Access'
            elif 'student' in title_lower or 'researcher' in title_lower:
                return 'Academic Equipment Access'
            return 'Equipment Access Scheme'
        
        if 'icp' in url_lower or 'industrial-collaboration' in url_lower:
            return 'Industrial Collaboration Programme'
        
        if 'proof-of-market' in url_lower:
            return 'Proof of Market'
        
        if 'rapid-access' in url_lower:
            return 'Rapid Access Scheme'
        
        return 'Funding Call'

    def _determine_if_open(self, text: str, dates: Dict, url: str = '', title: str = '') -> bool:
        """Determine if the opportunity is currently open."""
        from datetime import datetime

        text_lower = text.lower()
        url_lower = url.lower()
        title_lower = title.lower() if title else ''

        # Helper to parse a date string
        def parse_date(date_str: str) -> Optional[datetime]:
            if not date_str:
                return None
            clean = re.sub(r'(\d)(st|nd|rd|th)', r'\1', date_str)
            for fmt in ['%d %B %Y', '%d %b %Y', '%B %d, %Y']:
                try:
                    return datetime.strptime(clean, fmt)
                except ValueError:
                    continue
            return None

        # Check if THIS specific page/call is closed based on URL + text context
        # This handles pages that mention both closed rounds AND open rounds (like ICP6)

        # ICP5 specific check
        if '/icp5' in url_lower or 'round 5' in title_lower:
            if 'round 5' in text_lower and 'closed' in text_lower:
                return False

        # Metamaterials ICP specific check
        if '/metamaterials' in url_lower or 'metamaterials' in title_lower:
            if 'metamaterials' in text_lower and 'closed' in text_lower:
                return False

        # ICP4 and older rounds
        if '/icp4' in url_lower or 'round 4' in title_lower:
            if 'round 4' in text_lower and 'closed' in text_lower:
                return False

        # Generic "Applications to X closed on [date]" - check if date is past
        closed_on_patterns = [
            r'applications?\s+(?:to\s+)?(?:this\s+)?(?:round|call|scheme|programme)?\s*closed\s+(?:on\s+)?(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
            r'closed\s+on\s+(\d{1,2}(?:st|nd|rd|th)?\s+\w+\s+\d{4})',
        ]
        for pattern in closed_on_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                closed_date = parse_date(match.group(1))
                if closed_date and closed_date < datetime.now():
                    # Only return False if this seems to be about THIS call, not a past round mentioned
                    # Check if the closed text appears near the beginning (main description)
                    match_pos = match.start()
                    if match_pos < 2000:  # Early in the page = about this call
                        return False

        # Strong CLOSED indicators (this specific call is closed)
        closed_indicators = [
            'applications have closed',
            'applications are now closed',
            'this call is closed',
            'this call has closed',
            'this scheme is closed',
            'this round is closed',
            'this round has closed',
            'no longer accepting applications',
            'deadline has passed',
        ]

        for indicator in closed_indicators:
            if indicator in text_lower:
                return False

        # Strong OPEN indicators (current/active calls)
        open_indicators = [
            'applications are now open',
            'applications are open',
            'applications to icp round 6 are now open',  # Specific to current round
            'call is open',
            'now accepting applications',
            'continuously available',
            'apply now',
            'applications open between',
        ]

        for indicator in open_indicators:
            if indicator in text_lower:
                return True

        # Rolling/ongoing schemes
        if 'rolling' in text_lower and 'application' in text_lower:
            return True
        if 'ongoing' in text_lower or 'continuous' in text_lower:
            return True

        # If we have a closing date, check if it's in the future or past
        if dates.get('closes'):
            close_date = parse_date(dates['closes'])
            if close_date:
                if close_date > datetime.now():
                    return True
                else:
                    return False

        # Default: assume open if we can't determine (for access schemes etc)
        return True


def run_pipeline(
    limit: int = None,
    dry_run: bool = False,
    save_json: bool = True,
) -> List[Dict[str, Any]]:
    """Run the Henry Royce Institute scraping pipeline."""
    from ailsa_shared import MongoDBClient
    from ailsa_shared.normalizers.royce_normalizer import normalize_royce_grant
    
    logger.info("=" * 60)
    logger.info("Henry Royce Institute Scraper - Production Pipeline")
    logger.info("=" * 60)
    
    scraper = RoyceScraper()
    
    # Discover URLs
    urls = scraper.discover_urls()
    if limit:
        urls = urls[:limit]
    
    logger.info(f"Scraping {len(urls)} URLs...")
    
    # Scrape pages
    raw_grants = []
    for url in urls:
        raw = scraper.scrape_page(url)
        if raw and raw.get('title'):
            raw_grants.append(raw)
        else:
            logger.warning(f"Failed to scrape: {url}")
    
    logger.info(f"Successfully scraped {len(raw_grants)} opportunities")
    
    # Normalize
    logger.info("Normalizing grants...")
    normalized = []
    for raw in raw_grants:
        try:
            grant = normalize_royce_grant(raw)
            normalized.append(grant)
        except Exception as e:
            logger.error(f"Failed to normalize {raw.get('title', 'unknown')}: {e}")
    
    logger.info(f"Normalized {len(normalized)} grants")
    
    # Save to JSON for debugging
    if save_json:
        output_path = Path(__file__).parent.parent / "data" / "royce_grants.json"
        output_path.parent.mkdir(exist_ok=True)
        
        with open(output_path, 'w') as f:
            json.dump(raw_grants, f, indent=2, default=str)
        logger.info(f"Saved raw data to {output_path}")
        
        with open(output_path.with_name('royce_grants_normalized.json'), 'w') as f:
            json.dump([g.to_dict() for g in normalized], f, indent=2, default=str)
    
    # Save to database
    if not dry_run and normalized:
        logger.info("Saving to MongoDB...")
        db = MongoDBClient()
        saved = db.upsert_grants(normalized)
        logger.info(f"Saved {saved} grants to database")
    elif dry_run:
        logger.info("DRY RUN - not saving to database")
        for g in normalized[:10]:
            logger.info(f"  {g.grant_id}: {g.title[:60]}...")
            logger.info(f"    Status: {g.status.value}, Type: {g.programme.name}")
            if g.sections.dates.closes_at:
                logger.info(f"    Closes: {g.sections.dates.closes_at}")
            if g.sections.funding.total_pot_gbp:
                logger.info(f"    Funding: £{g.sections.funding.total_pot_gbp:,}")
    
    return normalized


def main():
    parser = argparse.ArgumentParser(description='Henry Royce Institute Scraper')
    parser.add_argument('--limit', type=int, help='Limit number of grants')
    parser.add_argument('--dry-run', action='store_true', help='Do not save to database')
    parser.add_argument('--discover-only', action='store_true', help='Only discover URLs, do not scrape')
    args = parser.parse_args()
    
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    
    if args.discover_only:
        scraper = RoyceScraper()
        urls = scraper.discover_urls()
        print(f"\nDiscovered {len(urls)} URLs:")
        for url in urls:
            print(f"  {url}")
        return
    
    grants = run_pipeline(
        limit=args.limit,
        dry_run=args.dry_run,
    )
    
    logger.info(f"Pipeline complete: {len(grants)} grants")


if __name__ == "__main__":
    main()
