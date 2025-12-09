"""
Eureka Network Normalizer - Production Ready

Converts raw scraped data from Eureka Network calls into normalized Grant objects.
Covers Globalstars, Eurostars, Network Projects, Clusters, and Innowwide.
"""

import re
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List

from ..models import (
    Grant, GrantSource, GrantStatus, GrantSections,
    SummarySection, EligibilitySection, ScopeSection,
    DatesSection, FundingSection, HowToApplySection,
    AssessmentSection, SupportingInfoSection, ContactsSection,
    SupportingDocument, ProgrammeInfo, ProcessingInfo, CompetitionType,
)
from ..mongodb_client import clean_html, parse_date, infer_status_from_dates

from .extractors import (
    extract_sectors,
    extract_themes,
    extract_funding_amount,
    extract_funding_amount_eur,
    extract_eligible_countries,
    extract_partnership_required,
    extract_project_duration,
)


# Eureka programme mappings
EUREKA_PROGRAMMES = {
    'globalstars': 'Globalstars',
    'eurostars': 'Eurostars',
    'network': 'Network Projects',
    'cluster': 'Clusters',
    'innowwide': 'Innowwide',
}


def normalize_eureka_grant(raw: Dict[str, Any]) -> Grant:
    """Convert raw Eureka scraped data to Grant schema v3."""
    
    # Parse dates
    opens_at = parse_date(raw.get('start_date') or raw.get('opens_at'))
    closes_at = parse_date(raw.get('end_date') or raw.get('deadline') or raw.get('closes_at'))
    status = infer_status_from_dates(opens_at, closes_at, raw.get('status'))

    # Generate grant ID
    call_id = raw.get('call_id') or _generate_call_id(raw)
    grant_id = f"eureka_{call_id}"

    # Detect programme type
    programme_type = _detect_programme_type(raw)

    # Extract text fields
    description = raw.get('description') or raw.get('about', '')
    eligibility_text = raw.get('eligibility_text') or raw.get('country_info', '')
    
    # Extract structured fields
    sectors = extract_sectors(description)
    themes = extract_themes(description)
    countries = extract_eligible_countries(eligibility_text + description)
    partnership_required = extract_partnership_required(eligibility_text)
    
    # Extract funding
    funding_text = raw.get('funding_text') or raw.get('funding_info', '')
    funding_gbp, funding_gbp_display = extract_funding_amount(funding_text)
    funding_eur, funding_eur_display = extract_funding_amount_eur(funding_text)
    
    # Extract duration
    duration_min, duration_max, duration_display = extract_project_duration(
        raw.get('duration', '') + description
    )

    # Build sections
    sections = GrantSections(
        summary=SummarySection(
            text=clean_html(description)[:2000],
            call_type=programme_type,
            extracted_at=datetime.now(timezone.utc),
        ),

        eligibility=EligibilitySection(
            text=clean_html(eligibility_text),
            eligible_countries=countries,
            geographic_scope="International",
            partnership_required=partnership_required or True,  # Most Eureka requires partners
            international_partners_allowed=True,
            extracted_at=datetime.now(timezone.utc),
        ),

        scope=ScopeSection(
            text=clean_html(raw.get('scope') or description),
            themes=themes,
            sectors=sectors,
            extracted_at=datetime.now(timezone.utc),
        ),

        dates=DatesSection(
            opens_at=opens_at,
            closes_at=closes_at,
            deadline_time=raw.get('deadline_time'),
            project_duration=duration_display,
            project_duration_months_min=duration_min,
            project_duration_months_max=duration_max,
            key_dates_text=raw.get('key_dates_text'),
            extracted_at=datetime.now(timezone.utc),
        ),

        funding=FundingSection(
            text=clean_html(funding_text),
            total_pot_gbp=funding_gbp,
            total_pot_eur=funding_eur,
            total_pot_display=funding_gbp_display or funding_eur_display,
            currency="GBP" if funding_gbp else "EUR",
            competition_type=CompetitionType.GRANT,
            extracted_at=datetime.now(timezone.utc),
        ),

        how_to_apply=HowToApplySection(
            text=clean_html(raw.get('how_to_apply_text') or raw.get('application_process', '')),
            portal_name="Eureka Network",
            portal_url="https://www.eurekanetwork.org/",
            apply_url=raw.get('url'),
            extracted_at=datetime.now(timezone.utc),
        ),

        assessment=AssessmentSection(
            text=clean_html(raw.get('assessment_text', '')),
            criteria=_extract_eureka_criteria(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        supporting_info=SupportingInfoSection(
            documents=_extract_documents(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        contacts=ContactsSection(
            text=raw.get('contact_text', ''),
            helpdesk_email=raw.get('contact_email'),
            helpdesk_url="https://www.eurekanetwork.org/contact/",
            extracted_at=datetime.now(timezone.utc),
        ),
    )

    # Programme info
    partner_country = _extract_partner_country(raw)
    programme = ProgrammeInfo(
        funder="Eureka Network",
        eureka_programme=programme_type,
        partner_country=partner_country,
        name=raw.get('title', ''),
    )

    return Grant(
        grant_id=grant_id,
        source=GrantSource.EUREKA,
        external_id=call_id,
        title=raw.get('title', ''),
        url=raw.get('url', ''),
        status=status,
        is_active=(status == GrantStatus.OPEN),
        sections=sections,
        programme=programme,
        tags=_generate_tags(raw, programme_type, themes, sectors, countries),
        raw=raw,
        processing=ProcessingInfo(
            scraped_at=_parse_datetime(raw.get('scraped_at')),
            normalized_at=datetime.now(timezone.utc),
            sections_extracted=_get_extracted_sections(raw),
            scraper_version="4.0",
            schema_version="3.0",
        ),
    )


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def _generate_call_id(raw: Dict) -> str:
    """Generate call ID from URL or title."""
    url = raw.get('url', '')
    if url:
        # Extract slug from URL
        slug = url.rstrip('/').split('/')[-1]
        return slug.replace(' ', '_')
    
    title = raw.get('title', '')
    if title:
        # Create slug from title
        slug = re.sub(r'[^a-zA-Z0-9]+', '_', title.lower())
        return slug[:50]
    
    return str(hash(str(raw)))[:10]


def _detect_programme_type(raw: Dict) -> str:
    """Detect Eureka programme type from URL or content."""
    url = raw.get('url', '').lower()
    title = raw.get('title', '').lower()
    combined = url + title
    
    for key, name in EUREKA_PROGRAMMES.items():
        if key in combined:
            return name
    
    return 'Network Projects'  # Default


def _extract_partner_country(raw: Dict) -> Optional[str]:
    """Extract partner country for Globalstars calls."""
    title = raw.get('title', '')
    
    # Common Globalstars partner countries
    countries = ['Japan', 'Korea', 'South Korea', 'Canada', 'Singapore', 
                 'Taiwan', 'Israel', 'South Africa', 'Brazil', 'India']
    
    for country in countries:
        if country.lower() in title.lower():
            return country
    
    return None


def _extract_eureka_criteria(raw: Dict) -> List[str]:
    """Extract assessment criteria."""
    criteria = []
    
    text = (raw.get('assessment_text', '') + raw.get('description', '')).lower()
    
    standard_criteria = [
        ('innovation', 'Innovation'),
        ('market', 'Market Potential'),
        ('team', 'Team'),
        ('impact', 'Impact'),
        ('collaboration', 'International Collaboration'),
        ('feasibility', 'Feasibility'),
    ]
    
    for keyword, display in standard_criteria:
        if keyword in text:
            criteria.append(display)
    
    if not criteria:
        criteria = ['Innovation', 'Market Potential', 'Team', 'Feasibility']
    
    return criteria


def _extract_documents(raw: Dict) -> List[SupportingDocument]:
    """Extract supporting documents."""
    documents = []
    
    for doc in raw.get('documents', []):
        documents.append(SupportingDocument(
            title=doc.get('title', 'Document'),
            url=doc.get('url', ''),
            type=doc.get('type', 'PDF'),
        ))
    
    return documents


def _generate_tags(
    raw: Dict,
    programme_type: str,
    themes: List[str],
    sectors: List[str],
    countries: List[str]
) -> List[str]:
    """Generate searchable tags."""
    tags = ['eureka', 'international', 'collaborative']
    
    if programme_type:
        tags.append(programme_type.lower().replace(' ', '_'))
    
    tags.extend([t.lower().replace(' ', '_') for t in themes])
    tags.extend([s.lower().replace(' ', '_') for s in sectors])
    tags.extend([c.lower().replace(' ', '_') for c in countries[:5]])  # Limit countries
    
    return list(set(tags))


def _get_extracted_sections(raw: Dict) -> List[str]:
    """List successfully extracted sections."""
    sections = []
    
    if raw.get('description') or raw.get('about'):
        sections.append('summary')
    if raw.get('eligibility_text') or raw.get('country_info'):
        sections.append('eligibility')
    if raw.get('scope') or raw.get('description'):
        sections.append('scope')
    if raw.get('start_date') or raw.get('end_date'):
        sections.append('dates')
    if raw.get('funding_text') or raw.get('funding_info'):
        sections.append('funding')
    if raw.get('how_to_apply_text') or raw.get('application_process'):
        sections.append('how_to_apply')
    
    return sections


def _parse_datetime(value) -> Optional[datetime]:
    """Parse datetime from various formats."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
        except:
            return None
    return None
