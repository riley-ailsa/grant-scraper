"""
Universal Grant Normalizer - Production Ready

Converts raw scraped data from any funding source into normalized Grant objects.
Produces identical output structure to NIHR, Innovate UK, EU, and Eureka normalizers.
"""

import re
import hashlib
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List
from urllib.parse import urlparse

from ..models import (
    Grant, GrantSource, GrantStatus, GrantSections,
    SummarySection, EligibilitySection, ScopeSection,
    DatesSection, FundingSection, HowToApplySection,
    AssessmentSection, SupportingInfoSection, ContactsSection,
    SupportingDocument, Contact, ProgrammeInfo, ProcessingInfo, CompetitionType,
    ApplicationQuestion,
)
from ..mongodb_client import clean_html, parse_date, infer_status_from_dates

from .extractors import (
    extract_who_can_apply,
    extract_sectors,
    extract_themes,
    extract_funding_amount,
    extract_eligible_countries,
    extract_partnership_required,
    extract_project_duration,
    extract_assessment_criteria,
)


def normalize_universal_grant(raw: Dict[str, Any]) -> Grant:
    """
    Convert raw universal scraper data to Grant schema v3.
    
    Produces the same output structure as all other normalizers,
    with empty/default values for any missing fields.
    """
    
    # Generate unique grant ID from URL
    url = raw.get('url', '')
    grant_id = _generate_grant_id(url, raw.get('title', ''))
    
    # Parse dates
    dates_data = raw.get('dates', {})
    opens_at = parse_date(dates_data.get('opens') or raw.get('opening_date'))
    closes_at = parse_date(dates_data.get('closes') or raw.get('closing_date'))
    status = infer_status_from_dates(opens_at, closes_at)
    
    # Extract sections from raw data
    sections_data = raw.get('sections', {})
    
    # Combine text sources for extraction
    full_text = raw.get('full_text', '')
    summary_text = sections_data.get('summary', '')
    eligibility_text = sections_data.get('eligibility', '')
    scope_text = sections_data.get('scope', '')
    funding_text = sections_data.get('funding', '')
    how_to_apply_text = sections_data.get('how_to_apply', '')
    assessment_text = sections_data.get('assessment', '')
    contacts_text = sections_data.get('contacts', '')
    
    # If no sections extracted, use full text for summary
    if not summary_text and full_text:
        summary_text = full_text[:2000]
    
    # Also use meta description as fallback
    if not summary_text:
        summary_text = raw.get('meta_description') or raw.get('og_description', '')
    
    # Extract structured fields
    who_can_apply = extract_who_can_apply(eligibility_text or full_text)
    sectors = extract_sectors(scope_text or summary_text or full_text)
    themes = raw.get('themes', []) or extract_themes(scope_text or summary_text or full_text)
    
    # Extract funding amounts
    funding_data = raw.get('funding', {})
    total_pot = funding_data.get('total_pot')
    per_project_min = funding_data.get('per_project_min')
    per_project_max = funding_data.get('per_project_max')
    currency = funding_data.get('currency', 'GBP')
    
    # Try LLM-extracted eligibility if available
    llm_eligibility = raw.get('llm_eligibility', {})
    if llm_eligibility.get('who_can_apply') and not who_can_apply:
        who_can_apply = llm_eligibility['who_can_apply']
    
    geographic_scope = llm_eligibility.get('geographic_scope') or _infer_geographic_scope(raw)
    
    # Extract partnership requirements
    partnership_required = extract_partnership_required(eligibility_text or full_text)
    
    # Extract project duration
    duration_min, duration_max, duration_display = extract_project_duration(
        scope_text or full_text
    )
    
    # Extract assessment criteria
    criteria = extract_assessment_criteria(assessment_text or full_text)
    
    # Extract contacts
    contacts_data = raw.get('contacts', {})
    contacts_list = []
    emails_list = contacts_data.get('emails', []) or []
    phones_list = contacts_data.get('phones', []) or []
    
    for email in emails_list[:3]:
        contacts_list.append(Contact(email=email))
    
    helpdesk_email = emails_list[0] if emails_list else None
    helpdesk_phone = phones_list[0] if phones_list else None
    
    # Extract documents
    documents = []
    for doc in raw.get('documents', [])[:20]:
        documents.append(SupportingDocument(
            title=doc.get('title', 'Document'),
            url=doc.get('url', ''),
            type=doc.get('type', 'PDF'),
        ))
    
    # Detect competition type
    comp_type = _detect_competition_type(full_text, raw.get('title', ''))
    
    # Build funding display string
    funding_display = _build_funding_display(total_pot, per_project_max, currency)
    
    # Build sections with all fields populated (even if empty)
    sections = GrantSections(
        summary=SummarySection(
            text=clean_html(summary_text)[:3000] if summary_text else '',
            html=None,
            opportunity_type=None,
            programme_name=raw.get('funder_name'),
            project_acronym=None,
            project_full_name=None,
            call_type=None,
            extracted_at=datetime.now(timezone.utc),
        ),

        eligibility=EligibilitySection(
            text=clean_html(eligibility_text)[:3000] if eligibility_text else '',
            who_can_apply=who_can_apply if who_can_apply else [],
            who_cannot_apply=[],
            lead_applicant_requirements=None,
            organisation_size=[],
            organisation_type=[],
            geographic_scope=geographic_scope,
            eligible_countries=extract_eligible_countries(eligibility_text or full_text),
            uk_registered_required=None,
            partnership_required=partnership_required,
            partnership_details=None,
            min_partners=None,
            max_partners=None,
            international_partners_allowed=None,
            requirements_list=llm_eligibility.get('requirements', []),
            extracted_at=datetime.now(timezone.utc),
        ),

        scope=ScopeSection(
            text=clean_html(scope_text)[:3000] if scope_text else '',
            objectives=[],
            themes=themes,
            research_areas=[],
            in_scope=[],
            out_of_scope=[],
            trl_range=None,
            trl_min=None,
            trl_max=None,
            sectors=sectors,
            topic_code=None,
            topic_description=None,
            action_type=None,
            extracted_at=datetime.now(timezone.utc),
        ),

        dates=DatesSection(
            opens_at=opens_at,
            closes_at=closes_at,
            deadline_time=None,
            timezone='UK',
            deadline_dates=[closes_at] if closes_at else [],
            deadline_model=None,
            expected_start_date=None,
            project_duration=duration_display,
            project_duration_months_min=duration_min,
            project_duration_months_max=duration_max,
            expected_decision_date=None,
            key_dates_text=None,
            key_dates=[],
            extracted_at=datetime.now(timezone.utc),
        ),

        funding=FundingSection(
            text=clean_html(funding_text)[:1000] if funding_text else '',
            total_pot_gbp=total_pot if currency == 'GBP' else None,
            total_pot_eur=total_pot if currency == 'EUR' else None,
            total_pot_display=funding_display,
            currency=currency,
            per_project_min_gbp=per_project_min if currency == 'GBP' else None,
            per_project_max_gbp=per_project_max if currency == 'GBP' else None,
            per_project_display=_format_amount(per_project_max, currency) if per_project_max else None,
            typical_project_size=None,
            funding_rate=None,
            funding_rate_by_org_type=None,
            match_funding_required=None,
            match_funding_details=None,
            expected_awards=None,
            competition_type=comp_type,
            extracted_at=datetime.now(timezone.utc),
        ),

        how_to_apply=HowToApplySection(
            text=clean_html(how_to_apply_text)[:2000] if how_to_apply_text else '',
            portal_name=raw.get('funder_name'),
            portal_url=raw.get('url'),
            apply_url=raw.get('apply_url'),
            registration_required=None,
            steps=[],
            documents_required=[],
            application_questions=_parse_application_questions(raw.get('application_questions', [])),
            word_limits=None,
            page_limits=None,
            submission_format=None,
            extracted_at=datetime.now(timezone.utc),
        ),

        assessment=AssessmentSection(
            text=clean_html(assessment_text)[:2000] if assessment_text else '',
            criteria=criteria,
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
            text=clean_html(contacts_text)[:1000] if contacts_text else '',
            contacts=contacts_list,
            helpdesk_email=helpdesk_email,
            helpdesk_phone=helpdesk_phone,
            helpdesk_url=None,
            extracted_at=datetime.now(timezone.utc),
        ),
    )

    # Programme info
    programme = ProgrammeInfo(
        code=None,
        name=raw.get('funder_name'),
        funder=raw.get('funder_name'),
        nihr_programme=None,
        competition_code=None,
        framework_programme=None,
        call_id=None,
        call_title=None,
        work_programme=None,
        grant_agreement_number=None,
        eureka_programme=None,
        partner_country=None,
    )

    # Build grant object
    return Grant(
        grant_id=grant_id,
        source=GrantSource.UNIVERSAL,
        external_id=_extract_external_id(url),
        title=raw.get('title', '')[:500],
        url=url,
        status=status,
        is_active=(status == GrantStatus.OPEN),
        sections=sections,
        programme=programme,
        tags=_generate_tags(raw, themes, sectors),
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
    parsed = urlparse(url)
    domain = parsed.netloc.replace('www.', '').replace('.', '_')
    
    # Try to extract meaningful path component
    path_parts = [p for p in parsed.path.split('/') if p and len(p) > 2]
    
    if path_parts:
        # Use last meaningful path component
        slug = path_parts[-1][:50]
        slug = re.sub(r'[^a-zA-Z0-9_-]', '_', slug)
        return f"universal_{domain}_{slug}"
    else:
        # Fall back to hash of URL
        url_hash = hashlib.md5(url.encode()).hexdigest()[:10]
        return f"universal_{domain}_{url_hash}"


def _extract_external_id(url: str) -> str:
    """Extract an external ID from URL."""
    parsed = urlparse(url)
    path = parsed.path.rstrip('/')
    
    # Try to find numeric ID in path
    match = re.search(r'/(\d{4,})', path)
    if match:
        return match.group(1)
    
    # Fall back to last path segment
    segments = [s for s in path.split('/') if s]
    if segments:
        return segments[-1][:100]
    
    return hashlib.md5(url.encode()).hexdigest()[:12]


def _infer_geographic_scope(raw: Dict) -> str:
    """Infer geographic scope from URL and content."""
    url = raw.get('url', '').lower()
    domain = raw.get('domain', '').lower()
    text = raw.get('full_text', '').lower()
    
    # Check URL/domain
    if '.gov.uk' in domain or 'uk' in domain:
        return 'UK'
    if '.eu' in domain or 'europa.eu' in domain:
        return 'EU'
    if '.ie' in domain:
        return 'Ireland'
    if '.scot' in domain:
        return 'Scotland'
    if '.wales' in domain or '.cymru' in domain:
        return 'Wales'
    
    # Check content
    if 'uk only' in text or 'united kingdom only' in text:
        return 'UK'
    if 'england only' in text:
        return 'England'
    if 'scotland only' in text:
        return 'Scotland'
    if 'wales only' in text:
        return 'Wales'
    if 'northern ireland only' in text:
        return 'Northern Ireland'
    
    return 'UK'  # Default assumption


def _detect_competition_type(text: str, title: str) -> CompetitionType:
    """Detect the type of funding opportunity."""
    combined = (text + ' ' + title).lower()
    
    if 'loan' in combined:
        return CompetitionType.LOAN
    elif 'prize' in combined or 'award' in combined or 'competition' in combined:
        return CompetitionType.PRIZE
    elif 'contract' in combined or 'tender' in combined:
        return CompetitionType.CONTRACT
    elif 'subsidy' in combined:
        return CompetitionType.SUBSIDY
    
    return CompetitionType.GRANT


def _build_funding_display(total_pot: int, per_project_max: int, currency: str) -> str:
    """Build a human-readable funding display string."""
    symbol = {'GBP': '£', 'EUR': '€', 'USD': '$'}.get(currency, '£')
    
    parts = []
    
    if total_pot:
        parts.append(f"Total: {symbol}{_format_number(total_pot)}")
    
    if per_project_max:
        parts.append(f"Up to {symbol}{_format_number(per_project_max)} per project")
    
    return ' | '.join(parts) if parts else ''


def _format_amount(amount: int, currency: str) -> str:
    """Format an amount with currency symbol."""
    if not amount:
        return ''
    symbol = {'GBP': '£', 'EUR': '€', 'USD': '$'}.get(currency, '£')
    return f"{symbol}{_format_number(amount)}"


def _format_number(n: int) -> str:
    """Format a number with appropriate suffix."""
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f} billion"
    elif n >= 1_000_000:
        return f"{n / 1_000_000:.1f} million"
    elif n >= 1_000:
        return f"{n:,}"
    return str(n)


def _generate_tags(raw: Dict, themes: List[str], sectors: List[str]) -> List[str]:
    """Generate searchable tags."""
    tags = ['universal']
    
    # Add domain-based tag
    domain = raw.get('domain', '')
    if domain:
        domain_tag = domain.replace('www.', '').replace('.', '_')[:30]
        tags.append(domain_tag)
    
    # Add funder name as tag
    funder = raw.get('funder_name', '')
    if funder:
        funder_tag = funder.lower().replace(' ', '_')[:30]
        tags.append(funder_tag)
    
    # Add themes and sectors
    tags.extend([t.lower().replace(' ', '_') for t in themes[:10]])
    tags.extend([s.lower().replace(' ', '_') for s in sectors[:10]])
    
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
    if raw.get('funding', {}).get('amounts'):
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


def _parse_application_questions(raw_questions: List[Dict]) -> List[ApplicationQuestion]:
    """Convert raw question dicts to ApplicationQuestion objects."""
    questions = []
    for q in raw_questions[:30]:  # Limit to 30 questions
        questions.append(ApplicationQuestion(
            question=q.get('question', ''),
            field_type=q.get('field_type'),
            required=q.get('required', False),
            max_chars=q.get('max_chars'),
            max_words=q.get('max_words'),
            hint=q.get('hint'),
            order=q.get('order'),
        ))
    return questions
