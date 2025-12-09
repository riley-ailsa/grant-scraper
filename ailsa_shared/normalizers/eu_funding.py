"""
EU Funding Normalizer - Production Ready

Converts raw scraped data from EU funding portals (Horizon Europe, Digital Europe)
into normalized Grant objects.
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
from ..mongodb_client import clean_html, parse_date, infer_status_from_dates, convert_eur_to_gbp

from .extractors import (
    extract_sectors,
    extract_themes,
    extract_funding_amount_eur,
    extract_eligible_countries,
    extract_who_can_apply,
)


def normalize_eu_grant(raw: Dict[str, Any]) -> Grant:
    """Convert raw EU funding data to Grant schema v3."""
    
    # Determine source (Horizon Europe or Digital Europe)
    framework = raw.get('framework_programme', '')
    if 'digital' in framework.lower():
        source = GrantSource.DIGITAL_EUROPE
    else:
        source = GrantSource.HORIZON_EUROPE

    # Parse dates
    opens_at = parse_date(raw.get('opening_date') or raw.get('opens_at'))
    closes_at = parse_date(raw.get('deadline') or raw.get('closes_at') or raw.get('closing_date'))
    status = _determine_eu_status(raw, opens_at, closes_at)

    # Generate grant ID using unique_id (ccm2_id for cascade calls, topic_id otherwise)
    unique_id = raw.get('unique_id') or raw.get('ccm2_id') or raw.get('topic_id') or raw.get('identifier', '')
    external_id = unique_id.replace('/', '_').replace(' ', '_')
    grant_id = f"{source.value}_{external_id}" if external_id else f"{source.value}_{hash(raw.get('url', ''))}"

    # Also store the topic_id separately for reference
    topic_id = raw.get('topic_id') or raw.get('identifier', '')

    # Extract funding amounts - handle integer, float, and numeric string formats
    budget_raw = raw.get('budget') or raw.get('total_budget')
    funding_eur = None
    funding_display = None

    # Try to parse as number first (int, float, or numeric string like "1245000000")
    budget_num = None
    if isinstance(budget_raw, (int, float)):
        budget_num = budget_raw
    elif isinstance(budget_raw, str):
        # Try to parse numeric string
        try:
            budget_num = float(budget_raw.replace(',', '').strip())
        except (ValueError, AttributeError):
            pass

    if budget_num and budget_num > 0:
        # EU API often returns budget as number (e.g., 1245000000)
        funding_eur = int(budget_num)
        # Format for display
        if funding_eur >= 1_000_000_000:
            funding_display = f"€{funding_eur / 1_000_000_000:.1f} billion"
        elif funding_eur >= 1_000_000:
            funding_display = f"€{funding_eur / 1_000_000:.1f} million"
        else:
            funding_display = f"€{funding_eur:,}"
    elif budget_raw:
        # Try string extraction for text formats like "€50 million"
        budget_str = str(budget_raw)
        funding_eur, funding_display = extract_funding_amount_eur(budget_str)

    funding_gbp = convert_eur_to_gbp(funding_eur) if funding_eur else None

    # Extract text fields
    description = raw.get('description') or raw.get('objective', '')
    conditions = raw.get('conditions') or raw.get('eligibility_conditions', '')
    
    # Detect action type and competition type
    action_type = raw.get('action_type', '')
    comp_type = _detect_eu_competition_type(raw)

    # Extract structured fields
    sectors = extract_sectors(description)
    themes = extract_themes(description)
    countries = extract_eligible_countries(conditions)
    who_can_apply = extract_who_can_apply(conditions + ' ' + description)

    # Build sections
    sections = GrantSections(
        summary=SummarySection(
            text=clean_html(description)[:2000],
            project_acronym=raw.get('acronym'),
            project_full_name=raw.get('title'),
            extracted_at=datetime.now(timezone.utc),
        ),

        eligibility=EligibilitySection(
            text=clean_html(conditions),
            who_can_apply=who_can_apply if who_can_apply else None,
            eligible_countries=countries if countries else ['EU Member States', 'Associated Countries'],
            geographic_scope="EU/International",
            partnership_required=_is_consortium_required(raw),
            min_partners=_extract_min_partners(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        scope=ScopeSection(
            text=clean_html(raw.get('scope') or raw.get('destination') or description),
            themes=themes or raw.get('keywords', []),
            sectors=sectors,
            topic_code=topic_id,
            topic_description=raw.get('destination_details') or raw.get('topic_title'),
            action_type=action_type or raw.get('type_of_action'),
            extracted_at=datetime.now(timezone.utc),
        ),

        dates=DatesSection(
            opens_at=opens_at,
            closes_at=closes_at,
            deadline_time=raw.get('deadline_time'),
            timezone="Brussels (CET/CEST)",
            deadline_model=raw.get('deadline_model') or _detect_deadline_model(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        funding=FundingSection(
            text=funding_display or str(budget_raw) if budget_raw else '',
            total_pot_eur=funding_eur,
            total_pot_gbp=funding_gbp,
            total_pot_display=funding_display,
            currency="EUR",
            funding_rate=raw.get('funding_rate'),
            competition_type=comp_type,
            extracted_at=datetime.now(timezone.utc),
        ),

        how_to_apply=HowToApplySection(
            text=clean_html(raw.get('submission_procedure', '')),
            portal_name="EU Funding & Tenders Portal",
            portal_url="https://ec.europa.eu/info/funding-tenders/opportunities/portal/",
            apply_url=raw.get('url'),
            extracted_at=datetime.now(timezone.utc),
        ),

        assessment=AssessmentSection(
            text=clean_html(raw.get('evaluation_procedure', '')),
            criteria=_extract_eu_criteria(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        supporting_info=SupportingInfoSection(
            documents=_extract_eu_documents(raw),
            extracted_at=datetime.now(timezone.utc),
        ),

        contacts=ContactsSection(
            helpdesk_url="https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/support/helpdesks",
            extracted_at=datetime.now(timezone.utc),
        ),
    )

    # Programme info
    programme = ProgrammeInfo(
        funder="European Commission",
        framework_programme=framework,
        call_id=raw.get('call_identifier') or raw.get('call_id'),
        call_title=raw.get('call_title'),
        work_programme=raw.get('work_programme') or raw.get('programme_name'),
    )

    return Grant(
        grant_id=grant_id,
        source=source,
        external_id=topic_id,
        title=raw.get('title', ''),
        url=raw.get('url', ''),
        status=status,
        is_active=(status == GrantStatus.OPEN),
        sections=sections,
        programme=programme,
        tags=_generate_eu_tags(raw, source, themes, sectors, action_type),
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

def _determine_eu_status(raw: Dict, opens_at: datetime, closes_at: datetime) -> GrantStatus:
    """Determine EU grant status."""
    status_text = raw.get('status', '').lower()
    
    if 'open' in status_text:
        return GrantStatus.OPEN
    elif 'closed' in status_text:
        return GrantStatus.CLOSED
    elif 'forthcoming' in status_text or 'upcoming' in status_text:
        return GrantStatus.FORTHCOMING
    
    return infer_status_from_dates(opens_at, closes_at)


def _detect_eu_competition_type(raw: Dict) -> CompetitionType:
    """Detect competition type from EU action type."""
    action_type = raw.get('action_type', '').upper()
    
    if 'CSA' in action_type:
        return CompetitionType.GRANT  # Coordination and Support Actions
    elif 'IA' in action_type:
        return CompetitionType.GRANT  # Innovation Actions
    elif 'RIA' in action_type:
        return CompetitionType.GRANT  # Research and Innovation Actions
    elif 'CASCADE' in action_type or 'FSTP' in action_type:
        return CompetitionType.CASCADE  # Financial Support to Third Parties
    
    return CompetitionType.GRANT


def _is_consortium_required(raw: Dict) -> bool:
    """Check if consortium is required."""
    conditions = (raw.get('conditions', '') + raw.get('eligibility_conditions', '')).lower()
    
    if 'single applicant' in conditions or 'mono-beneficiary' in conditions:
        return False
    if 'consortium' in conditions or 'at least 3' in conditions:
        return True
    
    return True  # Default for EU is consortium required


def _extract_min_partners(raw: Dict) -> Optional[int]:
    """Extract minimum number of partners required."""
    conditions = (raw.get('conditions', '') + raw.get('eligibility_conditions', '')).lower()
    
    match = re.search(r'at least (\d+)', conditions)
    if match:
        return int(match.group(1))
    
    match = re.search(r'minimum of (\d+)', conditions)
    if match:
        return int(match.group(1))
    
    return 3  # Default for most EU calls


def _detect_deadline_model(raw: Dict) -> str:
    """Detect deadline model."""
    if raw.get('deadline_dates') and len(raw.get('deadline_dates', [])) > 1:
        return "multiple-cutoff"
    if raw.get('is_continuous'):
        return "continuous"
    return "single-stage"


def _extract_eu_criteria(raw: Dict) -> List[str]:
    """Extract evaluation criteria."""
    criteria = []
    
    # Standard Horizon Europe criteria
    eval_text = raw.get('evaluation_procedure', '').lower()
    
    if 'excellence' in eval_text:
        criteria.append('Excellence')
    if 'impact' in eval_text:
        criteria.append('Impact')
    if 'implementation' in eval_text:
        criteria.append('Implementation')
    
    # If nothing found, use defaults
    if not criteria:
        criteria = ['Excellence', 'Impact', 'Implementation']
    
    return criteria


def _extract_eu_documents(raw: Dict) -> List[SupportingDocument]:
    """Extract supporting documents."""
    documents = []
    
    for doc in raw.get('documents', []):
        documents.append(SupportingDocument(
            title=doc.get('title', 'Document'),
            url=doc.get('url', ''),
            type=doc.get('type', 'PDF'),
        ))
    
    return documents


def _generate_eu_tags(
    raw: Dict,
    source: GrantSource,
    themes: List[str],
    sectors: List[str],
    action_type: str
) -> List[str]:
    """Generate searchable tags."""
    tags = ['eu', 'european', source.value.replace('_', ' ')]
    
    if action_type:
        tags.append(action_type.lower())
    
    tags.extend([t.lower().replace(' ', '_') for t in themes])
    tags.extend([s.lower().replace(' ', '_') for s in sectors])
    
    # Add programme-specific tags
    call_id = raw.get('call_id', '')
    if 'HORIZON' in call_id.upper():
        tags.append('horizon_europe')
    if 'DIGITAL' in call_id.upper():
        tags.append('digital_europe')
    
    return list(set(tags))


def _get_extracted_sections(raw: Dict) -> List[str]:
    """List successfully extracted sections."""
    sections = []
    
    if raw.get('description') or raw.get('objective'):
        sections.append('summary')
    if raw.get('conditions') or raw.get('eligibility_conditions'):
        sections.append('eligibility')
    if raw.get('scope') or raw.get('description'):
        sections.append('scope')
    if raw.get('deadline') or raw.get('opening_date'):
        sections.append('dates')
    if raw.get('budget') or raw.get('total_budget'):
        sections.append('funding')
    if raw.get('submission_procedure'):
        sections.append('how_to_apply')
    if raw.get('evaluation_procedure'):
        sections.append('assessment')
    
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
