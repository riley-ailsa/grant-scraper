"""
Shared Extraction Functions for Ailsa Grant System

Parses structured fields from raw grant text.
Used by all source-specific normalizers.
"""

import re
from typing import List, Optional, Tuple, Dict


# =============================================================================
# TAXONOMY MAPPINGS (Controlled Vocabularies)
# =============================================================================

WHO_CAN_APPLY_MAP = {
    # SME variations
    "sme": "sme",
    "smes": "sme",
    "small and medium": "sme",
    "small or medium": "sme",
    "small business": "sme",
    "micro, small and medium": "sme",
    "micro business": "micro",
    "micro enterprise": "micro",
    "start-up": "startup",
    "startup": "startup",
    "start up": "startup",
    
    # Academic variations
    "academic": "academic",
    "university": "academic",
    "universities": "academic",
    "higher education": "academic",
    "hei": "academic",
    "research organisation": "rto",
    "research organization": "rto",
    "rto": "rto",
    "catapult": "catapult",
    
    # Public sector
    "public sector": "public_sector",
    "nhs": "nhs",
    "nhs trust": "nhs",
    "charity": "charity",
    "charities": "charity",
    "not-for-profit": "nonprofit",
    "non-profit": "nonprofit",
    
    # Business
    "business": "business",
    "businesses": "business",
    "large business": "large_business",
    "large enterprise": "large_business",
}

ORGANISATION_SIZE_MAP = {
    "micro": "micro",
    "small": "small",
    "medium": "medium",
    "large": "large",
    "any size": "any",
}

SECTOR_WORD_BOUNDARY_PATTERNS = {"ai", "ev", "data"}

SECTOR_MAP = {
    # Tech
    "artificial intelligence": "ai",
    "ai": "ai",
    "machine learning": "ai",
    "digital": "digital",
    "software": "software",
    "cyber": "cybersecurity",
    "cybersecurity": "cybersecurity",
    "data": "data",
    "quantum": "quantum",
    "semiconductor": "semiconductors",
    
    # Health
    "health": "health",
    "healthcare": "health",
    "medical": "health",
    "life sciences": "life_sciences",
    "biotech": "biotech",
    "pharmaceutical": "pharma",
    "medtech": "medtech",
    
    # Energy/Climate
    "clean tech": "cleantech",
    "cleantech": "cleantech",
    "climate": "climate",
    "net zero": "net_zero",
    "energy": "energy",
    "renewable": "renewables",
    "hydrogen": "hydrogen",
    "battery": "batteries",
    "ev": "ev",
    "electric vehicle": "ev",
    
    # Manufacturing
    "manufacturing": "manufacturing",
    "advanced manufacturing": "manufacturing",
    "aerospace": "aerospace",
    "automotive": "automotive",
    "defence": "defence",
    "defense": "defence",
    
    # Other
    "agri": "agritech",
    "agritech": "agritech",
    "food": "food",
    "creative": "creative",
    "fintech": "fintech",
    "space": "space",
    "construction": "construction",
}

THEME_MAP = {
    "innovation": "innovation",
    "r&d": "research_and_development",
    "research and development": "research_and_development",
    "collaboration": "collaboration",
    "commercialisation": "commercialisation",
    "commercialization": "commercialisation",
    "feasibility": "feasibility",
    "demonstration": "demonstration",
    "scale-up": "scaleup",
    "export": "export",
    "international": "international",
}


# =============================================================================
# EXTRACTION FUNCTIONS
# =============================================================================

def extract_who_can_apply(text: str) -> List[str]:
    """Extract normalized applicant types from eligibility text."""
    if not text:
        return []

    text_lower = text.lower()
    found = set()

    for pattern, normalized in WHO_CAN_APPLY_MAP.items():
        if pattern in text_lower:
            found.add(normalized)

    return sorted(list(found))


def extract_organisation_size(text: str) -> List[str]:
    """Extract organization size requirements."""
    if not text:
        return []

    text_lower = text.lower()
    found = set()

    for pattern, normalized in ORGANISATION_SIZE_MAP.items():
        if pattern in text_lower:
            found.add(normalized)

    return sorted(list(found))


def extract_sectors(text: str) -> List[str]:
    """Extract normalized sectors from scope text."""
    if not text:
        return []

    text_lower = text.lower()
    found = set()

    for pattern, normalized in SECTOR_MAP.items():
        if pattern in SECTOR_WORD_BOUNDARY_PATTERNS:
            if re.search(rf'\b{re.escape(pattern)}\b', text_lower):
                found.add(normalized)
        else:
            if pattern in text_lower:
                found.add(normalized)

    return sorted(list(found))


def extract_themes(text: str) -> List[str]:
    """Extract normalized themes."""
    if not text:
        return []

    text_lower = text.lower()
    found = set()

    for pattern, normalized in THEME_MAP.items():
        if pattern in text_lower:
            found.add(normalized)

    return sorted(list(found))


def extract_trl_range(text: str) -> Tuple[Optional[int], Optional[int]]:
    """
    Extract TRL range from text.
    Returns (trl_min, trl_max) or (None, None) if not found.
    """
    if not text:
        return None, None

    # Pattern: "TRL 4-6", "TRL 4 to 6", "TRL4-6"
    match = re.search(r'trl\s*(\d)\s*[-–to]+\s*(\d)', text, re.IGNORECASE)
    if match:
        return int(match.group(1)), int(match.group(2))

    # Pattern: "TRL 4" (single value)
    match = re.search(r'trl\s*(\d)', text, re.IGNORECASE)
    if match:
        val = int(match.group(1))
        return val, val

    return None, None


def extract_funding_amount(text: str) -> Tuple[Optional[int], Optional[str]]:
    """
    Extract funding amount in GBP.
    Returns (amount_gbp, display_string) or (None, None).
    """
    if not text:
        return None, None

    patterns = [
        (r'£([\d,]+)\s*million', 1_000_000),
        (r'£([\d,]+)\s*m\b', 1_000_000),
        (r'£([\d,]+)\s*billion', 1_000_000_000),
        (r'£([\d,]+)\s*bn', 1_000_000_000),
        (r'£([\d,]+)\s*k\b', 1_000),
        (r'£([\d,]+)', 1),
    ]

    for pattern, multiplier in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            amount_str = match.group(1).replace(',', '')
            try:
                amount = int(float(amount_str) * multiplier)
                display = match.group(0)
                return amount, display
            except ValueError:
                continue

    return None, None


def extract_funding_amount_eur(text: str) -> Tuple[Optional[int], Optional[str]]:
    """
    Extract funding amount in EUR.
    Returns (amount_eur, display_string) or (None, None).
    """
    if not text:
        return None, None

    patterns = [
        (r'€([\d,\s]+)\s*million', 1_000_000),
        (r'€([\d,\s]+)\s*m\b', 1_000_000),
        (r'€([\d,\s]+)\s*billion', 1_000_000_000),
        (r'([\d\s]+)[,.]00\s*€', 1),
        (r'€([\d,\s]+)', 1),
    ]

    for pattern, multiplier in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            amount_str = match.group(1).replace(',', '').replace(' ', '')
            try:
                amount = int(float(amount_str) * multiplier)
                display = match.group(0)
                return amount, display
            except ValueError:
                continue

    return None, None


def extract_partnership_required(text: str) -> Optional[bool]:
    """Determine if partnership/collaboration is required."""
    if not text:
        return None

    text_lower = text.lower()

    required_patterns = [
        "must include",
        "must collaborate",
        "partnership required",
        "collaborative project",
        "consortium",
        "at least two",
        "at least 2",
        "minimum of two",
        "minimum of 2",
    ]

    not_required_patterns = [
        "single applicant",
        "individual organisation",
        "no partnership required",
        "work alone",
    ]

    for pattern in not_required_patterns:
        if pattern in text_lower:
            return False

    for pattern in required_patterns:
        if pattern in text_lower:
            return True

    return None


def extract_eligible_countries(text: str) -> List[str]:
    """Extract list of eligible countries."""
    if not text:
        return []

    countries = [
        "Japan", "Korea", "South Korea", "Canada", "Singapore",
        "Taiwan", "Israel", "South Africa", "Brazil", "India",
        "China", "Turkey", "Switzerland", "UK", "United Kingdom",
        "Germany", "France", "Spain", "Italy", "Netherlands",
        "Belgium", "Austria", "Sweden", "Norway", "Denmark",
        "Finland", "Ireland", "Poland", "Czech Republic",
    ]

    found = []
    text_lower = text.lower()
    
    for country in countries:
        if country.lower() in text_lower:
            if country not in found:
                found.append(country)

    # Check for UK specifically with word boundary
    if re.search(r'\buk\b', text_lower) and "UK" not in found:
        found.append("UK")

    return found


def extract_deadline_model(text: str) -> Optional[str]:
    """Extract the deadline model type."""
    if not text:
        return None

    text_lower = text.lower()

    if "rolling" in text_lower:
        return "rolling"
    if "two-stage" in text_lower or "two stage" in text_lower:
        return "two-stage"
    if "multiple cutoff" in text_lower or "multiple cut-off" in text_lower:
        return "multiple-cutoff"
    if "continuous" in text_lower:
        return "continuous"

    return "single-stage"


def extract_deadline_time(date_text: str) -> Optional[str]:
    """Extract deadline time from a date string."""
    if not date_text:
        return None

    patterns = [
        r'(\d{1,2}[:.]\d{2}\s*(?:am|pm)?)',
        r'(\d{1,2}\s*(?:am|pm))',
        r'at\s+(\d{1,2}[:.]\d{2})',
    ]

    for pattern in patterns:
        match = re.search(pattern, date_text, re.IGNORECASE)
        if match:
            return match.group(1)

    return None


def extract_project_duration(text: str) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    """
    Extract project duration from text.
    Returns (min_months, max_months, display_string).
    """
    if not text:
        return None, None, None

    text_lower = text.lower()

    # Pattern: "24-36 months", "up to 24 months", "12 months"
    range_match = re.search(r'(\d+)\s*[-–to]+\s*(\d+)\s*months?', text_lower)
    if range_match:
        return int(range_match.group(1)), int(range_match.group(2)), range_match.group(0)

    up_to_match = re.search(r'up to\s*(\d+)\s*months?', text_lower)
    if up_to_match:
        months = int(up_to_match.group(1))
        return None, months, up_to_match.group(0)

    single_match = re.search(r'(\d+)\s*months?', text_lower)
    if single_match:
        months = int(single_match.group(1))
        return months, months, single_match.group(0)

    return None, None, None


def extract_assessment_criteria(text: str) -> List[str]:
    """Extract assessment criteria from text."""
    if not text:
        return []

    text_lower = text.lower()
    criteria = []

    standard_criteria = [
        ('innovation', 'Innovation'),
        ('impact', 'Impact'),
        ('team', 'Team'),
        ('value for money', 'Value for money'),
        ('deliverability', 'Deliverability'),
        ('excellence', 'Excellence'),
        ('quality', 'Quality'),
        ('feasibility', 'Feasibility'),
        ('implementation', 'Implementation'),
        ('exploitation', 'Exploitation'),
        ('dissemination', 'Dissemination'),
    ]

    for keyword, display in standard_criteria:
        if keyword in text_lower and display not in criteria:
            criteria.append(display)

    return criteria


def extract_email(text: str) -> Optional[str]:
    """Extract email address from text."""
    if not text:
        return None
        
    match = re.search(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', text)
    return match.group(0) if match else None


def extract_phone(text: str) -> Optional[str]:
    """Extract phone number from text."""
    if not text:
        return None
        
    # UK phone patterns
    patterns = [
        r'(\+44[\s.-]?\d{4}[\s.-]?\d{6})',
        r'(0\d{3,4}[\s.-]?\d{3}[\s.-]?\d{3,4})',
        r'(\d{5}[\s.-]?\d{6})',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1)
            
    return None


def extract_url(text: str) -> Optional[str]:
    """Extract URL from text."""
    if not text:
        return None
        
    match = re.search(r'https?://[^\s<>"{}|\\^`\[\]]+', text)
    return match.group(0) if match else None


def clean_text(text: str, max_length: int = None) -> str:
    """Clean and normalize text."""
    if not text:
        return ""
        
    # Remove excessive whitespace
    text = re.sub(r'\s+', ' ', text)
    text = text.strip()
    
    # Truncate if needed
    if max_length and len(text) > max_length:
        text = text[:max_length-3] + "..."
        
    return text
