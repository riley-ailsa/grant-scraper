# Universal Grant Scraper - Integration Guide

## File Placement

Place the files in your existing project structure:

```
ailsa_production/
├── scrapers/
│   ├── base.py
│   ├── innovate_uk.py
│   ├── nihr.py
│   ├── eu_funding.py
│   ├── eureka.py
│   └── universal.py          ← NEW: Place universal_scraper.py here
│
├── ailsa_shared/
│   ├── __init__.py
│   ├── models.py
│   ├── mongodb_client.py
│   ├── pinecone_client.py
│   └── normalizers/
│       ├── __init__.py
│       ├── extractors.py
│       ├── innovate_uk.py
│       ├── nihr.py
│       ├── eu_funding.py
│       ├── eureka.py
│       └── universal.py      ← NEW: Place universal_normalizer.py here
```

## Update `ailsa_shared/normalizers/__init__.py`

Add the import:

```python
from .universal import normalize_universal_grant
```

## Usage Examples

### 1. Command Line - Single URL

```bash
# Basic scrape
python scrapers/universal.py https://www.biglotteryfund.org.uk/funding/programmes/reaching-communities

# With LLM extraction for complex pages (requires OPENAI_API_KEY)
python scrapers/universal.py https://example.org/funding/grant --use-llm

# Dry run (don't save to database)
python scrapers/universal.py https://example.org/funding/grant --dry-run
```

### 2. Command Line - Multiple URLs from File

Create `urls.txt`:
```
https://www.biglotteryfund.org.uk/funding/programmes/reaching-communities
https://www.artscouncil.org.uk/projectgrants
https://www.esmee.org/what-we-fund/
```

Then:
```bash
python scrapers/universal.py --urls urls.txt --dry-run
```

### 3. Python API

```python
from scrapers.universal import UniversalScraper, run_pipeline
from ailsa_shared.normalizers.universal import normalize_universal_grant

# Quick scrape a single URL
scraper = UniversalScraper()
raw = scraper.scrape_page("https://example.org/funding/grant")

if raw:
    grant = normalize_universal_grant(raw)
    print(f"Title: {grant.title}")
    print(f"Funder: {grant.programme.funder}")
    print(f"Status: {grant.status}")
    print(f"Closes: {grant.sections.dates.closes_at}")
    print(f"Funding: {grant.sections.funding.total_pot_display}")

# Full pipeline with multiple URLs
grants = run_pipeline(
    urls=[
        "https://example1.org/grant",
        "https://example2.org/funding",
    ],
    use_llm=False,
    dry_run=True,
)
```

### 4. With LLM Extraction

For complex pages where pattern matching fails, enable LLM:

```python
scraper = UniversalScraper(use_llm=True, llm_model="gpt-4o-mini")
raw = scraper.scrape_page("https://complex-site.org/funding")
```

## What It Extracts

The scraper uses multiple strategies:

1. **Structured Data**: JSON-LD schemas, Open Graph meta tags
2. **Keyword Section Detection**: Finds headers containing "eligibility", "funding", "how to apply", etc.
3. **Pattern Matching**: 
   - Dates: `31 December 2024`, `31/12/2024`, `2024-12-31`
   - Money: `£50,000`, `€1 million`, `$500k`
   - Emails: Standard email patterns
   - Phone: UK phone patterns
4. **LLM Extraction** (optional): For complex unstructured pages

## Output Schema

Produces identical `Grant` objects to your existing scrapers:

```python
Grant(
    grant_id="universal_biglotteryfund_reaching-communities",
    source=GrantSource.INNOVATE_UK,  # Used as generic source
    title="Reaching Communities",
    url="https://...",
    status=GrantStatus.OPEN,
    is_active=True,
    sections=GrantSections(
        summary=SummarySection(text="..."),
        eligibility=EligibilitySection(
            text="...",
            who_can_apply=["charity", "nonprofit"],
            geographic_scope="UK",
        ),
        scope=ScopeSection(
            themes=["community", "social"],
            sectors=["health", "education"],
        ),
        dates=DatesSection(
            opens_at=datetime(...),
            closes_at=datetime(...),
        ),
        funding=FundingSection(
            total_pot_gbp=10000000,
            per_project_max_gbp=500000,
            total_pot_display="Total: £10 million | Up to £500,000 per project",
        ),
        # ... all other sections with defaults if not found
    ),
    programme=ProgrammeInfo(funder="Big Lottery Fund"),
    tags=["universal", "biglotteryfund", "charity", "community"],
)
```

## Adding to run_all.py

To integrate with your master pipeline:

```python
# In run_all.py SOURCES dict:

SOURCES = {
    # ... existing sources ...
    
    'universal': {
        'name': 'Universal (Custom URLs)',
        'runner': lambda **kwargs: run_universal_pipeline(**kwargs),
        'enabled': False,  # Only run when explicitly requested
    },
}

def run_universal_pipeline(limit=None, dry_run=False, urls_file=None):
    """Run universal scraper with URLs from file."""
    from scrapers.universal import run_pipeline
    
    if not urls_file:
        urls_file = 'data/custom_urls.txt'
    
    urls = []
    if Path(urls_file).exists():
        with open(urls_file) as f:
            urls = [line.strip() for line in f if line.strip()]
    
    if limit:
        urls = urls[:limit]
    
    return run_pipeline(urls=urls, dry_run=dry_run)
```

## Common Funding Site Examples

The scraper handles various site structures:

| Funder Type | Example Sites |
|-------------|---------------|
| **Lottery/Trust** | Big Lottery Fund, Esmée Fairbairn, Wellcome Trust |
| **Arts** | Arts Council England, Creative Scotland |
| **Local Authority** | Council grant pages |
| **Charity** | Comic Relief, Paul Hamlyn Foundation |
| **Corporate** | Google.org, Microsoft Philanthropies |
| **Government** | GOV.UK, devolved administrations |

## Troubleshooting

### No content extracted
- Some sites use heavy JavaScript - the scraper won't see dynamically loaded content
- Try `--use-llm` for better extraction from what is available

### Wrong dates detected
- The scraper captures all dates and tries to identify open/close dates by context
- Check `raw['dates']['all_dates']` to see what was found

### Missing funding amounts
- Currency patterns are UK-focused (£, €, $)
- Check `raw['funding']['amounts']` for all detected amounts

### 403/401 errors
- Some sites require authentication or block scrapers
- Try adjusting `REQUEST_DELAY` in the class

## Dependencies

Same as your existing scrapers:
- `requests`
- `beautifulsoup4`
- `lxml`
- `tqdm`
- `openai` (optional, for LLM extraction)
