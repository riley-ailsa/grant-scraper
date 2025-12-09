"""
Ailsa Grant Normalizers

Each normalizer converts source-specific raw data to the unified Grant schema.
"""

from .extractors import (
    extract_who_can_apply,
    extract_sectors,
    extract_themes,
    extract_trl_range,
    extract_funding_amount,
    extract_funding_amount_eur,
    extract_partnership_required,
    extract_eligible_countries,
    extract_deadline_model,
    extract_deadline_time,
    extract_project_duration,
    extract_assessment_criteria,
    extract_email,
    extract_phone,
    extract_url,
    clean_text,
)

from .innovate_uk import normalize_innovate_uk_grant
from .nihr import normalize_nihr_grant
from .eu_funding import normalize_eu_grant
from .eureka import normalize_eureka_grant
from .universal import normalize_universal_grant


__all__ = [
    # Extractors
    'extract_who_can_apply',
    'extract_sectors',
    'extract_themes',
    'extract_trl_range',
    'extract_funding_amount',
    'extract_funding_amount_eur',
    'extract_partnership_required',
    'extract_eligible_countries',
    'extract_deadline_model',
    'extract_deadline_time',
    'extract_project_duration',
    'extract_assessment_criteria',
    'extract_email',
    'extract_phone',
    'extract_url',
    'clean_text',
    
    # Normalizers
    'normalize_innovate_uk_grant',
    'normalize_nihr_grant',
    'normalize_eu_grant',
    'normalize_eureka_grant',
]
