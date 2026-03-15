# LinkedIn Outreach Automation

An AI-powered LinkedIn outreach tool that finds target professionals, generates personalized connection messages, and sends them automatically through your real Chrome browser.

## How It Works

1. **Describe your target** — e.g. *"Find me 10 retail CEOs in the US at companies over $500M revenue"*
2. **AI parses your intent** — extracts job titles, industry, location, and target count using GPT
3. **Finds matching people** — searches LinkedIn directly via Selenium, with LinkUp API as a fallback
4. **Generates personalized messages** — each connection request gets a unique, human-sounding note (under 300 chars)
5. **Sends connection requests** — opens your real Chrome, visits each profile, and sends the invite with a randomized delay between requests

## Architecture

```
Streamlit UI (app.py)
    │
    ├── worker.py          # Subprocess runner (isolates Selenium from Streamlit)
    │     ├── ai_engine.py     # GPT intent parsing & message generation
    │     ├── researcher.py    # LinkUp API search (fallback)
    │     ├── linkedin_bot.py  # Selenium browser automation
    │     └── database.py      # SQLite persistence
    │
    └── orchestrator.py    # Standalone pipeline (alternative to worker)
```

| Component | Purpose |
|-----------|---------|
| `app.py` | Streamlit UI — campaign creation, live logs, history dashboard |
| `worker.py` | Runs campaigns in a subprocess to avoid Streamlit event loop conflicts |
| `linkedin_bot.py` | Selenium bot — login detection, profile search, connect flow handling |
| `ai_engine.py` | OpenAI integration — intent parsing, query building, message generation |
| `researcher.py` | LinkUp API wrapper — finds LinkedIn profiles via web search |
| `database.py` | SQLite schema & queries — campaigns, people, logs, API usage tracking |
| `config.py` | Central configuration — API keys, rate limits, delays |

## Setup

### Prerequisites

- Python 3.10+
- Google Chrome installed
- OpenAI API key
- LinkUp API key (free tier: ~900 searches/month)

### Installation

```bash
cd linkedin_outreach
pip install -r requirements.txt
```

### Configuration

Copy the example env file and add your keys:

```bash
cp .env.example .env
```

```env
OPENAI_API_KEY=your_openai_key
LINKUP_API_KEY=your_linkup_key
```

### Running

```bash
streamlit run app.py
```

> **Important:** Close all Chrome windows before starting a campaign. The bot launches Chrome with a dedicated debug profile to maintain your LinkedIn session.

## Features

- **Smart deduplication** — skips profiles already contacted in previous campaigns
- **Daily rate limiting** — configurable cap (default: 10/day) to stay under LinkedIn's radar
- **Randomized delays** — 8-20 second waits between connection requests
- **Multiple dialog handling** — supports standard, premium, email-verify, and "How do you know?" LinkedIn flows
- **Campaign history** — full dashboard with per-campaign stats and message logs
- **API budget tracking** — monitors LinkUp search usage against monthly limits
- **Live progress** — real-time log streaming in the Streamlit UI

## Configuration Options

Edit `config.py` to customize:

| Setting | Default | Description |
|---------|---------|-------------|
| `MAX_REQUESTS_PER_DAY` | 10 | Max campaigns per day |
| `DELAY_MIN` / `DELAY_MAX` | 8 / 20 | Seconds between connection requests |
| `MODEL` | gpt-5-mini | OpenAI model for AI tasks |
| `HEADLESS` | False | Run Chrome headless (must be False for login) |
| `LINKUP_MONTHLY_SEARCH_LIMIT` | 900 | Monthly LinkUp API search cap |

## Tech Stack

- **UI:** Streamlit
- **Browser Automation:** Selenium + Chrome Remote Debugging
- **AI:** OpenAI GPT
- **Search:** LinkUp API
- **Database:** SQLite
- **Language:** Python 3.10+
