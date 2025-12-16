"""
Base Scraper Class - Production Ready

Provides common functionality for all grant scrapers.
Includes Playwright fallback for sites with bot protection.
"""

import os
import re
import time
import logging
import random
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Playwright imports (optional - for sites that block requests)
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False
    logger.debug("Playwright not available - headless browser fallback disabled")

# Bot protection detection patterns
BOT_PROTECTION_PATTERNS = [
    'just a moment',
    'checking your browser',
    'enable javascript and cookies to continue',
    'ddos-guard',
    'please wait while we verify',
    'verifying you are human',
    'attention required',
    'ray id:',  # Cloudflare ray ID on challenge pages
]

PLAYWRIGHT_TIMEOUT = 60000  # milliseconds


def is_bot_protection_page(html: str) -> bool:
    """Detect if the HTML is a bot protection/challenge page."""
    html_lower = html.lower()

    for pattern in BOT_PROTECTION_PATTERNS:
        if pattern in html_lower:
            return True

    # Check for very short pages with noscript tags (common in challenges)
    if len(html) < 10000 and '<noscript>' in html_lower:
        soup = BeautifulSoup(html, 'lxml')
        text = soup.get_text(strip=True)
        if len(text) < 200:
            return True

    return False


class BaseScraper(ABC):
    """
    Base class for all grant scrapers.

    Provides:
    - Session management with retries
    - Rate limiting
    - Playwright fallback for bot protection
    - Progress tracking
    - Error handling
    - Logging
    """

    # Override in subclasses
    SOURCE_NAME = "base"
    BASE_URL = ""
    REQUEST_DELAY = 0.5  # seconds between requests
    MAX_RETRIES = 3
    TIMEOUT = 30

    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
        "sec-ch-ua": '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
    }

    def __init__(self, delay: float = None, max_retries: int = None):
        self.delay = delay or self.REQUEST_DELAY
        self.max_retries = max_retries or self.MAX_RETRIES
        self._session = None
        self._playwright_browser = None
        self._playwright_context = None
        self._request_count = 0
        self._error_count = 0
        self._start_time = None

    @property
    def session(self) -> requests.Session:
        """Lazy-load session with retry configuration."""
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(self.HEADERS)

            # Configure retries
            retry_strategy = Retry(
                total=self.max_retries,
                backoff_factor=1,
                status_forcelist=[429, 500, 502, 503, 504],
                allowed_methods=["HEAD", "GET", "POST"],
            )
            adapter = HTTPAdapter(max_retries=retry_strategy)
            self._session.mount("http://", adapter)
            self._session.mount("https://", adapter)

        return self._session

    def get(self, url: str, use_playwright_fallback: bool = True, **kwargs) -> Optional[requests.Response]:
        """
        Make a GET request with rate limiting and error handling.
        Falls back to Playwright if bot protection is detected.
        """
        self._rate_limit()

        try:
            kwargs.setdefault('timeout', self.TIMEOUT)
            response = self.session.get(url, **kwargs)

            # Check for bot protection on 403 or in response content
            if response.status_code == 403 or is_bot_protection_page(response.text):
                if use_playwright_fallback and PLAYWRIGHT_AVAILABLE:
                    logger.info(f"Bot protection detected, falling back to Playwright: {url}")
                    return self._get_with_playwright(url)
                else:
                    logger.warning(f"Bot protection detected but Playwright not available: {url}")
                    response.raise_for_status()

            response.raise_for_status()
            self._request_count += 1
            return response

        except requests.RequestException as e:
            # Try Playwright fallback on request failures
            if use_playwright_fallback and PLAYWRIGHT_AVAILABLE:
                logger.info(f"Request failed, trying Playwright fallback: {url}")
                return self._get_with_playwright(url)

            self._error_count += 1
            logger.warning(f"GET failed for {url}: {e}")
            return None

    def _get_with_playwright(self, url: str) -> Optional[requests.Response]:
        """
        Fetch URL using Playwright headless browser.
        Returns a mock Response object with the HTML content.
        """
        if not PLAYWRIGHT_AVAILABLE:
            return None

        logger.info(f"Fetching with Playwright: {url}")

        try:
            with sync_playwright() as p:
                # Try Firefox first (less commonly detected)
                try:
                    browser = p.firefox.launch(
                        headless=True,
                        firefox_user_prefs={
                            'dom.webdriver.enabled': False,
                            'useAutomationExtension': False,
                        }
                    )
                    browser_type = 'firefox'
                except Exception:
                    browser = p.chromium.launch(
                        headless=True,
                        args=[
                            '--disable-blink-features=AutomationControlled',
                            '--no-sandbox',
                            '--disable-dev-shm-usage',
                            '--disable-infobars',
                            '--disable-extensions',
                            '--window-size=1920,1080',
                        ],
                    )
                    browser_type = 'chromium'

                logger.debug(f"Using {browser_type} browser")

                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={'width': 1920, 'height': 1080},
                    java_script_enabled=True,
                    locale='en-US',
                    timezone_id='America/New_York',
                )

                # Stealth settings for Chromium
                if browser_type == 'chromium':
                    context.add_init_script("""
                        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                        Object.defineProperty(navigator, 'plugins', {
                            get: () => [{name: 'Chrome PDF Plugin'}, {name: 'Chrome PDF Viewer'}]
                        });
                        Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
                        window.chrome = {runtime: {}};
                    """)

                page = context.new_page()

                # Navigate and wait for content
                page.goto(url, timeout=PLAYWRIGHT_TIMEOUT, wait_until='domcontentloaded')

                # Wait for Cloudflare challenge to complete (if present)
                for _ in range(10):
                    html = page.content()
                    if not is_bot_protection_page(html):
                        break
                    logger.info(f"Waiting for bot protection to clear...")
                    page.wait_for_timeout(5000)
                else:
                    logger.warning(f"Could not bypass bot protection on {url}")
                    browser.close()
                    return None

                # Additional wait for dynamic content
                page.wait_for_timeout(2000)
                html = page.content()

                browser.close()

                # Create mock response object
                mock_response = MockResponse(html, url)
                self._request_count += 1
                return mock_response

        except PlaywrightTimeout:
            logger.warning(f"Playwright timeout for {url}")
            self._error_count += 1
            return None
        except Exception as e:
            logger.error(f"Playwright failed for {url}: {e}")
            self._error_count += 1
            return None

    def post(self, url: str, **kwargs) -> Optional[requests.Response]:
        """Make a POST request with rate limiting and error handling."""
        self._rate_limit()

        try:
            kwargs.setdefault('timeout', self.TIMEOUT)
            response = self.session.post(url, **kwargs)
            response.raise_for_status()
            self._request_count += 1
            return response
        except requests.RequestException as e:
            self._error_count += 1
            logger.warning(f"POST failed for {url}: {e}")
            return None

    def _rate_limit(self):
        """Apply rate limiting with jitter."""
        jitter = random.uniform(0.1, 0.3)
        time.sleep(self.delay + jitter)

    @abstractmethod
    def discover_urls(self) -> List[str]:
        """
        Discover all grant URLs to scrape.
        Must be implemented by subclasses.
        """
        pass

    @abstractmethod
    def scrape_page(self, url: str) -> Optional[Dict[str, Any]]:
        """
        Scrape a single grant page.
        Must be implemented by subclasses.
        Returns raw dict or None on failure.
        """
        pass

    def run(
        self,
        limit: int = None,
        urls: List[str] = None,
        progress_callback=None
    ) -> List[Dict[str, Any]]:
        """
        Run the scraper.

        Args:
            limit: Maximum number of grants to scrape
            urls: Specific URLs to scrape (skips discovery)
            progress_callback: Function to call with progress updates

        Returns:
            List of raw grant dicts
        """
        self._start_time = datetime.now(timezone.utc)
        self._request_count = 0
        self._error_count = 0

        logger.info(f"Starting {self.SOURCE_NAME} scraper")

        # Discover URLs if not provided
        if urls is None:
            urls = self.discover_urls()
            logger.info(f"Discovered {len(urls)} URLs")

        if limit:
            urls = urls[:limit]
            logger.info(f"Limited to {len(urls)} URLs")

        if not urls:
            logger.warning("No URLs to scrape")
            return []

        # Scrape each URL
        results = []
        for i, url in enumerate(urls):
            if progress_callback:
                progress_callback(i + 1, len(urls), url)

            raw = self.scrape_page(url)
            if raw:
                raw['scraped_at'] = datetime.now(timezone.utc).isoformat()
                results.append(raw)

            # Log progress every 10 items
            if (i + 1) % 10 == 0:
                logger.info(f"Progress: {i + 1}/{len(urls)} scraped ({len(results)} successful)")

        # Summary
        duration = (datetime.now(timezone.utc) - self._start_time).total_seconds()
        logger.info(
            f"Completed {self.SOURCE_NAME}: "
            f"{len(results)}/{len(urls)} successful, "
            f"{self._error_count} errors, "
            f"{self._request_count} requests, "
            f"{duration:.1f}s"
        )

        return results

    def get_stats(self) -> Dict[str, Any]:
        """Get scraper statistics."""
        duration = None
        if self._start_time:
            duration = (datetime.now(timezone.utc) - self._start_time).total_seconds()

        return {
            'source': self.SOURCE_NAME,
            'requests': self._request_count,
            'errors': self._error_count,
            'duration_seconds': duration,
        }

    def close(self):
        """Close the session."""
        if self._session:
            self._session.close()
            self._session = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


class MockResponse:
    """Mock response object to match requests.Response interface."""

    def __init__(self, text: str, url: str, status_code: int = 200):
        self.text = text
        self.content = text.encode('utf-8')
        self.url = url
        self.status_code = status_code
        self.headers = {'Content-Type': 'text/html; charset=utf-8'}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Error")

    def json(self):
        import json
        return json.loads(self.text)
