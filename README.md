# Ailsa Grant Discovery System

Production-ready grant scraping and discovery system for UK and EU funding opportunities.

## Overview

Ailsa scrapes, normalizes, and indexes grants from 5 major funding sources:

| Source | Coverage | Grants |
|--------|----------|--------|
| **Innovate UK** | UK innovation funding via IFS portal | ~50-200 |
| **NIHR** | UK health research funding | ~20-100 |
| **Horizon Europe** | EU research & innovation (€95.5B) | ~500-1000 |
| **Digital Europe** | EU digital transformation (€7.5B) | ~100-300 |
| **Eureka Network** | International collaborative R&D | ~20-50 |

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Scrapers  │────▶│ Normalizers │────▶│   MongoDB   │
│  (5 sources)│     │  (unified)  │     │  (storage)  │
└─────────────┘     └─────────────┘     └──────┬──────┘
                                               │
                                               ▼
                                        ┌─────────────┐
                                        │  Pinecone   │
                                        │ (vectors)   │
                                        └─────────────┘
```

**Key Design Principles:**
- **Sectioned Schema**: Each grant has 9 independently embeddable sections (summary, eligibility, scope, dates, funding, how_to_apply, assessment, supporting_info, contacts)
- **Source Agnostic**: All sources normalize to the same `Grant` schema
- **RAG Ready**: Section-level embeddings enable precise retrieval

## Quick Start

### 1. Installation

```bash
# Clone and setup
cd ailsa_production
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env with your MongoDB, Pinecone, and OpenAI credentials
```

### 2. Run the Pipeline

```bash
# Full pipeline (all sources)
python run_all.py

# Specific sources only
python run_all.py --sources iuk nihr

# Test mode (5 grants per source, no database)
python run_all.py --limit 5 --dry-run

# Skip embedding (scrape only)
python run_all.py --skip-embed
```

### 3. Individual Scrapers

```bash
# Innovate UK
python scrapers/innovate_uk.py --limit 10 --dry-run

# NIHR
python scrapers/nihr.py --limit 5

# EU Funding (Horizon + Digital Europe)
python scrapers/eu_funding.py --source horizon --limit 10

# Eureka Network
python scrapers/eureka.py --dry-run
```

## Project Structure

```
ailsa_production/
├── ailsa_shared/               # Core shared modules
│   ├── __init__.py
│   ├── models.py              # Grant schema (v3)
│   ├── mongodb_client.py      # Database operations
│   ├── pinecone_client.py     # Vector embeddings
│   └── normalizers/           # Source-specific normalizers
│       ├── extractors.py      # Shared extraction functions
│       ├── innovate_uk.py
│       ├── nihr.py
│       ├── eu_funding.py
│       └── eureka.py
├── scrapers/                   # Source-specific scrapers
│   ├── base.py                # Base scraper class
│   ├── innovate_uk.py
│   ├── nihr.py
│   ├── eu_funding.py
│   └── eureka.py
├── run_all.py                 # Master orchestrator
├── reembed_all.py             # Re-embedding script
├── requirements.txt
├── .env.example
└── README.md
```

## Grant Schema (v3)

Each grant has:

```python
Grant(
    grant_id="innovate_uk_12345",
    source=GrantSource.INNOVATE_UK,
    title="AI for Healthcare Innovation",
    url="https://...",
    status=GrantStatus.OPEN,
    is_active=True,
    sections=GrantSections(
        summary=SummarySection(text="..."),
        eligibility=EligibilitySection(
            text="...",
            who_can_apply=["sme", "academic"],
            partnership_required=True,
        ),
        scope=ScopeSection(
            text="...",
            themes=["AI", "Health"],
            sectors=["health", "digital"],
        ),
        dates=DatesSection(
            opens_at=datetime(...),
            closes_at=datetime(...),
        ),
        funding=FundingSection(
            total_pot_gbp=10_000_000,
            per_project_max_gbp=500_000,
        ),
        how_to_apply=HowToApplySection(text="..."),
        assessment=AssessmentSection(criteria=["Innovation", "Impact"]),
        supporting_info=SupportingInfoSection(documents=[...]),
        contacts=ContactsSection(helpdesk_email="..."),
    ),
    programme=ProgrammeInfo(funder="UKRI / Innovate UK"),
    tags=["innovate_uk", "ai", "health", "grant"],
)
```

## Configuration

### MongoDB

```python
# Connection
MONGO_URI=mongodb://localhost:27017
MONGO_DB_NAME=ailsa_grants
MONGO_COLLECTION=grants
```

### Pinecone

```python
# Vector database for RAG
PINECONE_API_KEY=your-key
PINECONE_INDEX=ailsa-grants
PINECONE_NAMESPACE=grants
```

### OpenAI

```python
# Embeddings (text-embedding-3-small)
OPENAI_API_KEY=your-key
```

## API Usage

### MongoDB Client

```python
from ailsa_shared import MongoDBClient

mongo = MongoDBClient()

# Get all active grants
grants = mongo.get_active_grants()

# Search grants
results = mongo.search_grants(
    query_text="AI healthcare",
    source="innovate_uk",
    min_funding=100000,
)

# Get grants closing soon
closing_soon = mongo.get_grants_closing_soon(days=30)
```

### Pinecone Client

```python
from ailsa_shared import PineconeClient

pinecone = PineconeClient()

# Search by semantic similarity
results = pinecone.search(
    query="machine learning drug discovery SME",
    top_k=10,
    filter_active_only=True,
)

for result in results:
    print(f"{result.title} (score: {result.score:.2f})")
```

## Scheduled Execution

### Cron (Linux/Mac)

```bash
# Run daily at 6 AM
0 6 * * * cd /path/to/ailsa_production && ./venv/bin/python run_all.py >> logs/cron.log 2>&1
```

### Task Scheduler (Windows)

Create a scheduled task running:
```
python C:\path\to\ailsa_production\run_all.py
```

### GitHub Actions

```yaml
name: Daily Grant Scrape
on:
  schedule:
    - cron: '0 6 * * *'
jobs:
  scrape:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - run: pip install -r requirements.txt
      - run: python run_all.py
        env:
          MONGO_URI: ${{ secrets.MONGO_URI }}
          PINECONE_API_KEY: ${{ secrets.PINECONE_API_KEY }}
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

## Extending

### Adding a New Source

1. Create scraper in `scrapers/new_source.py`:

```python
from scrapers.base import BaseScraper

class NewSourceScraper(BaseScraper):
    SOURCE_NAME = "new_source"
    BASE_URL = "https://..."
    
    def discover_urls(self) -> List[str]:
        # Return list of grant URLs
        pass
    
    def scrape_page(self, url: str) -> Optional[Dict]:
        # Scrape single page, return raw dict
        pass
```

2. Create normalizer in `ailsa_shared/normalizers/new_source.py`:

```python
def normalize_new_source_grant(raw: Dict) -> Grant:
    # Convert raw dict to Grant object
    pass
```

3. Add to `run_all.py` SOURCES dict.

## Troubleshooting

### Common Issues

**MongoDB Connection Failed**
```bash
# Check MongoDB is running
mongosh --eval "db.adminCommand('ping')"
```

**Pinecone Index Not Found**
```python
# Create index manually
from ailsa_shared import PineconeClient
pc = PineconeClient()
pc.ensure_index()
```

**Rate Limiting**
```python
# Increase delay in scraper
scraper = InnovateUKScraper(delay=2.0)  # 2 seconds between requests
```

### Logs

Logs are written to `logs/pipeline_YYYYMMDD_HHMMSS.log`.

## License

MIT

## Support

For issues with:
- **Scraping**: Check if the source website structure has changed
- **Database**: Verify connection strings in `.env`
- **Embeddings**: Ensure OpenAI API key is valid and has credits
