#!/usr/bin/env python3
"""
Universal Grant Scraper - Production Ready

Scrapes ANY funding opportunity page using intelligent content extraction.
Works with charities, councils, foundations, trusts, and any other funder.

Features:
- Keyword-based section detection
- Pattern matching for dates, money, emails, phone numbers
- PDF link extraction
- Optional LLM-powered extraction for complex pages
- Falls back gracefully when sections aren't found

Usage:
    python universal.py https://example.org/funding/grant-2024
    python universal.py --urls urls.txt           # File with URLs, one per line
    python universal.py --url URL --use-llm       # Use LLM for extraction
    python universal.py --url URL --dry-run       # Don't save to database
"""

import re
import argparse
import logging
import json
import os
import io
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import urljoin, urlparse
from pathlib import Path

import requests
from bs4 import BeautifulSoup, Comment
from tqdm import tqdm

# PDF extraction (optional)
try:
    import pdfplumber
    PDF_AVAILABLE = True
except ImportError:
    PDF_AVAILABLE = False

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from scrapers.base import BaseScraper

logger = logging.getLogger(__name__)


# =============================================================================
# EXTRACTION PATTERNS
# =============================================================================

# Date patterns (covers most UK/EU/US formats)
DATE_PATTERNS = [
    # "31 December 2024", "31st December 2024"
    r'(\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})',
    # "December 31, 2024"
    r'((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})',
    # "31/12/2024", "31-12-2024", "31.12.2024"
    r'(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{4})',
    # "2024-12-31" (ISO)
    r'(\d{4}[\/\-\.]\d{1,2}[\/\-\.]\d{1,2})',
]

# Money patterns (GBP, EUR, USD)
MONEY_PATTERNS = [
    # £50,000 or £50000 or £50k or £50K
    (r'£\s*([\d,]+(?:\.\d{2})?)\s*(?:k|K)\b', 1000),
    (r'£\s*([\d,]+(?:\.\d{2})?)\s*(?:m|M|million)\b', 1_000_000),
    (r'£\s*([\d,]+(?:\.\d{2})?)\b', 1),
    # €50,000 or €50k
    (r'€\s*([\d,]+(?:\.\d{2})?)\s*(?:k|K)\b', 1000),
    (r'€\s*([\d,]+(?:\.\d{2})?)\s*(?:m|M|million)\b', 1_000_000),
    (r'€\s*([\d,]+(?:\.\d{2})?)\b', 1),
    # $50,000 or $50k
    (r'\$\s*([\d,]+(?:\.\d{2})?)\s*(?:k|K)\b', 1000),
    (r'\$\s*([\d,]+(?:\.\d{2})?)\s*(?:m|M|million)\b', 1_000_000),
    (r'\$\s*([\d,]+(?:\.\d{2})?)\b', 1),
]

# Keywords for section detection
SECTION_KEYWORDS = {
    'summary': [
        'about', 'overview', 'introduction', 'summary', 'description',
        'what is this', 'about this fund', 'about the grant', 'purpose',
    ],
    'eligibility': [
        'eligibility', 'who can apply', 'eligible', 'criteria',
        'applicants must', 'requirements', 'you must be', 'we fund',
        'we support', 'open to', 'available to',
    ],
    'scope': [
        'scope', 'what we fund', 'what we support', 'priorities',
        'themes', 'areas', 'objectives', 'focus', 'we are looking for',
        'projects should', 'activities', 'what you can apply for',
    ],
    'funding': [
        'funding', 'amount', 'budget', 'financial', 'grant size',
        'how much', 'award', 'value', 'total available', 'pot',
        'up to £', 'up to €', 'between £', 'grants of',
    ],
    'dates': [
        'deadline', 'closing date', 'opens', 'key dates', 'timeline',
        'when to apply', 'application window', 'submit by', 'due date',
    ],
    'how_to_apply': [
        'how to apply', 'application', 'apply now', 'apply online',
        'submit', 'application form', 'application process', 'to apply',
        'applying', 'next steps',
    ],
    'assessment': [
        'assessment', 'evaluation', 'criteria', 'how we assess',
        'scoring', 'decision', 'selection', 'judging', 'review process',
    ],
    'contacts': [
        'contact', 'email', 'phone', 'enquiries', 'questions',
        'get in touch', 'speak to', 'helpdesk', 'support',
    ],
}


class UniversalScraper(BaseScraper):
    """
    Universal scraper for any funding opportunity page.

    Uses intelligent content extraction to parse grant information
    from any website structure. Supports both HTML pages and PDF documents.
    """

    SOURCE_NAME = "universal"
    REQUEST_DELAY = 1.0

    def __init__(self, use_llm: bool = False, llm_model: str = "gpt-4o-mini", **kwargs):
        super().__init__(**kwargs)
        self.use_llm = use_llm
        self.llm_model = llm_model
        self._openai = None

    def _is_pdf_url(self, url: str) -> bool:
        """Check if URL points to a PDF file."""
        parsed = urlparse(url.lower())
        return parsed.path.endswith('.pdf')

    def _is_pdf_response(self, response) -> bool:
        """Check if response content is a PDF."""
        content_type = response.headers.get('Content-Type', '').lower()
        if 'application/pdf' in content_type:
            return True
        # Check magic bytes for PDF
        if hasattr(response, 'content') and response.content[:4] == b'%PDF':
            return True
        return False

    def _extract_pdf_text(self, content: bytes) -> str:
        """Extract text content from PDF bytes."""
        if not PDF_AVAILABLE:
            logger.warning("pdfplumber not installed. Run: pip install pdfplumber")
            return ""

        try:
            with pdfplumber.open(io.BytesIO(content)) as pdf:
                text_parts = []
                for page in pdf.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text_parts.append(page_text)
                return '\n\n'.join(text_parts)
        except Exception as e:
            logger.error(f"Failed to extract PDF text: {e}")
            return ""

    def _extract_pdf_title(self, content: bytes, full_text: str) -> str:
        """Extract title from PDF metadata or first lines."""
        if not PDF_AVAILABLE:
            return ""

        try:
            with pdfplumber.open(io.BytesIO(content)) as pdf:
                # Try PDF metadata first
                if pdf.metadata:
                    title = pdf.metadata.get('Title') or pdf.metadata.get('title')
                    if title and len(title.strip()) > 5:
                        return title.strip()
        except Exception:
            pass

        # Fall back to first significant line from text
        if full_text:
            lines = [l.strip() for l in full_text.split('\n') if l.strip()]
            for line in lines[:10]:
                # Skip short lines or lines that look like headers/footers
                if len(line) > 15 and len(line) < 200:
                    if not re.match(r'^(page\s*\d+|www\.|http|©|\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4})', line.lower()):
                        return line

        return ""
    
    @property
    def openai(self):
        """Lazy-load OpenAI client for LLM extraction."""
        if self._openai is None and self.use_llm:
            try:
                from openai import OpenAI
                self._openai = OpenAI(api_key=os.getenv('OPENAI_API_KEY'))
            except ImportError:
                logger.warning("OpenAI not installed. Run: pip install openai")
                self.use_llm = False
        return self._openai

    def discover_urls(self) -> List[str]:
        """Not used - URLs are provided directly."""
        return []

    def scrape_page(self, url: str) -> Optional[Dict[str, Any]]:
        """
        Scrape a single funding opportunity page.

        Uses multiple extraction strategies:
        1. Structured data (JSON-LD, meta tags)
        2. Keyword-based section detection
        3. Pattern matching for dates, money, contacts
        4. Optional LLM extraction for complex pages

        Supports both HTML pages and PDF documents.
        """
        logger.info(f"Scraping: {url}")

        response = self.get(url)
        if not response:
            return None

        # Check if response is a PDF
        if self._is_pdf_url(url) or self._is_pdf_response(response):
            return self._scrape_pdf(url, response)

        soup = BeautifulSoup(response.text, 'lxml')
        
        # Remove script, style, and comment elements
        for element in soup(['script', 'style', 'nav', 'header', 'footer', 'aside']):
            element.decompose()
        for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
            comment.extract()
        
        raw = {
            'url': url,
            'scraped_at': datetime.now(timezone.utc),
            'source': 'universal',
        }
        
        # Extract domain for funder identification
        parsed_url = urlparse(url)
        raw['domain'] = parsed_url.netloc
        raw['funder_name'] = self._extract_funder_name(soup, parsed_url.netloc)
        
        # Title - try multiple approaches
        raw['title'] = self._extract_title(soup)
        
        if not raw['title']:
            logger.warning(f"Could not extract title from {url}")
            return None
        
        # Extract structured data first (JSON-LD, meta tags)
        structured = self._extract_structured_data(soup)
        raw.update(structured)
        
        # Extract main content area
        main_content = self._find_main_content(soup)
        raw['full_text'] = main_content.get_text(separator='\n', strip=True) if main_content else ''
        
        # Extract sections using keywords
        raw['sections'] = self._extract_sections_by_keywords(soup, main_content)
        
        # Extract dates
        raw['dates'] = self._extract_all_dates(soup, raw['full_text'])
        raw['opening_date'] = raw['dates'].get('opens')
        raw['closing_date'] = raw['dates'].get('closes')
        
        # Extract funding amounts
        raw['funding'] = self._extract_funding_amounts(raw['full_text'])
        
        # Extract contact information
        raw['contacts'] = self._extract_contacts(soup)
        
        # Extract documents/PDFs
        raw['documents'] = self._extract_documents(soup, url)
        
        # Extract application URL
        raw['apply_url'] = self._extract_apply_url(soup, url)

        # Extract application form questions
        raw['application_questions'] = self._extract_application_questions(soup, raw['full_text'])

        # Optional: LLM extraction for complex pages
        if self.use_llm and self.openai:
            llm_extracted = self._llm_extract(raw['full_text'][:8000], raw['title'])
            raw['llm_extracted'] = llm_extracted
            # Merge LLM results with pattern-matched results
            raw = self._merge_llm_results(raw, llm_extracted)

        return raw

    def _scrape_pdf(self, url: str, response) -> Optional[Dict[str, Any]]:
        """
        Scrape a PDF document for grant information.

        Extracts text from the PDF and applies the same pattern matching
        used for HTML pages.
        """
        logger.info(f"Processing PDF: {url}")

        if not PDF_AVAILABLE:
            logger.error("Cannot process PDF - pdfplumber not installed. Run: pip install pdfplumber")
            return None

        # Extract text from PDF
        full_text = self._extract_pdf_text(response.content)
        if not full_text or len(full_text.strip()) < 50:
            logger.warning(f"Could not extract text from PDF: {url}")
            return None

        parsed_url = urlparse(url)

        raw = {
            'url': url,
            'scraped_at': datetime.now(timezone.utc),
            'source': 'universal',
            'is_pdf': True,
            'domain': parsed_url.netloc,
        }

        # Extract title from PDF metadata or content
        raw['title'] = self._extract_pdf_title(response.content, full_text)

        if not raw['title']:
            # Fall back to filename from URL
            filename = parsed_url.path.split('/')[-1]
            if filename.endswith('.pdf'):
                filename = filename[:-4]
            raw['title'] = filename.replace('-', ' ').replace('_', ' ').title()

        if not raw['title'] or len(raw['title']) < 5:
            logger.warning(f"Could not extract title from PDF: {url}")
            return None

        # Extract funder from domain
        raw['funder_name'] = self._extract_funder_name_from_domain(parsed_url.netloc)

        raw['full_text'] = full_text

        # Extract dates from PDF text
        raw['dates'] = self._extract_all_dates(None, full_text)
        raw['opening_date'] = raw['dates'].get('opens')
        raw['closing_date'] = raw['dates'].get('closes')

        # Extract funding amounts
        raw['funding'] = self._extract_funding_amounts(full_text)

        # Extract contact information from text
        raw['contacts'] = self._extract_contacts_from_text(full_text)

        # No HTML-specific extractions for PDF
        raw['documents'] = [{'title': raw['title'], 'url': url, 'type': 'PDF'}]
        raw['apply_url'] = None
        raw['sections'] = {}
        raw['application_questions'] = []

        # Optional: LLM extraction for PDFs (often very useful)
        if self.use_llm and self.openai:
            llm_extracted = self._llm_extract(full_text[:8000], raw['title'])
            raw['llm_extracted'] = llm_extracted
            raw = self._merge_llm_results(raw, llm_extracted)

        return raw

    def _extract_funder_name_from_domain(self, domain: str) -> str:
        """Extract funder name from domain."""
        domain_clean = domain.replace('www.', '').lower()
        if domain_clean in self.KNOWN_FUNDERS:
            return self.KNOWN_FUNDERS[domain_clean]
        name = domain.replace('www.', '').split('.')[0]
        return name.replace('-', ' ').replace('_', ' ').title()

    def _extract_contacts_from_text(self, text: str) -> Dict[str, Any]:
        """Extract contact information from plain text."""
        contacts = {
            'emails': [],
            'phones': [],
            'names': [],
        }

        # Find emails
        email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
        for match in re.finditer(email_pattern, text):
            email = match.group(0)
            if email not in contacts['emails']:
                contacts['emails'].append(email)

        # Find phone numbers
        phone_patterns = [
            r'(?:\+44|0)\s*\d{3,4}\s*\d{3}\s*\d{3,4}',
            r'(?:\+44|0)\d{10,11}',
            r'\d{5}\s*\d{6}',
        ]
        for pattern in phone_patterns:
            for match in re.finditer(pattern, text):
                phone = match.group(0)
                if phone not in contacts['phones']:
                    contacts['phones'].append(phone)

        return contacts

    def _extract_title(self, soup: BeautifulSoup) -> str:
        """Extract page title using multiple strategies."""
        # Try h1 first
        h1 = soup.find('h1')
        if h1:
            title = h1.get_text(strip=True)
            if len(title) > 10:
                return title
        
        # Try og:title meta tag
        og_title = soup.find('meta', property='og:title')
        if og_title and og_title.get('content'):
            return og_title['content']
        
        # Try title tag (clean up site name)
        title_tag = soup.find('title')
        if title_tag:
            title = title_tag.get_text(strip=True)
            # Remove common suffixes like " | Organisation Name"
            title = re.split(r'\s*[\|–—-]\s*', title)[0].strip()
            if len(title) > 10:
                return title
        
        # Try page-title class
        for selector in ['.page-title', '.entry-title', '.post-title', '[class*="title"]']:
            elem = soup.select_one(selector)
            if elem:
                title = elem.get_text(strip=True)
                if len(title) > 10:
                    return title
        
        return ''

    # Known funder name mappings (domain -> proper name)
    KNOWN_FUNDERS = {
        'openai.com': 'OpenAI',
        'google.com': 'Google',
        'microsoft.com': 'Microsoft',
        'meta.com': 'Meta',
        'anthropic.com': 'Anthropic',
        'amazon.com': 'Amazon',
        'aws.amazon.com': 'Amazon Web Services',
        'wellcome.org': 'Wellcome Trust',
        'gatesfoundation.org': 'Bill & Melinda Gates Foundation',
        'nihr.ac.uk': 'NIHR',
        'ukri.org': 'UKRI',
        'innovateuk.ukri.org': 'Innovate UK',
    }

    def _extract_funder_name(self, soup: BeautifulSoup, domain: str) -> str:
        """Extract funder/organisation name."""
        # Check known funders first
        domain_clean = domain.replace('www.', '').lower()
        if domain_clean in self.KNOWN_FUNDERS:
            return self.KNOWN_FUNDERS[domain_clean]

        # Try og:site_name
        site_name = soup.find('meta', property='og:site_name')
        if site_name and site_name.get('content'):
            return site_name['content']

        # Try organisation schema
        for script in soup.find_all('script', type='application/ld+json'):
            try:
                data = json.loads(script.string)
                if isinstance(data, dict):
                    if data.get('@type') == 'Organization':
                        return data.get('name', '')
                    if data.get('publisher', {}).get('name'):
                        return data['publisher']['name']
            except:
                continue

        # Try to extract from title tag (often has proper casing)
        title_tag = soup.find('title')
        if title_tag:
            title = title_tag.get_text(strip=True)
            # Look for " | Funder Name" or " - Funder Name" pattern
            parts = re.split(r'\s*[\|–—-]\s*', title)
            if len(parts) > 1:
                # Last part is often the site/funder name
                potential_name = parts[-1].strip()
                if len(potential_name) > 2 and len(potential_name) < 50:
                    return potential_name

        # Fall back to domain name (clean up)
        name = domain.replace('www.', '').split('.')[0]
        return name.replace('-', ' ').replace('_', ' ').title()

    def _extract_structured_data(self, soup: BeautifulSoup) -> Dict[str, Any]:
        """Extract structured data from JSON-LD and meta tags."""
        data = {}
        
        # JSON-LD
        for script in soup.find_all('script', type='application/ld+json'):
            try:
                ld_data = json.loads(script.string)
                if isinstance(ld_data, dict):
                    # Look for grant/funding related schemas
                    if ld_data.get('description'):
                        data['meta_description'] = ld_data['description']
                    if ld_data.get('datePosted'):
                        data['date_posted'] = ld_data['datePosted']
                    if ld_data.get('validThrough'):
                        data['valid_through'] = ld_data['validThrough']
            except:
                continue
        
        # Meta tags
        meta_desc = soup.find('meta', attrs={'name': 'description'})
        if meta_desc and meta_desc.get('content'):
            data['meta_description'] = meta_desc['content']
        
        # Open Graph
        og_desc = soup.find('meta', property='og:description')
        if og_desc and og_desc.get('content'):
            data['og_description'] = og_desc['content']
        
        return data

    def _find_main_content(self, soup: BeautifulSoup) -> Optional[BeautifulSoup]:
        """Find the main content area of the page."""
        # Try common content selectors
        selectors = [
            'main',
            'article',
            '[role="main"]',
            '.content',
            '.main-content',
            '.page-content',
            '.entry-content',
            '.post-content',
            '#content',
            '#main',
            '.article-body',
        ]
        
        for selector in selectors:
            elem = soup.select_one(selector)
            if elem:
                text = elem.get_text(strip=True)
                if len(text) > 200:  # Ensure it has substantial content
                    return elem
        
        # Fall back to body
        return soup.find('body')

    def _extract_sections_by_keywords(
        self,
        soup: BeautifulSoup,
        main_content: BeautifulSoup
    ) -> Dict[str, str]:
        """Extract sections by looking for keyword-containing headers."""
        sections = {}
        
        if not main_content:
            return sections
        
        for section_name, keywords in SECTION_KEYWORDS.items():
            section_text = self._find_section_by_keywords(main_content, keywords)
            if section_text:
                sections[section_name] = section_text
        
        return sections

    def _find_section_by_keywords(
        self,
        content: BeautifulSoup,
        keywords: List[str]
    ) -> str:
        """Find a section by looking for headers containing keywords."""
        for keyword in keywords:
            # Look for headers containing the keyword
            for header in content.find_all(['h2', 'h3', 'h4', 'h5', 'strong', 'b']):
                header_text = header.get_text(strip=True).lower()
                if keyword.lower() in header_text:
                    # Get content after this header
                    content_parts = []
                    sibling = header.find_next_sibling()
                    
                    # Also check parent's next sibling
                    if sibling is None and header.parent:
                        sibling = header.parent.find_next_sibling()
                    
                    count = 0
                    while sibling and count < 15:
                        # Stop at next header
                        if sibling.name in ['h2', 'h3', 'h4']:
                            break
                        
                        if sibling.name in ['p', 'ul', 'ol', 'div', 'table', 'dl']:
                            text = sibling.get_text(separator=' ', strip=True)
                            if text and len(text) > 10:
                                content_parts.append(text)
                        
                        sibling = sibling.find_next_sibling()
                        count += 1
                    
                    if content_parts:
                        return '\n'.join(content_parts)[:3000]
        
        return ''

    def _extract_all_dates(self, soup: BeautifulSoup, full_text: str) -> Dict[str, str]:
        """Extract all dates and categorize them."""
        dates = {
            'opens': None,
            'closes': None,
            'all_dates': [],
        }
        
        # Find all dates in text
        for pattern in DATE_PATTERNS:
            for match in re.finditer(pattern, full_text, re.IGNORECASE):
                date_str = match.group(1)
                dates['all_dates'].append(date_str)
        
        # Try to identify opening and closing dates by context
        text_lower = full_text.lower()
        
        # Opening date patterns
        open_patterns = [
            r'(?:opens?|opening|start|launch|available from)[:\s]*(' + '|'.join(DATE_PATTERNS) + ')',
            r'(' + '|'.join(DATE_PATTERNS) + r')[:\s]*(?:opens?|opening)',
        ]
        
        for pattern in open_patterns:
            match = re.search(pattern, full_text, re.IGNORECASE)
            if match:
                dates['opens'] = match.group(1)
                break
        
        # Closing date patterns
        close_patterns = [
            r'(?:deadline|closes?|closing|submit by|due|ends?)[:\s]*(' + '|'.join(DATE_PATTERNS) + ')',
            r'(' + '|'.join(DATE_PATTERNS) + r')[:\s]*(?:deadline|closes?|closing)',
            r'by\s+(' + '|'.join(DATE_PATTERNS) + ')',
        ]
        
        for pattern in close_patterns:
            match = re.search(pattern, full_text, re.IGNORECASE)
            if match:
                # Get the actual date from the nested groups
                for g in match.groups():
                    if g and re.match(r'\d|January|February|March|April|May|June|July|August|September|October|November|December', g, re.IGNORECASE):
                        dates['closes'] = g
                        break
                if dates['closes']:
                    break
        
        return dates

    def _extract_funding_amounts(self, text: str) -> Dict[str, Any]:
        """Extract funding amounts from text."""
        funding = {
            'amounts': [],
            'total_pot': None,
            'per_project_min': None,
            'per_project_max': None,
            'currency': None,
        }
        
        for pattern, multiplier in MONEY_PATTERNS:
            for match in re.finditer(pattern, text, re.IGNORECASE):
                amount_str = match.group(1).replace(',', '')
                try:
                    amount = int(float(amount_str) * multiplier)
                    display = match.group(0)
                    funding['amounts'].append({
                        'amount': amount,
                        'display': display,
                    })
                    
                    # Detect currency
                    if '£' in display:
                        funding['currency'] = 'GBP'
                    elif '€' in display:
                        funding['currency'] = 'EUR'
                    elif '$' in display:
                        funding['currency'] = 'USD'
                except ValueError:
                    continue
        
        # Try to identify total pot vs per-project amounts
        text_lower = text.lower()
        
        for item in funding['amounts']:
            amount = item['amount']
            display = item['display']
            
            # Look for context around the amount
            idx = text.find(display)
            if idx >= 0:
                context = text[max(0, idx-100):idx+100].lower()
                
                if any(w in context for w in ['total', 'pot', 'available', 'fund size', 'programme']):
                    if not funding['total_pot'] or amount > funding['total_pot']:
                        funding['total_pot'] = amount
                elif any(w in context for w in ['up to', 'maximum', 'max', 'per project', 'each']):
                    if not funding['per_project_max'] or amount > funding['per_project_max']:
                        funding['per_project_max'] = amount
                elif any(w in context for w in ['minimum', 'min', 'at least', 'from']):
                    if not funding['per_project_min'] or amount < funding['per_project_min']:
                        funding['per_project_min'] = amount
        
        return funding

    def _extract_contacts(self, soup: BeautifulSoup) -> Dict[str, Any]:
        """Extract contact information."""
        contacts = {
            'emails': [],
            'phones': [],
            'names': [],
        }
        
        # Find all email addresses
        for link in soup.find_all('a', href=re.compile(r'^mailto:')):
            email = link['href'].replace('mailto:', '').split('?')[0]
            if email not in contacts['emails']:
                contacts['emails'].append(email)
        
        # Also search text for emails
        text = soup.get_text()
        email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
        for match in re.finditer(email_pattern, text):
            email = match.group(0)
            if email not in contacts['emails']:
                contacts['emails'].append(email)
        
        # Find phone numbers
        phone_patterns = [
            r'(?:\+44|0)\s*\d{3,4}\s*\d{3}\s*\d{3,4}',
            r'(?:\+44|0)\d{10,11}',
            r'\d{5}\s*\d{6}',
        ]
        
        for pattern in phone_patterns:
            for match in re.finditer(pattern, text):
                phone = match.group(0)
                if phone not in contacts['phones']:
                    contacts['phones'].append(phone)
        
        return contacts

    def _extract_documents(self, soup: BeautifulSoup, base_url: str) -> List[Dict[str, str]]:
        """Extract linked documents (PDFs, DOCs, etc.)."""
        documents = []
        doc_extensions = ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx']
        
        for link in soup.find_all('a', href=True):
            href = link['href'].lower()
            
            if any(ext in href for ext in doc_extensions):
                full_url = urljoin(base_url, link['href'])
                title = link.get_text(strip=True) or 'Document'
                
                # Detect type
                doc_type = 'Document'
                for ext in doc_extensions:
                    if ext in href:
                        doc_type = ext.replace('.', '').upper()
                        break
                
                documents.append({
                    'title': title[:200],
                    'url': full_url,
                    'type': doc_type,
                })
        
        return documents

    def _extract_apply_url(self, soup: BeautifulSoup, base_url: str) -> Optional[str]:
        """Find the application form/portal URL."""
        apply_keywords = [
            'apply now', 'apply online', 'application form', 'start application',
            'submit application', 'apply here', 'begin application', 'apply',
        ]
        
        for link in soup.find_all('a', href=True):
            link_text = link.get_text(strip=True).lower()
            
            if any(kw in link_text for kw in apply_keywords):
                return urljoin(base_url, link['href'])
            
            # Also check button classes
            classes = ' '.join(link.get('class', [])).lower()
            if 'apply' in classes or 'cta' in classes:
                return urljoin(base_url, link['href'])
        
        return None

    def _extract_application_questions(
        self,
        soup: BeautifulSoup,
        full_text: str
    ) -> List[Dict[str, Any]]:
        """
        Extract application form questions from HTML or text.

        Looks for:
        1. HTML form fields (input, textarea, select)
        2. Text patterns like "Question *" or "Field name (500 words max)"
        """
        questions = []
        seen_questions = set()  # normalized lowercase versions for dedup
        order = 0

        def normalize_for_dedup(text: str) -> str:
            """Normalize question text for deduplication."""
            # Remove asterisks, colons, extra whitespace, lowercase
            normalized = re.sub(r'[\*:\(\)]', '', text.lower())
            normalized = re.sub(r'\s+', ' ', normalized).strip()
            # Remove common prefixes like "cybersecurity grant "
            normalized = re.sub(r'^(cybersecurity grant|application|form)\s+', '', normalized)
            return normalized

        # Strategy 1: Extract from HTML form elements
        for form in soup.find_all('form'):
            for field in form.find_all(['input', 'textarea', 'select']):
                field_type = field.get('type', 'text')
                # Skip hidden, submit, and other non-input types
                if field_type in ['hidden', 'submit', 'button', 'reset', 'checkbox', 'radio']:
                    continue

                # Skip fields that look like internal CRM/tracking fields
                field_name = (field.get('name') or '').lower()
                field_id = (field.get('id') or '').lower()
                crm_patterns = ['utm_', 'ga_', 'hubspot', 'salesforce', 'marketo', 'pardot', 'form_fill', 'formfill',
                               'cybersecurity_grant', 'cybersecurity grant', 'operational_opt', 'ip_country']
                if any(x in field_name or x in field_id for x in crm_patterns):
                    continue

                # Find label
                field_id = field.get('id') or field.get('name', '')
                label = None

                # Try to find associated label
                if field_id:
                    label_elem = soup.find('label', {'for': field_id})
                    if label_elem:
                        label = label_elem.get_text(strip=True)

                # Try aria-label or placeholder
                if not label:
                    label = field.get('aria-label') or field.get('placeholder')

                # Try preceding sibling text
                if not label and field.parent:
                    prev = field.find_previous_sibling(['label', 'span', 'div'])
                    if prev:
                        label = prev.get_text(strip=True)

                if label and len(label) > 2:
                    normalized = normalize_for_dedup(label)
                    if normalized in seen_questions or len(normalized) < 3:
                        continue
                    seen_questions.add(normalized)
                    order += 1

                    # Detect if required
                    required = (
                        field.get('required') is not None or
                        '*' in label or
                        field.get('aria-required') == 'true'
                    )

                    # Clean label
                    clean_label = re.sub(r'\s*\*\s*$', '', label).strip()

                    # Detect max length
                    max_chars = None
                    maxlength = field.get('maxlength')
                    if maxlength:
                        try:
                            max_chars = int(maxlength)
                        except ValueError:
                            pass

                    questions.append({
                        'question': clean_label,
                        'field_type': field.name if field.name == 'textarea' else field_type,
                        'required': required,
                        'max_chars': max_chars,
                        'max_words': None,
                        'hint': None,
                        'order': order,
                    })

        # Strategy 2: Extract from text patterns (for non-form pages or embedded forms)
        # Patterns like:
        # - "Project title *"
        # - "Project proposal (3000 words max)"
        # - "What problem are you trying to solve? 200 words max."

        text_patterns = [
            # "Question text * \n" or "Field name *"
            r'^([A-Z][^.\n]{5,100})\s*\*\s*$',
            # "Question (500 words max)" or "Question (up to 2000 characters)"
            r'^([A-Z][^.\n]{5,100})\s*\((?:up to\s*)?(\d+)\s*(?:words?|characters?)\s*(?:max|maximum)?\)',
            # "Question\n200 words max" or "Question. Up to 500 words."
            r'^([A-Z][^\n]{5,100})\n\s*(?:Up to\s*)?(\d+)\s*(?:words?|characters?)\s*(?:max|maximum)?\.?$',
        ]

        lines = full_text.split('\n')
        for i, line in enumerate(lines):
            line = line.strip()
            if not line or len(line) < 5:
                continue

            for pattern in text_patterns:
                match = re.match(pattern, line, re.IGNORECASE | re.MULTILINE)
                if match:
                    question_text = match.group(1).strip()

                    # Skip if already seen or too generic
                    normalized = normalize_for_dedup(question_text)
                    if normalized in seen_questions or len(normalized) < 5:
                        continue

                    # Skip navigation/boilerplate
                    skip_words = ['submit', 'next', 'previous', 'back', 'cancel', 'sign in', 'log in']
                    if any(sw in question_text.lower() for sw in skip_words):
                        continue

                    seen_questions.add(normalized)
                    order += 1

                    # Extract word/char limit if present
                    max_words = None
                    max_chars = None
                    if len(match.groups()) > 1 and match.group(2):
                        limit_val = int(match.group(2))
                        if 'char' in line.lower():
                            max_chars = limit_val
                        else:
                            max_words = limit_val

                    # Check next line for limit info
                    if i + 1 < len(lines):
                        next_line = lines[i + 1].strip().lower()
                        limit_match = re.search(r'(\d+)\s*(?:words?|characters?)', next_line)
                        if limit_match:
                            limit_val = int(limit_match.group(1))
                            if 'char' in next_line:
                                max_chars = max_chars or limit_val
                            else:
                                max_words = max_words or limit_val

                    # Determine field type based on limit
                    field_type = 'text'
                    if max_words and max_words > 100:
                        field_type = 'textarea'
                    elif max_chars and max_chars > 500:
                        field_type = 'textarea'

                    questions.append({
                        'question': question_text,
                        'field_type': field_type,
                        'required': '*' in line,
                        'max_chars': max_chars,
                        'max_words': max_words,
                        'hint': None,
                        'order': order,
                    })
                    break

        # Strategy 3: Look for questions with word limits on the next line
        # Pattern: "What problem... ?\nSome description... 200 words max."
        for i, line in enumerate(lines):
            line = line.strip()
            if not line or len(line) < 10:
                continue

            # Check if this looks like a question (ends with ?)
            if line.endswith('?') and len(line) > 15:
                # Check next 2 lines for word limit
                for j in range(1, 3):
                    if i + j >= len(lines):
                        break
                    next_line = lines[i + j].strip().lower()
                    limit_match = re.search(r'(\d+)\s*(?:words?|characters?)\s*(?:max|maximum)?', next_line)
                    if limit_match:
                        question_text = line
                        normalized = normalize_for_dedup(question_text)
                        if normalized not in seen_questions and len(normalized) > 10:
                            seen_questions.add(normalized)
                            order += 1
                            limit_val = int(limit_match.group(1))
                            is_chars = 'char' in next_line
                            questions.append({
                                'question': question_text,
                                'field_type': 'textarea',
                                'required': False,
                                'max_chars': limit_val if is_chars else None,
                                'max_words': limit_val if not is_chars else None,
                                'hint': lines[i + j].strip() if j == 1 else None,
                                'order': order,
                            })
                        break

        # Strategy 4: Look for labeled sections in the text
        # Lines ending with "*" followed by content
        current_step = None
        for line in lines:
            line = line.strip()

            # Detect step markers like "Step 1:", "Step 2:"
            step_match = re.match(r'^Step\s*\d+[:\s]', line, re.IGNORECASE)
            if step_match:
                current_step = line
                continue

            # Look for field-like patterns
            if line.endswith('*') and len(line) > 5 and len(line) < 150:
                question_text = line.rstrip('* ').strip()
                normalized = normalize_for_dedup(question_text)
                if normalized not in seen_questions and not question_text.lower().startswith(('step', 'submit')):
                    seen_questions.add(normalized)
                    order += 1
                    questions.append({
                        'question': question_text,
                        'field_type': 'text',
                        'required': True,
                        'max_chars': None,
                        'max_words': None,
                        'hint': current_step,
                        'order': order,
                    })

        # Post-process: prefer questions with more detail (word limits, hints)
        # and deduplicate better
        final_questions = []
        final_normalized = {}  # normalized -> question dict

        for q in questions:
            normalized = normalize_for_dedup(q['question'])
            existing = final_normalized.get(normalized)

            if existing:
                # Prefer the one with more info (word limit > char limit > none)
                existing_score = (1 if existing.get('max_words') else 0) + (0.5 if existing.get('max_chars') else 0)
                new_score = (1 if q.get('max_words') else 0) + (0.5 if q.get('max_chars') else 0)
                if new_score > existing_score:
                    final_normalized[normalized] = q
            else:
                final_normalized[normalized] = q

        # Re-order by original order
        final_questions = sorted(final_normalized.values(), key=lambda x: x.get('order', 999))

        # Re-assign order numbers
        for i, q in enumerate(final_questions, 1):
            q['order'] = i

        return final_questions[:30]

    def _llm_extract(self, text: str, title: str) -> Dict[str, Any]:
        """Use LLM to extract structured grant information."""
        if not self.openai:
            return {}
        
        prompt = f"""Extract structured grant/funding information from this text.
Return a JSON object with these fields (use null for missing info):

{{
    "summary": "Brief description of the funding opportunity",
    "funder": "Organisation offering the funding",
    "eligibility": {{
        "who_can_apply": ["list of eligible applicant types"],
        "geographic_scope": "UK/International/etc",
        "requirements": ["list of key requirements"]
    }},
    "funding": {{
        "total_pot_gbp": null or integer,
        "per_project_min_gbp": null or integer,
        "per_project_max_gbp": null or integer,
        "currency": "GBP/EUR/USD/etc"
    }},
    "dates": {{
        "opens": "date string or null",
        "closes": "date string or null",
        "decision_date": "date string or null"
    }},
    "themes": ["list of themes/sectors"],
    "how_to_apply": "Brief description of application process"
}}

Title: {title}

Text:
{text[:6000]}
"""
        
        try:
            response = self.openai.chat.completions.create(
                model=self.llm_model,
                messages=[
                    {"role": "system", "content": "You are a precise data extraction assistant. Extract only what's explicitly stated. Return valid JSON only."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0,
                response_format={"type": "json_object"},
            )
            
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            logger.error(f"LLM extraction failed: {e}")
            return {}

    def _merge_llm_results(self, raw: Dict, llm: Dict) -> Dict:
        """Merge LLM extraction results with pattern-matched results."""
        if not llm:
            return raw
        
        # LLM summary as fallback
        if not raw.get('sections', {}).get('summary') and llm.get('summary'):
            raw.setdefault('sections', {})['summary'] = llm['summary']
        
        # Merge eligibility
        if llm.get('eligibility'):
            raw['llm_eligibility'] = llm['eligibility']
        
        # Merge funding (prefer pattern-matched amounts, use LLM as fallback)
        if llm.get('funding'):
            llm_funding = llm['funding']
            if not raw['funding'].get('total_pot') and llm_funding.get('total_pot_gbp'):
                raw['funding']['total_pot'] = llm_funding['total_pot_gbp']
            if not raw['funding'].get('per_project_max') and llm_funding.get('per_project_max_gbp'):
                raw['funding']['per_project_max'] = llm_funding['per_project_max_gbp']
        
        # Merge dates
        if llm.get('dates'):
            if not raw['dates'].get('opens') and llm['dates'].get('opens'):
                raw['dates']['opens'] = llm['dates']['opens']
            if not raw['dates'].get('closes') and llm['dates'].get('closes'):
                raw['dates']['closes'] = llm['dates']['closes']
        
        # Themes
        if llm.get('themes'):
            raw['themes'] = llm['themes']
        
        return raw


def run_pipeline(
    urls: List[str],
    use_llm: bool = False,
    dry_run: bool = False,
    output_dir: str = None,
) -> List[Dict[str, Any]]:
    """Run the universal scraping pipeline."""
    from ailsa_shared import MongoDBClient
    from ailsa_shared.normalizers.universal import normalize_universal_grant
    
    logger.info("=" * 60)
    logger.info("Universal Grant Scraper")
    logger.info(f"URLs to scrape: {len(urls)}")
    logger.info(f"LLM extraction: {'enabled' if use_llm else 'disabled'}")
    logger.info("=" * 60)
    
    scraper = UniversalScraper(use_llm=use_llm)
    
    # Scrape all URLs
    raw_grants = []
    for url in tqdm(urls, desc="Scraping"):
        raw = scraper.scrape_page(url)
        if raw and raw.get('title'):
            raw_grants.append(raw)
        else:
            logger.warning(f"Failed to extract from: {url}")
    
    logger.info(f"Successfully scraped {len(raw_grants)} grants")
    
    # Normalize
    logger.info("Normalizing grants...")
    grants = []
    for raw in raw_grants:
        try:
            grant = normalize_universal_grant(raw)
            grants.append(grant)
        except Exception as e:
            logger.error(f"Error normalizing {raw.get('url')}: {e}")
    
    logger.info(f"Normalized {len(grants)} grants")
    
    # Save
    if dry_run:
        logger.info("DRY RUN - not saving to database")
        for g in grants[:5]:
            logger.info(f"  {g.grant_id}: {g.title[:60]}...")
            logger.info(f"    Status: {g.status.value}, Active: {g.is_active}")
            logger.info(f"    Funder: {g.programme.funder}")
            if g.sections.dates.closes_at:
                logger.info(f"    Closes: {g.sections.dates.closes_at}")
            if g.sections.funding.total_pot_gbp:
                logger.info(f"    Funding: £{g.sections.funding.total_pot_gbp:,}")
    else:
        logger.info("Saving to MongoDB...")
        mongo = MongoDBClient()
        success, errors = mongo.upsert_grants(grants)
        logger.info(f"MongoDB: {success} saved, {errors} errors")
    
    # Save raw JSON for debugging
    if output_dir:
        output_path = Path(output_dir)
        output_path.mkdir(exist_ok=True)
        
        with open(output_path / 'universal_raw.json', 'w') as f:
            json.dump(raw_grants, f, indent=2, default=str)
        
        with open(output_path / 'universal_grants.json', 'w') as f:
            json.dump([g.to_dict() for g in grants], f, indent=2, default=str)
        
        logger.info(f"Saved to {output_path}")
    
    return grants


def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
    )
    
    parser = argparse.ArgumentParser(description='Universal Grant Scraper')
    parser.add_argument('url', nargs='?', help='Single URL to scrape')
    parser.add_argument('--urls', type=str, help='File with URLs, one per line')
    parser.add_argument('--use-llm', action='store_true', help='Use LLM for extraction')
    parser.add_argument('--dry-run', action='store_true', help='Don\'t save to database')
    parser.add_argument('--output', type=str, default='data', help='Output directory')
    args = parser.parse_args()
    
    # Collect URLs
    urls = []
    if args.url:
        urls.append(args.url)
    if args.urls:
        with open(args.urls) as f:
            urls.extend([line.strip() for line in f if line.strip()])
    
    if not urls:
        parser.error("Provide a URL or --urls file")
    
    run_pipeline(
        urls=urls,
        use_llm=args.use_llm,
        dry_run=args.dry_run,
        output_dir=args.output,
    )


if __name__ == '__main__':
    main()
