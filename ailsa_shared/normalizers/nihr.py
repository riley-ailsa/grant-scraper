"""
NIHR Grant Normalizer - Production Ready

Converts raw scraped data from NIHR funding opportunities into normalized Grant objects.
"""

import re
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List

from ..models import (
    Grant, GrantSource, GrantStatus, GrantSections,
    SummarySection, EligibilitySection, ScopeSection,
    DatesSection, FundingSection, HowToApplySection,
    AssessmentSection, SupportingInfoSection, ContactsSection,
    SupportingDocument, Contact, ProgrammeInfo, ProcessingInfo, CompetitionType,
)
from ..mongodb_client import clean_html, parse_date, parse_money, infer_status_from_dates

from .extractors import (
    extract_who_can_apply,
    extract_themes,
    extract_funding_amount,
    extract_deadline_time,
)


# NIHR programme abbreviation mappings
NIHR_PROGRAMME_MAP = {
    'Health and Social Care Delivery Research': 'HSDR',
    'Efficacy and Mechanism Evaluation': 'EME',
    'Health Technology Assessment': 'HTA',
    'Public Health Research': 'PHR',
    'Programme Grants for Applied Research': 'PGfAR',
    'Research for Patient Benefit': 'RfPB',
    'Invention for Innovation': 'i4i',
    'Global Health Research': 'GHR',
    'Health Services and Delivery Research': 'HSDR',
    'Policy Research Programme': 'PRP',
}

# NIHR-specific theme mappings
NIHR_THEME_MAP = {
    'mental health': 'Mental Health',
    'cancer': 'Cancer',
    'cardiovascular': 'Cardiovascular',
    'dementia': 'Dementia',
    'diabetes': 'Diabetes',
    'digital health': 'Digital Health',
    'artificial intelligence': 'AI',
    'machine learning': 'AI',
    'health inequalities': 'Health Inequalities',
    'primary care': 'Primary Care',
    'social care': 'Social Care',
    'public health': 'Public Health',
    'infectious disease': 'Infectious Disease',
    'respiratory': 'Respiratory',
    'musculoskeletal': 'Musculoskeletal',
    'stroke': 'Stroke',
    'maternal': 'Maternal Health',
    'child health': 'Child Health',
    'ageing': 'Ageing',
    'rare disease': 'Rare Disease',
}


def normalize_nihr_grant(raw: Dict[str, Any]) -> Grant:
    """Convert raw NIHR scraped data to Grant schema v3."""
    
    # Parse dates
    opens_at = parse_date(raw.get('opens_at') or raw.get('opening_date'))
    closes_at = parse_date(raw.get('closes_at') or raw.get('closing_date'))
    status = infer_status_from_dates(opens_at, closes_at, raw.get('status'))

    # Generate grant ID
    external_id = raw.get('reference_id', '').replace('/', '_')
    if not external_id:
        external_id = raw['url'].rstrip('/').split('/')[-1]
    grant_id = f"nihr_{external_id}"

    # Combine text for extraction
    overview_text = raw.get('overview_text', '')
    research_spec = raw.get('research_specification', '')
    eligibility_text = raw.get('eligibility_text', '')
    funding_text = raw.get('funding_text', '')
    combined_text = f"{overview_text} {research_spec} {eligibility_text}"

    # Extract structured fields
    who_can_apply = _extract_nihr_who_can_apply(raw)
    themes = _extract_nihr_themes(raw)
    funding_amount, funding_display = extract_funding_amount(funding_text or overview_text)
    deadline_time = extract_deadline_time(raw.get('closing_date', ''))

    # Build sections
    sections = GrantSections(
        summary=SummarySection(
            text=clean_html(overview_text),
            html=raw.get('overview_html'),
            opportunity_type=raw.get('type'),
            programme_name=raw.get('programme_name'),
            extracted_at=datetime.now(timezone.utc),
        ),

        eligibility=EligibilitySection(
            text=clean_html(eligibility_text),
            who_can_apply=who_can_apply,
            geographic_scope="UK",
            uk_registered_required=True,
            extracted_at=datetime.now(timezone.utc),
        ),

        scope=ScopeSection(
            text=clean_html(research_spec),
            themes=themes,
            sectors=["health", "life_sciences"],
            research_areas=_extract_research_areas(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        dates=DatesSection(
            opens_at=opens_at,
            closes_at=closes_at,
            deadline_time=deadline_time,
            timezone="UK",
            extracted_at=datetime.now(timezone.utc),
        ),

        funding=FundingSection(
            text=clean_html(funding_text),
            total_pot_gbp=funding_amount,
            total_pot_display=funding_display,
            competition_type=CompetitionType.GRANT,
            currency="GBP",
            extracted_at=datetime.now(timezone.utc),
        ),

        how_to_apply=HowToApplySection(
            text=clean_html(raw.get('application_process', '')),
            portal_name="NIHR Funding Service",
            extracted_at=datetime.now(timezone.utc),
        ),

        assessment=AssessmentSection(
            text=clean_html(raw.get('application_guidance', '')),
            guidance_text=raw.get('application_guidance'),
            extracted_at=datetime.now(timezone.utc),
        ),

        supporting_info=SupportingInfoSection(
            documents=[
                SupportingDocument(
                    title=doc.get('title', 'Document'),
                    url=doc.get('url', ''),
                    type=doc.get('type'),
                )
                for doc in raw.get('documents', [])
            ],
            extracted_at=datetime.now(timezone.utc),
        ),

        contacts=ContactsSection(
            text=raw.get('contact_text', ''),
            helpdesk_email=raw.get('contact_email'),
            contacts=_extract_contacts(raw),
            extracted_at=datetime.now(timezone.utc),
        ),
    )

    # Programme info
    programme_name = raw.get('programme_name')
    programme = ProgrammeInfo(
        name=programme_name,
        funder="NIHR",
        nihr_programme=_map_nihr_programme(programme_name),
    )

    return Grant(
        grant_id=grant_id,
        source=GrantSource.NIHR,
        external_id=raw.get('reference_id'),
        title=raw.get('title', ''),
        url=raw.get('url', ''),
        status=status,
        is_active=(status == GrantStatus.OPEN),
        sections=sections,
        programme=programme,
        tags=_generate_tags(raw, themes),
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

def _extract_nihr_who_can_apply(raw: Dict) -> List[str]:
    """Extract eligible applicant types for NIHR."""
    who_can = []
    text = (
        raw.get('overview_text', '') +
        raw.get('eligibility_text', '') +
        raw.get('research_specification', '')
    ).lower()

    if 'nhs' in text:
        who_can.append('nhs')
    if 'universit' in text or 'academic' in text:
        who_can.append('academic')
    if 'charit' in text:
        who_can.append('charity')
    if 'local authorit' in text:
        who_can.append('public_sector')
    if 'sme' in text or 'small' in text:
        who_can.append('sme')
    if 'business' in text or 'industry' in text:
        who_can.append('business')

    if not who_can:
        who_can = extract_who_can_apply(text)

    return who_can


def _extract_nihr_themes(raw: Dict) -> List[str]:
    """Extract NIHR-specific themes."""
    themes = []
    text = (
        raw.get('research_specification', '') +
        raw.get('overview_text', '') +
        raw.get('title', '')
    ).lower()

    for keyword, theme in NIHR_THEME_MAP.items():
        if keyword in text and theme not in themes:
            themes.append(theme)

    return themes


def _extract_research_areas(raw: Dict) -> List[str]:
    """Extract research areas from specification."""
    areas = []
    text = raw.get('research_specification', '')

    for line in text.split('\n'):
        line = line.strip()
        if line.startswith(('-', '*', '•', '1', '2', '3', '4', '5', '6', '7', '8', '9')):
            clean_line = re.sub(r'^[-*•\d.)\s]+', '', line).strip()
            if clean_line and len(clean_line) < 200:
                areas.append(clean_line)

    return areas[:10]


def _extract_contacts(raw: Dict) -> List[Contact]:
    """Extract contact information."""
    contacts = []
    contact_text = raw.get('contact_text', '')

    if not contact_text:
        if raw.get('contact_email'):
            contacts.append(Contact(email=raw['contact_email']))
        return contacts

    email_matches = re.findall(
        r'([\w\s]+)[\s:]+([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})',
        contact_text
    )
    for name, email in email_matches:
        contacts.append(Contact(name=name.strip(), email=email))

    if not contacts and raw.get('contact_email'):
        contacts.append(Contact(email=raw['contact_email']))

    return contacts


def _map_nihr_programme(programme_name: str) -> Optional[str]:
    """Map programme name to abbreviation."""
    if not programme_name:
        return None

    for full_name, abbrev in NIHR_PROGRAMME_MAP.items():
        if full_name.lower() in programme_name.lower():
            return abbrev
    return None


def _generate_tags(raw: Dict, themes: List[str]) -> List[str]:
    """Generate searchable tags."""
    tags = ['nihr', 'health', 'research', 'uk']

    abbrev = _map_nihr_programme(raw.get('programme_name'))
    if abbrev:
        tags.append(abbrev.lower())

    if raw.get('type'):
        tags.append(raw['type'].lower().replace(' ', '_'))

    tags.extend([t.lower().replace(' ', '_') for t in themes])

    return list(set(tags))


def _get_extracted_sections(raw: Dict) -> List[str]:
    """List successfully extracted sections."""
    sections = ['summary']

    if raw.get('research_specification'):
        sections.append('scope')
    if raw.get('eligibility_text'):
        sections.append('eligibility')
    if raw.get('opening_date') or raw.get('closing_date'):
        sections.append('dates')
    if raw.get('funding_text'):
        sections.append('funding')
    if raw.get('application_process'):
        sections.append('how_to_apply')
    if raw.get('application_guidance'):
        sections.append('assessment')
    if raw.get('documents'):
        sections.append('supporting_info')
    if raw.get('contact_text') or raw.get('contact_email'):
        sections.append('contacts')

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
