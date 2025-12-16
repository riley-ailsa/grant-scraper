"""
Henry Royce Institute Grant Normalizer - Production Ready

Converts raw scraped data from Henry Royce Institute into normalized Grant objects.
Produces identical output structure to other normalizers.
"""

import re
import hashlib
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List

from ..models import (
    Grant, GrantSource, GrantStatus, GrantSections,
    SummarySection, EligibilitySection, ScopeSection,
    DatesSection, FundingSection, HowToApplySection,
    AssessmentSection, SupportingInfoSection, ContactsSection,
    SupportingDocument, Contact, ProgrammeInfo, ProcessingInfo,
    CompetitionType,
)

# Add GrantSource enum value for Royce
# Note: You'll need to add ROYCE = "royce" to the GrantSource enum in models.py
# For now, we'll use UNIVERSAL as fallback


def parse_royce_date(date_str: str) -> Optional[datetime]:
    """Parse date string into datetime."""
    if not date_str:
        return None
    
    # Clean up the string
    date_str = date_str.strip()
    date_str = re.sub(r'(\d)(st|nd|rd|th)', r'\1', date_str)  # Remove ordinal suffixes
    
    formats = [
        '%d %B %Y',      # 16 February 2026
        '%d %b %Y',      # 16 Feb 2026
        '%B %d, %Y',     # February 16, 2026
        '%d/%m/%Y',      # 16/02/2026
        '%d-%m-%Y',      # 16-02-2026
        '%Y-%m-%d',      # 2026-02-16
    ]
    
    for fmt in formats:
        try:
            dt = datetime.strptime(date_str, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    
    return None


def infer_status_from_dates(opens_at: datetime, closes_at: datetime) -> GrantStatus:
    """Infer grant status from dates."""
    now = datetime.now(timezone.utc)
    
    if closes_at and closes_at < now:
        return GrantStatus.CLOSED
    
    if opens_at and opens_at > now:
        return GrantStatus.FORTHCOMING
    
    if opens_at and closes_at:
        if opens_at <= now <= closes_at:
            return GrantStatus.OPEN
    
    return GrantStatus.UNKNOWN


def clean_html(text: str) -> str:
    """Clean HTML and normalize whitespace."""
    if not text:
        return ''
    
    # Remove HTML tags
    text = re.sub(r'<[^>]+>', ' ', text)
    
    # Normalize whitespace
    text = re.sub(r'\s+', ' ', text)
    text = text.strip()
    
    return text


def normalize_royce_grant(raw: Dict[str, Any]) -> Grant:
    """
    Convert raw Royce scraper data to Grant schema v3.
    
    Produces the same output structure as all other normalizers,
    with empty/default values for any missing fields.
    """
    
    url = raw.get('url', '')
    title = raw.get('title', '')
    
    # Generate unique grant ID
    grant_id = _generate_grant_id(url, title)
    
    # Parse dates
    dates_data = raw.get('dates', {})
    opens_at = parse_royce_date(dates_data.get('opens'))
    closes_at = parse_royce_date(dates_data.get('closes'))
    project_start = parse_royce_date(dates_data.get('project_start'))
    project_end = parse_royce_date(dates_data.get('project_end'))
    
    # Determine status
    is_open = raw.get('is_open', True)  # Default to True if not specified
    if not is_open:
        # Explicitly marked as closed by scraper
        status = GrantStatus.CLOSED
    elif is_open and not closes_at:
        # Open with no closing date (rolling/ongoing)
        status = GrantStatus.OPEN
    else:
        # Infer from dates
        status = infer_status_from_dates(opens_at, closes_at)
    
    # Extract sections
    sections_data = raw.get('sections', {})
    eligibility_data = raw.get('eligibility', {})
    funding_data = raw.get('funding', {})
    
    # Get summary text
    summary_text = sections_data.get('summary', '')
    if not summary_text:
        summary_text = raw.get('meta_description', '')
    if not summary_text:
        summary_text = raw.get('full_text', '')[:1500]
    
    # Extract organisation types for eligibility
    org_types = eligibility_data.get('organisation_types', [])
    who_can_apply = []
    
    for org in org_types:
        who_can_apply.append(org)
    
    # Add requirements as who can apply
    requirements = eligibility_data.get('requirements', [])
    
    # Extract themes from scope section
    scope_text = sections_data.get('scope', '')
    themes = _extract_themes_from_scope(scope_text)
    
    # Determine opportunity type for tagging
    opportunity_type = raw.get('opportunity_type', 'Funding Call')
    
    # Build funding display string
    funding_display = _build_funding_display(funding_data)
    
    # Calculate project duration if we have dates
    duration_display = None
    duration_months = None
    if project_start and project_end:
        delta = project_end - project_start
        months = delta.days // 30
        if months > 0:
            duration_months = months
            duration_display = f"{months} months"
    
    # Extract documents
    documents = []
    for doc in raw.get('documents', [])[:20]:
        documents.append(SupportingDocument(
            title=doc.get('title', 'Document'),
            url=doc.get('url', ''),
            type=doc.get('type', 'PDF'),
        ))
    
    # Extract contacts
    contacts_data = raw.get('contacts', {})
    emails = contacts_data.get('emails', [])
    contacts_list = []
    for email in emails[:5]:
        contacts_list.append(Contact(email=email))
    
    # Build sections with all fields populated
    sections = GrantSections(
        summary=SummarySection(
            text=clean_html(summary_text)[:3000],
            html=None,
            opportunity_type=opportunity_type,
            programme_name='Henry Royce Institute',
            project_acronym=None,
            project_full_name=None,
            call_type=opportunity_type,
            extracted_at=datetime.now(timezone.utc),
        ),

        eligibility=EligibilitySection(
            text=clean_html(sections_data.get('eligibility', ''))[:3000],
            who_can_apply=who_can_apply,
            who_cannot_apply=[],
            lead_applicant_requirements=None,
            organisation_size=[],
            organisation_type=org_types,
            geographic_scope=eligibility_data.get('geographic_scope', 'UK'),
            eligible_countries=['UK'],
            uk_registered_required=True,
            partnership_required=_check_partnership_required(raw),
            partnership_details=None,
            min_partners=None,
            max_partners=_extract_max_partners(raw),
            international_partners_allowed=None,
            requirements_list=requirements,
            extracted_at=datetime.now(timezone.utc),
        ),

        scope=ScopeSection(
            text=clean_html(scope_text)[:3000],
            objectives=[],
            themes=themes,
            research_areas=['Advanced Materials', 'Materials Science'],
            in_scope=[],
            out_of_scope=[],
            trl_range=None,
            trl_min=None,
            trl_max=None,
            sectors=['Materials Science', 'Manufacturing', 'Energy', 'Healthcare'],
            topic_code=None,
            topic_description=None,
            action_type=None,
            extracted_at=datetime.now(timezone.utc),
        ),

        dates=DatesSection(
            opens_at=opens_at,
            closes_at=closes_at,
            deadline_time='17:00',  # Royce typically uses 5pm
            timezone='UK',
            deadline_dates=[closes_at] if closes_at else [],
            deadline_model='single' if closes_at else 'rolling',
            expected_start_date=project_start,
            project_duration=duration_display,
            project_duration_months_min=duration_months,
            project_duration_months_max=duration_months,
            expected_decision_date=None,
            key_dates_text=None,
            key_dates=[],
            extracted_at=datetime.now(timezone.utc),
        ),

        funding=FundingSection(
            text=clean_html(sections_data.get('funding', ''))[:1000],
            total_pot_gbp=funding_data.get('total_pot'),
            total_pot_eur=None,
            total_pot_display=funding_display,
            currency='GBP',
            per_project_min_gbp=funding_data.get('per_project_min'),
            per_project_max_gbp=funding_data.get('per_project_max'),
            per_project_display=_format_per_project(funding_data),
            typical_project_size=None,
            funding_rate=None,
            funding_rate_by_org_type=None,
            match_funding_required=None,
            match_funding_details=None,
            expected_awards=None,
            competition_type=CompetitionType.GRANT,
            extracted_at=datetime.now(timezone.utc),
        ),

        how_to_apply=HowToApplySection(
            text=clean_html(sections_data.get('how_to_apply', ''))[:2000],
            portal_name='Royce Application Portal',
            portal_url=raw.get('apply_url'),
            apply_url=raw.get('apply_url'),
            registration_required=True,
            steps=[],
            documents_required=[],
            application_questions=[],
            word_limits=None,
            page_limits=None,
            submission_format=None,
            extracted_at=datetime.now(timezone.utc),
        ),

        assessment=AssessmentSection(
            text=clean_html(sections_data.get('assessment', ''))[:1500],
            criteria=[],
            criteria_weighted=None,
            process_description=None,
            stages=[],
            interview_required=None,
            interview_details=None,
            guidance_text=None,
            extracted_at=datetime.now(timezone.utc),
        ),

        supporting_info=SupportingInfoSection(
            text=None,
            documents=documents,
            webinars=[],
            faqs=[],
            related_links=[],
            extracted_at=datetime.now(timezone.utc),
        ),

        contacts=ContactsSection(
            text=None,
            contacts=contacts_list,
            helpdesk_email=emails[0] if emails else 'grants@royce.ac.uk',
            helpdesk_phone=None,
            helpdesk_url='https://www.royce.ac.uk/contact/',
            extracted_at=datetime.now(timezone.utc),
        ),
    )

    # Build programme info
    programme = ProgrammeInfo(
        code=_extract_programme_code(url),
        name=opportunity_type,
        funder='Henry Royce Institute',
        nihr_programme=None,
        competition_code=None,
        framework_programme=None,
        call_id=None,
        call_title=title,
        work_programme=None,
        grant_agreement_number=None,
        eureka_programme=None,
        partner_country=None,
    )

    # Generate tags
    tags = _generate_tags(raw, themes, opportunity_type)

    # Use UNIVERSAL source (or add ROYCE to GrantSource enum)
    try:
        source = GrantSource.ROYCE
    except AttributeError:
        source = GrantSource.UNIVERSAL

    return Grant(
        grant_id=grant_id,
        source=source,
        external_id=_extract_external_id(url),
        title=title[:500],
        url=url,
        status=status,
        is_active=(status == GrantStatus.OPEN),
        sections=sections,
        programme=programme,
        tags=tags,
        raw=raw,
        processing=ProcessingInfo(
            scraped_at=_parse_datetime(raw.get('scraped_at')),
            last_checked_at=None,
            normalized_at=datetime.now(timezone.utc),
            enriched_at=None,
            embedded_at=None,
            sections_extracted=_get_extracted_sections(raw),
            scraper_version="1.0",
            schema_version="3.0",
        ),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def _generate_grant_id(url: str, title: str) -> str:
    """Generate a unique grant ID from URL."""
    # Extract meaningful path component
    path = url.replace('https://www.royce.ac.uk/', '').rstrip('/')
    
    if path:
        # Clean path for ID
        slug = path.replace('/', '_')
        slug = re.sub(r'[^a-zA-Z0-9_-]', '', slug)
        return f"royce_{slug}"[:80]
    else:
        # Fall back to hash
        url_hash = hashlib.md5(url.encode()).hexdigest()[:10]
        return f"royce_{url_hash}"


def _extract_external_id(url: str) -> str:
    """Extract external ID from URL."""
    path = url.replace('https://www.royce.ac.uk/', '').rstrip('/')
    return path.replace('/', '_')[:100]


def _extract_programme_code(url: str) -> Optional[str]:
    """Extract programme code from URL."""
    url_lower = url.lower()
    
    if 'icp' in url_lower:
        # Extract ICP round number
        match = re.search(r'icp(\d+)', url_lower)
        if match:
            return f"ICP{match.group(1)}"
        return 'ICP'
    
    if 'access-scheme' in url_lower:
        return 'ACCESS'
    
    if 'proof-of-market' in url_lower:
        return 'POM'
    
    return None


def _extract_themes_from_scope(scope_text: str) -> List[str]:
    """Extract themes from scope text."""
    themes = []
    
    theme_keywords = [
        'Energy Solutions',
        'Future Healthcare',
        'Structural Innovations',
        'Advanced Surface Technologies',
        'Next-Generation Electronics',
        'Consumer Products',
        'Sustainability',
        'Materials 4.0',
        'Battery',
        'Hydrogen',
        'Nuclear',
        'Biocompatible',
        'Composites',
        'Ceramics',
        'Polymers',
        'Electronics',
        'Quantum',
    ]
    
    scope_lower = scope_text.lower() if scope_text else ''
    
    for theme in theme_keywords:
        if theme.lower() in scope_lower:
            themes.append(theme)
    
    return themes[:15]


def _build_funding_display(funding_data: Dict) -> str:
    """Build human-readable funding display string."""
    parts = []
    
    total_pot = funding_data.get('total_pot')
    per_min = funding_data.get('per_project_min')
    per_max = funding_data.get('per_project_max')
    
    if total_pot:
        parts.append(f"Total: £{_format_number(total_pot)}")
    
    if per_min and per_max:
        parts.append(f"£{_format_number(per_min)} - £{_format_number(per_max)} per project")
    elif per_max:
        parts.append(f"Up to £{_format_number(per_max)} per project")
    
    return ' | '.join(parts) if parts else ''


def _format_per_project(funding_data: Dict) -> Optional[str]:
    """Format per-project funding amount."""
    per_min = funding_data.get('per_project_min')
    per_max = funding_data.get('per_project_max')
    
    if per_min and per_max:
        return f"£{_format_number(per_min)} - £{_format_number(per_max)}"
    elif per_max:
        return f"Up to £{_format_number(per_max)}"
    
    return None


def _format_number(n: int) -> str:
    """Format a number with appropriate suffix."""
    if not n:
        return '0'
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    elif n >= 1_000:
        return f"{n:,}"
    return str(n)


def _check_partnership_required(raw: Dict) -> bool:
    """Check if partnership is required."""
    full_text = raw.get('full_text', '').lower()
    
    partnership_indicators = [
        'must include at least one',
        'collaboration',
        'collaborative',
        'partnership',
        'partner organisation',
    ]
    
    for indicator in partnership_indicators:
        if indicator in full_text:
            return True
    
    return False


def _extract_max_partners(raw: Dict) -> Optional[int]:
    """Extract maximum number of partners allowed."""
    full_text = raw.get('full_text', '')
    
    patterns = [
        r'no more than (\d+) partners',
        r'maximum of (\d+) (?:partners|organisations)',
        r'comprise no more than (\d+)',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, full_text, re.IGNORECASE)
        if match:
            return int(match.group(1))
    
    return None


def _generate_tags(raw: Dict, themes: List[str], opportunity_type: str) -> List[str]:
    """Generate searchable tags."""
    tags = ['royce', 'henry_royce_institute', 'materials', 'advanced_materials', 'uk']
    
    # Add opportunity type as tag
    type_tag = opportunity_type.lower().replace(' ', '_')
    tags.append(type_tag)
    
    # Add themes
    for theme in themes[:10]:
        theme_tag = theme.lower().replace(' ', '_')
        tags.append(theme_tag)
    
    # Add organisation types from eligibility
    eligibility = raw.get('eligibility', {})
    for org in eligibility.get('organisation_types', []):
        org_tag = org.lower().replace(' ', '_').replace('/', '_')
        tags.append(org_tag)
    
    return list(set(tags))


def _get_extracted_sections(raw: Dict) -> List[str]:
    """List successfully extracted sections."""
    extracted = []
    sections = raw.get('sections', {})
    
    if sections.get('summary') or raw.get('full_text'):
        extracted.append('summary')
    if sections.get('eligibility'):
        extracted.append('eligibility')
    if sections.get('scope'):
        extracted.append('scope')
    if raw.get('dates', {}).get('closes') or raw.get('dates', {}).get('opens'):
        extracted.append('dates')
    if raw.get('funding', {}).get('total_pot') or raw.get('funding', {}).get('per_project_max'):
        extracted.append('funding')
    if sections.get('how_to_apply') or raw.get('apply_url'):
        extracted.append('how_to_apply')
    if sections.get('assessment'):
        extracted.append('assessment')
    if raw.get('documents'):
        extracted.append('supporting_info')
    if raw.get('contacts', {}).get('emails'):
        extracted.append('contacts')
    
    return extracted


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
