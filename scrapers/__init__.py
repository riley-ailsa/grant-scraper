"""
Ailsa Grant Scrapers

Production-ready scrapers for UK and EU funding sources.
"""

from .base import BaseScraper
from .innovate_uk import InnovateUKScraper, run_pipeline as run_innovate_uk
from .nihr import NIHRScraper, run_pipeline as run_nihr
from .eu_funding import EUFundingScraper, run_pipeline as run_eu_funding
from .eureka import EurekaScraper, run_pipeline as run_eureka

__all__ = [
    'BaseScraper',
    'InnovateUKScraper',
    'NIHRScraper', 
    'EUFundingScraper',
    'EurekaScraper',
    'run_innovate_uk',
    'run_nihr',
    'run_eu_funding',
    'run_eureka',
]
