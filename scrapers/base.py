"""
Base Scraper Class - Production Ready

Provides common functionality for all grant scrapers.
"""

import os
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

logger = logging.getLogger(__name__)


class BaseScraper(ABC):
    """
    Base class for all grant scrapers.
    
    Provides:
    - Session management with retries
    - Rate limiting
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
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }

    def __init__(self, delay: float = None, max_retries: int = None):
        self.delay = delay or self.REQUEST_DELAY
        self.max_retries = max_retries or self.MAX_RETRIES
        self._session = None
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

    def get(self, url: str, **kwargs) -> Optional[requests.Response]:
        """Make a GET request with rate limiting and error handling."""
        self._rate_limit()
        
        try:
            kwargs.setdefault('timeout', self.TIMEOUT)
            response = self.session.get(url, **kwargs)
            response.raise_for_status()
            self._request_count += 1
            return response
        except requests.RequestException as e:
            self._error_count += 1
            logger.warning(f"GET failed for {url}: {e}")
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
