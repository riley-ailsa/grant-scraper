"""
Ailsa Shared - Grant Discovery System

Core shared modules for the Ailsa grant discovery pipeline.
"""

from .models import (
    # Enums
    GrantSource,
    GrantStatus,
    CompetitionType,
    
    # Section dataclasses
    SummarySection,
    EligibilitySection,
    ScopeSection,
    DatesSection,
    FundingSection,
    HowToApplySection,
    AssessmentSection,
    SupportingInfoSection,
    ContactsSection,
    GrantSections,
    
    # Supporting types
    SupportingDocument,
    Webinar,
    FAQ,
    RelatedLink,
    Contact,
    ApplicationQuestion,
    
    # Metadata
    ProgrammeInfo,
    ProcessingInfo,
    
    # Main model
    Grant,
    
    # Helpers
    get_section_embedding_text,
    get_full_embedding_text,
    get_all_section_embeddings,
)

from .mongodb_client import (
    MongoDBClient,
    get_mongodb_client,
    clean_html,
    parse_date,
    parse_money,
    infer_status_from_dates,
    convert_eur_to_gbp,
)

from .pinecone_client import (
    PineconeClient,
    get_pinecone_client,
    SearchResult,
)

__version__ = "4.0.0"

__all__ = [
    # Version
    '__version__',
    
    # Enums
    'GrantSource',
    'GrantStatus',
    'CompetitionType',
    
    # Sections
    'SummarySection',
    'EligibilitySection',
    'ScopeSection',
    'DatesSection',
    'FundingSection',
    'HowToApplySection',
    'AssessmentSection',
    'SupportingInfoSection',
    'ContactsSection',
    'GrantSections',
    
    # Supporting types
    'SupportingDocument',
    'Webinar',
    'FAQ',
    'RelatedLink',
    'Contact',
    'ApplicationQuestion',
    
    # Metadata
    'ProgrammeInfo',
    'ProcessingInfo',
    
    # Main model
    'Grant',
    
    # Embedding helpers
    'get_section_embedding_text',
    'get_full_embedding_text',
    'get_all_section_embeddings',
    
    # MongoDB
    'MongoDBClient',
    'get_mongodb_client',
    'clean_html',
    'parse_date',
    'parse_money',
    'infer_status_from_dates',
    'convert_eur_to_gbp',
    
    # Pinecone
    'PineconeClient',
    'get_pinecone_client',
    'SearchResult',
]
