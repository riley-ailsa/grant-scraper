"""
Ailsa Grant Schema v3 - Production Ready
Unified data model for all grant sources.

Each section is independently embeddable for RAG retrieval.
"""

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from enum import Enum
import json


class GrantSource(str, Enum):
    NIHR = "nihr"
    INNOVATE_UK = "innovate_uk"
    HORIZON_EUROPE = "horizon_europe"
    DIGITAL_EUROPE = "digital_europe"
    EUREKA = "eureka"
    ROYCE = "royce"
    UNIVERSAL = "universal"


class GrantStatus(str, Enum):
    OPEN = "open"
    CLOSED = "closed"
    FORTHCOMING = "forthcoming"
    UNKNOWN = "unknown"


class CompetitionType(str, Enum):
    GRANT = "grant"
    LOAN = "loan"
    PRIZE = "prize"
    CONTRACT = "contract"
    SUBSIDY = "subsidy"
    CASCADE = "cascade"


# =============================================================================
# SECTION DATACLASSES
# =============================================================================

@dataclass
class SummarySection:
    """Brief overview of the opportunity."""
    text: str = ""
    html: Optional[str] = None
    opportunity_type: Optional[str] = None
    programme_name: Optional[str] = None
    project_acronym: Optional[str] = None
    project_full_name: Optional[str] = None
    call_type: Optional[str] = None
    extracted_at: Optional[datetime] = None


@dataclass
class EligibilitySection:
    """Who can apply for this funding."""
    text: str = ""
    who_can_apply: List[str] = field(default_factory=list)
    who_cannot_apply: List[str] = field(default_factory=list)
    lead_applicant_requirements: Optional[str] = None
    organisation_size: List[str] = field(default_factory=list)
    organisation_type: List[str] = field(default_factory=list)
    geographic_scope: Optional[str] = None
    eligible_countries: List[str] = field(default_factory=list)
    uk_registered_required: Optional[bool] = None
    partnership_required: Optional[bool] = None
    partnership_details: Optional[str] = None
    min_partners: Optional[int] = None
    max_partners: Optional[int] = None
    international_partners_allowed: Optional[bool] = None
    requirements_list: List[str] = field(default_factory=list)
    extracted_at: Optional[datetime] = None


@dataclass
class ScopeSection:
    """What the grant is for / what they're looking for."""
    text: str = ""
    objectives: List[str] = field(default_factory=list)
    themes: List[str] = field(default_factory=list)
    research_areas: List[str] = field(default_factory=list)
    in_scope: List[str] = field(default_factory=list)
    out_of_scope: List[str] = field(default_factory=list)
    trl_range: Optional[str] = None
    trl_min: Optional[int] = None
    trl_max: Optional[int] = None
    sectors: List[str] = field(default_factory=list)
    topic_code: Optional[str] = None
    topic_description: Optional[str] = None
    action_type: Optional[str] = None
    extracted_at: Optional[datetime] = None


@dataclass
class DatesSection:
    """All timeline information."""
    opens_at: Optional[datetime] = None
    closes_at: Optional[datetime] = None
    deadline_time: Optional[str] = None
    timezone: Optional[str] = None
    deadline_dates: List[datetime] = field(default_factory=list)
    deadline_model: Optional[str] = None
    expected_start_date: Optional[datetime] = None
    project_duration: Optional[str] = None
    project_duration_months_min: Optional[int] = None
    project_duration_months_max: Optional[int] = None
    expected_decision_date: Optional[datetime] = None
    key_dates_text: Optional[str] = None
    key_dates: List[Dict[str, str]] = field(default_factory=list)
    extracted_at: Optional[datetime] = None


@dataclass
class FundingSection:
    """All financial information."""
    text: Optional[str] = None
    total_pot_gbp: Optional[int] = None
    total_pot_eur: Optional[int] = None
    total_pot_display: Optional[str] = None
    currency: Optional[str] = None
    per_project_min_gbp: Optional[int] = None
    per_project_max_gbp: Optional[int] = None
    per_project_display: Optional[str] = None
    typical_project_size: Optional[str] = None
    funding_rate: Optional[str] = None
    funding_rate_by_org_type: Optional[Dict[str, int]] = None
    match_funding_required: Optional[bool] = None
    match_funding_details: Optional[str] = None
    expected_awards: Optional[int] = None
    competition_type: Optional[CompetitionType] = None
    extracted_at: Optional[datetime] = None


@dataclass
class ApplicationQuestion:
    """A single application form question/field."""
    question: str
    field_type: Optional[str] = None  # text, textarea, select, file, etc.
    required: bool = False
    max_chars: Optional[int] = None
    max_words: Optional[int] = None
    hint: Optional[str] = None  # helper text/description
    order: Optional[int] = None


@dataclass
class HowToApplySection:
    """Application process information."""
    text: Optional[str] = None
    portal_name: Optional[str] = None
    portal_url: Optional[str] = None
    apply_url: Optional[str] = None
    registration_required: Optional[bool] = None
    steps: List[str] = field(default_factory=list)
    documents_required: List[str] = field(default_factory=list)
    application_questions: List[ApplicationQuestion] = field(default_factory=list)
    word_limits: Optional[Dict[str, int]] = None
    page_limits: Optional[Dict[str, int]] = None
    submission_format: Optional[str] = None
    extracted_at: Optional[datetime] = None


@dataclass
class AssessmentSection:
    """How applications are evaluated."""
    text: Optional[str] = None
    criteria: List[str] = field(default_factory=list)
    criteria_weighted: Optional[Dict[str, int]] = None
    process_description: Optional[str] = None
    stages: List[str] = field(default_factory=list)
    interview_required: Optional[bool] = None
    interview_details: Optional[str] = None
    guidance_text: Optional[str] = None
    extracted_at: Optional[datetime] = None


@dataclass
class SupportingDocument:
    """A supporting document (PDF, guidance, etc.)"""
    title: str
    url: str
    type: Optional[str] = None
    description: Optional[str] = None
    size: Optional[str] = None


@dataclass
class Webinar:
    """A webinar or information event"""
    title: str
    date: Optional[datetime] = None
    url: Optional[str] = None
    recording_url: Optional[str] = None


@dataclass
class FAQ:
    """A frequently asked question"""
    question: str
    answer: str


@dataclass
class RelatedLink:
    """A related resource link"""
    title: str
    url: str


@dataclass
class SupportingInfoSection:
    """Additional resources and documents."""
    text: Optional[str] = None
    documents: List[SupportingDocument] = field(default_factory=list)
    webinars: List[Webinar] = field(default_factory=list)
    faqs: List[FAQ] = field(default_factory=list)
    related_links: List[RelatedLink] = field(default_factory=list)
    extracted_at: Optional[datetime] = None


@dataclass
class Contact:
    """A contact person or helpdesk"""
    name: Optional[str] = None
    role: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    organisation: Optional[str] = None


@dataclass
class ContactsSection:
    """Contact information."""
    text: Optional[str] = None
    contacts: List[Contact] = field(default_factory=list)
    helpdesk_email: Optional[str] = None
    helpdesk_phone: Optional[str] = None
    helpdesk_url: Optional[str] = None
    extracted_at: Optional[datetime] = None


@dataclass
class GrantSections:
    """Container for all grant sections"""
    summary: SummarySection = field(default_factory=SummarySection)
    eligibility: EligibilitySection = field(default_factory=EligibilitySection)
    scope: ScopeSection = field(default_factory=ScopeSection)
    dates: DatesSection = field(default_factory=DatesSection)
    funding: FundingSection = field(default_factory=FundingSection)
    how_to_apply: HowToApplySection = field(default_factory=HowToApplySection)
    assessment: AssessmentSection = field(default_factory=AssessmentSection)
    supporting_info: SupportingInfoSection = field(default_factory=SupportingInfoSection)
    contacts: ContactsSection = field(default_factory=ContactsSection)


@dataclass
class ProgrammeInfo:
    """Programme-level metadata"""
    code: Optional[str] = None
    name: Optional[str] = None
    funder: Optional[str] = None
    nihr_programme: Optional[str] = None
    competition_code: Optional[str] = None
    framework_programme: Optional[str] = None
    call_id: Optional[str] = None
    call_title: Optional[str] = None
    work_programme: Optional[str] = None
    grant_agreement_number: Optional[str] = None
    eureka_programme: Optional[str] = None
    partner_country: Optional[str] = None


@dataclass
class ProcessingInfo:
    """Scraping and processing metadata"""
    scraped_at: Optional[datetime] = None
    last_checked_at: Optional[datetime] = None
    normalized_at: Optional[datetime] = None
    enriched_at: Optional[datetime] = None
    embedded_at: Optional[datetime] = None
    sections_extracted: List[str] = field(default_factory=list)
    scraper_version: Optional[str] = None
    schema_version: str = "3.0"


@dataclass
class Grant:
    """
    Complete grant document matching MongoDB schema v3.
    Sections are independently embeddable for RAG retrieval.
    """
    grant_id: str
    source: GrantSource
    external_id: Optional[str] = None
    title: str = ""
    url: str = ""
    status: GrantStatus = GrantStatus.UNKNOWN
    is_active: bool = False
    sections: GrantSections = field(default_factory=GrantSections)
    programme: ProgrammeInfo = field(default_factory=ProgrammeInfo)
    tags: List[str] = field(default_factory=list)
    raw: Optional[Dict[str, Any]] = None
    processing: ProcessingInfo = field(default_factory=ProcessingInfo)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to MongoDB-compatible dict with proper serialization."""
        def serialize(obj):
            if isinstance(obj, datetime):
                return obj.isoformat()
            elif isinstance(obj, Enum):
                return obj.value
            elif hasattr(obj, '__dataclass_fields__'):
                return {k: serialize(v) for k, v in asdict(obj).items()}
            elif isinstance(obj, list):
                return [serialize(i) for i in obj]
            elif isinstance(obj, dict):
                return {k: serialize(v) for k, v in obj.items()}
            return obj

        result = asdict(self)
        result['source'] = self.source.value
        result['status'] = self.status.value if self.status else None
        if self.sections.funding.competition_type:
            result['sections']['funding']['competition_type'] = self.sections.funding.competition_type.value
        
        # Serialize all datetime objects
        return serialize(result)

    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=2, default=str)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Grant':
        """Create Grant from MongoDB document."""
        data['source'] = GrantSource(data['source'])
        if data.get('status'):
            data['status'] = GrantStatus(data['status'])
        return cls(**data)


# =============================================================================
# EMBEDDING HELPERS
# =============================================================================

def get_section_embedding_text(grant: Grant, section_name: str) -> str:
    """Get text for embedding a specific section."""
    section_map = {
        'summary': grant.sections.summary,
        'eligibility': grant.sections.eligibility,
        'scope': grant.sections.scope,
        'dates': grant.sections.dates,
        'funding': grant.sections.funding,
        'how_to_apply': grant.sections.how_to_apply,
        'assessment': grant.sections.assessment,
        'supporting_info': grant.sections.supporting_info,
        'contacts': grant.sections.contacts,
    }

    section = section_map.get(section_name)
    if not section:
        return ""

    prefix = f"[{section_name.upper()}]"

    if section_name == 'dates':
        parts = [prefix]
        if grant.sections.dates.opens_at:
            parts.append(f"Opens: {grant.sections.dates.opens_at.strftime('%d %B %Y')}")
        if grant.sections.dates.closes_at:
            parts.append(f"Closes: {grant.sections.dates.closes_at.strftime('%d %B %Y')}")
        if grant.sections.dates.deadline_time:
            parts.append(f"at {grant.sections.dates.deadline_time}")
        if grant.sections.dates.project_duration:
            parts.append(f"Duration: {grant.sections.dates.project_duration}")
        if grant.sections.dates.key_dates_text:
            parts.append(grant.sections.dates.key_dates_text)
        return " ".join(parts)

    elif section_name == 'eligibility':
        parts = [prefix]
        if grant.sections.eligibility.text:
            parts.append(grant.sections.eligibility.text)
        if grant.sections.eligibility.who_can_apply:
            parts.append(f"Can apply: {', '.join(grant.sections.eligibility.who_can_apply)}")
        if grant.sections.eligibility.eligible_countries:
            parts.append(f"Countries: {', '.join(grant.sections.eligibility.eligible_countries)}")
        return " ".join(parts)

    elif section_name == 'funding':
        parts = [prefix]
        if grant.sections.funding.text:
            parts.append(grant.sections.funding.text)
        if grant.sections.funding.total_pot_display:
            parts.append(f"Total: {grant.sections.funding.total_pot_display}")
        if grant.sections.funding.per_project_display:
            parts.append(f"Per project: {grant.sections.funding.per_project_display}")
        if grant.sections.funding.funding_rate:
            parts.append(f"Rate: {grant.sections.funding.funding_rate}")
        return " ".join(parts)

    else:
        text = getattr(section, 'text', '') or ''
        return f"{prefix} {text}".strip()


def get_full_embedding_text(grant: Grant) -> str:
    """Get combined text for full-grant embedding."""
    parts = [
        f"Title: {grant.title}",
        f"Funder: {grant.programme.funder or grant.source.value}",
    ]
    
    for section_name in ['summary', 'eligibility', 'scope', 'funding']:
        text = get_section_embedding_text(grant, section_name)
        if text:
            parts.append(text)
    
    return "\n\n".join(parts)


def get_all_section_embeddings(grant: Grant) -> Dict[str, str]:
    """Get embedding text for all sections."""
    sections = [
        'summary', 'eligibility', 'scope', 'dates',
        'funding', 'how_to_apply', 'assessment',
        'supporting_info', 'contacts'
    ]
    return {
        section: get_section_embedding_text(grant, section)
        for section in sections
    }
