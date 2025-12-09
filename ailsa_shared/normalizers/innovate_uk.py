"""
Innovate UK Grant Normalizer - Production Ready

Converts raw scraped data from Innovate UK competitions into normalized Grant objects.
Handles the comprehensive field structure from the IFS scraper.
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
from ..mongodb_client import clean_html, parse_date, parse_money, infer_status_from_dates

from .extractors import (
    extract_who_can_apply,
    extract_sectors,
    extract_themes,
    extract_trl_range,
    extract_funding_amount,
    extract_partnership_required,
    extract_deadline_time,
    extract_deadline_model,
    extract_assessment_criteria,
    extract_project_duration,
)


def normalize_innovate_uk_grant(raw: Dict[str, Any]) -> Grant:
    """
    Convert raw Innovate UK scraped data to Grant schema v3.
    
    Handles both old format (basic tabs) and new format (comprehensive extraction).
    """
    # Parse dates - support multiple field name conventions
    opens_at = parse_date(
        raw.get('opens_date') or 
        raw.get('opens_at') or 
        raw.get('opening_date')
    )
    closes_at = parse_date(
        raw.get('closes_date') or 
        raw.get('closes_at') or 
        raw.get('closing_date')
    )
    status = infer_status_from_dates(opens_at, closes_at, raw.get('status'))

    # Generate grant ID
    external_id = (
        raw.get('external_id') or 
        raw.get('competition_id') or 
        _extract_id_from_url(raw.get('url', ''))
    )
    grant_id = f"innovate_uk_{external_id}" if external_id else f"innovate_uk_{hash(raw.get('url', ''))}"

    # Detect competition type
    comp_type = _detect_competition_type(raw)

    # Build combined text for extraction
    summary_text = raw.get('summary') or raw.get('summary_text') or raw.get('search_summary', '')
    description_text = raw.get('description', '')
    eligibility_text = raw.get('who_can_apply') or raw.get('eligibility_text') or raw.get('eligibility', '')
    scope_text = raw.get('your_project') or raw.get('scope_text', '')
    funding_text = raw.get('funding_details') or raw.get('funding_type', '')
    how_to_apply_text = raw.get('before_you_start', '') + '\n' + raw.get('application_questions', '')
    dates_text = raw.get('key_dates_text', '')
    
    combined_text = f"{summary_text} {description_text} {eligibility_text} {scope_text}"

    # Extract structured fields
    who_can_apply = extract_who_can_apply(eligibility_text)
    sectors = extract_sectors(scope_text + description_text)
    themes = extract_themes(combined_text)
    trl_min, trl_max = extract_trl_range(combined_text)
    total_amount, total_display = extract_funding_amount(combined_text)
    partnership_required = extract_partnership_required(eligibility_text)
    deadline_time = extract_deadline_time(raw.get('closes_date', ''))
    deadline_model = extract_deadline_model(dates_text or raw.get('dates_text', ''))

    # Extract per-project funding
    project_amount, project_display = _extract_project_funding(raw)

    # Extract duration
    duration_min, duration_max, duration_display = extract_project_duration(
        raw.get('project_size', '') + scope_text + dates_text
    )

    # Parse key dates if available
    key_dates = raw.get('key_dates', [])
    key_dates_text = _format_key_dates(key_dates) if key_dates else dates_text

    # Build sections
    sections = GrantSections(
        summary=SummarySection(
            text=clean_html(summary_text or description_text),
            html=raw.get('summary_html'),
            extracted_at=datetime.now(timezone.utc),
        ),

        eligibility=EligibilitySection(
            text=clean_html(eligibility_text),
            who_can_apply=who_can_apply,
            geographic_scope="UK",
            uk_registered_required=True,
            partnership_required=partnership_required,
            lead_applicant_requirements=raw.get('lead_applicant'),
            partnership_details=raw.get('partners'),
            extracted_at=datetime.now(timezone.utc),
        ),

        scope=ScopeSection(
            text=clean_html(scope_text or description_text),
            themes=themes,
            sectors=sectors,
            trl_min=trl_min,
            trl_max=trl_max,
            trl_range=f"TRL {trl_min}-{trl_max}" if trl_min and trl_max else None,
            out_of_scope=_extract_out_of_scope(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        dates=DatesSection(
            opens_at=opens_at,
            closes_at=closes_at,
            deadline_time=deadline_time,
            timezone="UK",
            deadline_model=deadline_model,
            project_duration=duration_display or raw.get('project_size'),
            project_duration_months_min=duration_min,
            project_duration_months_max=duration_max,
            key_dates_text=key_dates_text,
            key_dates=key_dates,
            extracted_at=datetime.now(timezone.utc),
        ),

        funding=FundingSection(
            text=clean_html(funding_text),
            total_pot_gbp=total_amount,
            total_pot_display=total_display,
            per_project_max_gbp=project_amount,
            per_project_display=project_display,
            typical_project_size=raw.get('project_size'),
            competition_type=comp_type,
            currency="GBP",
            match_funding_details=raw.get('subsidy_info'),
            extracted_at=datetime.now(timezone.utc),
        ),

        how_to_apply=HowToApplySection(
            text=clean_html(how_to_apply_text or raw.get('how_to_apply_text', '')),
            portal_name="Innovation Funding Service",
            portal_url=raw.get('url'),
            apply_url=raw.get('url'),
            extracted_at=datetime.now(timezone.utc),
        ),

        assessment=AssessmentSection(
            text=clean_html(raw.get('application_rules', '')),
            criteria=extract_assessment_criteria(how_to_apply_text),
            extracted_at=datetime.now(timezone.utc),
        ),

        supporting_info=SupportingInfoSection(
            text=clean_html(raw.get('background_info') or raw.get('supporting_information_text', '')),
            documents=_extract_documents(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        contacts=ContactsSection(
            text=raw.get('contact_info', ''),
            helpdesk_email=raw.get('contact_email') or "support@iuk.ukri.org",
            extracted_at=datetime.now(timezone.utc),
        ),
    )

    # Build grant
    return Grant(
        grant_id=grant_id,
        source=GrantSource.INNOVATE_UK,
        external_id=external_id,
        title=raw.get('title', ''),
        url=raw.get('url', ''),
        status=status,
        is_active=(status == GrantStatus.OPEN),
        sections=sections,
        programme=ProgrammeInfo(
            funder="UKRI / Innovate UK",
            competition_code=external_id,
            name=raw.get('funding_type'),
        ),
        tags=_generate_tags(raw, comp_type, themes, sectors),
        raw=raw,
        processing=ProcessingInfo(
            scraped_at=_parse_scraped_at(raw.get('scraped_at')),
            normalized_at=datetime.now(timezone.utc),
            sections_extracted=_get_extracted_sections(raw),
            scraper_version="4.0",
            schema_version="3.0",
        ),
    )


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def _extract_id_from_url(url: str) -> str:
    """Extract competition ID from URL."""
    match = re.search(r'/competition/(\d+)', url)
    return match.group(1) if match else ''


def _detect_competition_type(raw: Dict) -> CompetitionType:
    """Detect if grant, loan, or prize."""
    text = (raw.get('title', '') + raw.get('summary', '') + raw.get('funding_type', '')).lower()

    if 'loan' in text:
        return CompetitionType.LOAN
    elif 'prize' in text or 'award' in text:
        return CompetitionType.PRIZE
    elif 'contract' in text:
        return CompetitionType.CONTRACT
    elif 'subsidy' in text:
        return CompetitionType.SUBSIDY
    return CompetitionType.GRANT


def _extract_project_funding(raw: Dict) -> tuple:
    """Extract per-project funding amount."""
    text = (
        raw.get('summary', '') + 
        raw.get('project_size', '') + 
        raw.get('scope_text', '') +
        raw.get('funding_details', '')
    )

    patterns = [
        r'projects? (?:of |up to )?(£[\d,.]+ ?(?:k|thousand|million|m)?)',
        r'up to (£[\d,.]+ ?(?:k|thousand|million|m)?) per project',
        r'(£[\d,.]+ ?(?:k|thousand|million|m)?) per project',
        r'grant of up to (£[\d,.]+ ?(?:k|thousand|million|m)?)',
        r'funding request (?:of |up to )?(£[\d,.]+ ?(?:k|thousand|million|m)?)',
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            display = match.group(1)
            amount = parse_money(display)
            return amount, display

    return None, None


def _extract_out_of_scope(raw: Dict) -> List[str]:
    """Extract what projects won't be funded."""
    text = raw.get('projects_not_funded', '')
    if not text:
        return []
    
    items = []
    for line in text.split('\n'):
        line = line.strip()
        if line and len(line) > 10 and len(line) < 500:
            # Clean up bullet points
            clean_line = re.sub(r'^[-•*]\s*', '', line)
            if clean_line:
                items.append(clean_line)
    
    return items[:15]  # Limit to 15 items


def _format_key_dates(key_dates: List[Dict]) -> str:
    """Format key dates list into text."""
    if not key_dates:
        return ""
    
    lines = []
    for item in key_dates:
        date = item.get('date', '')
        event = item.get('event', '')
        if date and event:
            lines.append(f"{date}: {event}")
    
    return '\n'.join(lines)


def _extract_documents(raw: Dict) -> List[SupportingDocument]:
    """Extract supporting documents from raw data."""
    documents = []

    for doc in raw.get('documents', []):
        documents.append(SupportingDocument(
            title=doc.get('title', 'Document'),
            url=doc.get('url', ''),
            type=doc.get('type'),
            description=doc.get('description'),
        ))

    return documents


def _generate_tags(raw: Dict, comp_type: CompetitionType, themes: List[str], sectors: List[str]) -> List[str]:
    """Generate searchable tags."""
    tags = ['innovate_uk', 'ukri', 'uk']

    if comp_type:
        tags.append(comp_type.value)

    tags.extend([t.lower().replace(' ', '_') for t in themes])
    tags.extend([s.lower().replace(' ', '_') for s in sectors])

    # Add funding type as tag
    funding_type = raw.get('funding_type', '')
    if funding_type:
        tags.append(funding_type.lower().replace(' ', '_')[:30])

    return list(set(tags))


def _get_extracted_sections(raw: Dict) -> List[str]:
    """List successfully extracted sections."""
    sections = []

    if raw.get('summary') or raw.get('summary_text') or raw.get('description'):
        sections.append('summary')
    if raw.get('who_can_apply') or raw.get('eligibility_text'):
        sections.append('eligibility')
    if raw.get('your_project') or raw.get('scope_text'):
        sections.append('scope')
    if raw.get('opens_date') or raw.get('closes_date') or raw.get('key_dates'):
        sections.append('dates')
    if raw.get('funding_details') or raw.get('funding_type'):
        sections.append('funding')
    if raw.get('before_you_start') or raw.get('how_to_apply_text'):
        sections.append('how_to_apply')
    if raw.get('application_rules'):
        sections.append('assessment')
    if raw.get('background_info') or raw.get('supporting_information_text'):
        sections.append('supporting_info')
    if raw.get('contact_info') or raw.get('contact_email'):
        sections.append('contacts')

    return sections


def _parse_scraped_at(value) -> Optional[datetime]:
    """Parse scraped_at which might be string or datetime."""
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
