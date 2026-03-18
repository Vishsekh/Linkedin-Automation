"""
Worker script — runs in a separate process so Playwright doesn't conflict with Streamlit.
Usage: python worker.py <campaign_id> "<user_request>"
Streams progress to stdout; prints __RESULT__:{json} as the last line.

Pipeline:
  1. AI parses intent (job titles, location)
  2. LinkedIn titleFreeText search per job title (filters by current job title on backend)
  3. Role-relevance safety filter
  4. Generate personalized messages
  5. Visit profiles and send connection requests with notes
"""
import csv
import json
import os
import io
import random
import sys
import time
import traceback
from datetime import date

# Fix Windows console encoding for non-ASCII characters (Korean, Chinese, etc.)
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# Ensure imports resolve from this directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import (
    init_db,
    insert_person,
    update_person_status,
    save_message,
    log_event,
    update_campaign_status,
    get_previously_visited_urls,
    update_campaign_total,
    increment_campaign_stat,
    is_campaign_paused,
    is_campaign_stop_requested,
)
from ai_engine import parse_intent
from linkedin_bot import LinkedInBot
from config import DELAY_MIN, DELAY_MAX


import re

# ---------------------------------------------------------------------------
# Role-relevance filter
# ---------------------------------------------------------------------------

_SENIORITY_RE = re.compile(
    r'\b(senior|junior|chief|head|vp|vice\s+president|manager|director|'
    r'officer|lead|associate|assistant|deputy|global|regional|national|'
    r'executive|principal|staff)\b',
    re.IGNORECASE,
)
_STOPWORDS_RE = re.compile(r'\b(of|the|and|a|in|for|at|to|by|on)\b', re.IGNORECASE)
_GENERIC_WORDS = {
    "social", "corporate", "global", "national", "regional",
    "business", "company", "group", "services", "solutions", "team",
}
# Auto-expanded when any CSR term is detected in job_titles
_CSR_SYNONYMS = [
    "csr", "corporate social responsibility", "social responsibility",
    "sustainability", "sustainable", "esg", "corporate responsibility",
    "community relations", "community development",
]


def _build_role_terms(job_titles: list, interests: list) -> list:
    """Extract role-specific keywords from job titles and interests for post-search filtering."""
    terms = set()
    for title in job_titles:
        role = _SENIORITY_RE.sub("", title)
        role = _STOPWORDS_RE.sub("", role)
        role = re.sub(r"\s+", " ", role).strip().lower()
        if len(role) > 2:
            terms.add(role)
            for w in role.split():
                if len(w) > 3 and w not in _GENERIC_WORDS:
                    terms.add(w)
    for interest in interests:
        t = interest.lower().strip()
        if len(t) > 2:
            terms.add(t)
    # If any CSR-related term exists, expand with common synonyms automatically
    if any(t in terms for t in ("csr", "corporate social responsibility", "social responsibility")):
        terms.update(_CSR_SYNONYMS)
    return [t for t in terms if t]


def _title_matches_role(title: str, role_terms: list) -> bool:
    """
    Returns False only when we can READ the title and it clearly doesn't match.
    Unknown titles ("N/A", "TBD", blank) pass through — LinkedIn's titleFreeText
    already guaranteed these people are in the right role; we just couldn't scrape
    the card text.
    """
    if not title or title.strip() in ("N/A", "TBD", ""):
        return True  # Can't confirm wrong — trust LinkedIn's titleFreeText filter
    t = title.lower()
    return any(term in t for term in role_terms)


_CSV_FIELDS = ["Date", "Name", "Role", "Company", "Status", "LinkedIn URL"]
_CSV_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Daily Automation Updates")
_CSV_PATH = os.path.join(_CSV_DIR, "outreach_log.csv")


def _write_csv_update(rows: list[dict]):
    """Append campaign results to the running CSV log. Creates file + headers if new."""
    os.makedirs(_CSV_DIR, exist_ok=True)
    is_new = not os.path.exists(_CSV_PATH)
    with open(_CSV_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerows(rows)


def run(campaign_id: int, user_request: str):
    summary = {"sent": 0, "skipped": 0, "errors": 0, "total": 0}

    def _status(msg):
        print(msg, flush=True)

    try:
        init_db()
        log_event(campaign_id, None, "campaign_start", user_request)

        # Load previously visited URLs for deduplication
        visited_urls = get_previously_visited_urls()
        _status(f"Loaded {len(visited_urls)} previously visited profiles for dedup.")

        # --- Step 1: AI parses intent ---
        _status("Reading your prompt...")
        parsed = parse_intent(user_request)
        log_event(campaign_id, None, "intent_parsed", str(parsed))

        num_targets = parsed.get("num_targets", 10)
        job_titles = parsed.get("job_titles", [])
        location = parsed.get("location", "")
        interests = parsed.get("interests", [])
        company_size_hint = parsed.get("company_size_hint", "")

        # Ensure we always have at least one search title
        if not job_titles:
            job_titles = [user_request]

        # Show exactly what was understood — user can catch misreads before time is wasted
        _status("Understood:")
        _status(f"  Targeting  : {num_targets} people")
        _status(f"  Roles      : {', '.join(job_titles)}")
        _status(f"  Location   : {location or 'not specified'}")
        if company_size_hint:
            _status(f"  Company    : {company_size_hint} headcount")
        if interests:
            _status(f"  Interests  : {', '.join(interests)}")
        log_event(campaign_id, None, "search_titles", str(job_titles))

        people = []
        seen_urls = set()

        # --- Step 2: Launch browser ---
        _status("Opening browser...")
        bot = LinkedInBot()
        try:
            bot.login()
            log_event(campaign_id, None, "linkedin_login", "success")
        except Exception as e:
            log_event(campaign_id, None, "linkedin_login", f"failed: {e}")
            _status(f"LinkedIn login failed: {e}")
            bot.close()
            update_campaign_status(campaign_id, "error")
            return summary

        # --- Step 3: LinkedIn titleFreeText search per job title ---
        # titleFreeText filters by CURRENT JOB TITLE on LinkedIn's backend.
        # "Corporate Social Responsibility" in the title already implies corporate employment.
        for title in job_titles:
            if len(people) >= num_targets:
                break
            search_kw = f"{title} {location}".strip() if location else title
            _status(f"Searching LinkedIn: '{title}' in '{location}'")
            results = bot.search_linkedin(
                keywords=search_kw,
                num_targets=num_targets - len(people),
                title_filter=title,
            )
            for p in results:
                url = p["linkedin_url"]
                if url not in seen_urls and url not in visited_urls:
                    people.append(p)
                    seen_urls.add(url)
                if len(people) >= num_targets:
                    break

        log_event(campaign_id, None, "linkedin_search", f"Found {len(people)} candidates")

        # --- Step 4: Role-relevance safety filter ---
        role_terms = _build_role_terms(job_titles, parsed.get("interests", []))
        if role_terms:
            before_filter = len(people)
            people = [p for p in people if _title_matches_role(p.get("title", ""), role_terms)]
            filtered_out = before_filter - len(people)
            if filtered_out:
                _status(f"Safety filter removed {filtered_out} off-target profiles.")

        summary["total"] = len(people)
        update_campaign_total(campaign_id, len(people))
        log_event(campaign_id, None, "people_found", f"Found {len(people)} people (after dedup + role filter)")
        _status(f"Found {len(people)} new people to connect with.")

        if not people:
            _status("No new people found. Campaign ended.")
            bot.close()
            update_campaign_status(campaign_id, "completed")
            return summary

        for p in people:
            p["id"] = insert_person(
                campaign_id, p["full_name"], p["title"], p["company"], p["linkedin_url"]
            )

        # --- Step 6: Assign personalized connection note to each person ---
        for p in people:
            first = p["full_name"].split()[0] if p["full_name"] else "there"
            msg = (
                f"Hi {first},\n"
                f"I run Plant A Fkn Tree Foundation in Mumbai. We collaborate with companies on CSR tree plantation projects. Would love to connect.\n"
                f"Yours Treely,\n"
                f"Melroy D'Mello\n"
                f"plantafkntree.org"
            )
            if len(msg) > 300:
                msg = msg[:297] + "..."
            p["message"] = msg
            save_message(p["id"], msg)
        _status(f"Messages ready for {len(people)} people.")
        log_event(campaign_id, None, "messages_generated", f"{len(people)} personalized messages")

        # --- Step 7: Visit profiles and connect ---
        _status("Starting connections...")
        csv_rows = []

        for i, p in enumerate(people, 1):
            # Stop once we've sent enough
            if summary["sent"] >= num_targets:
                _status(f"Reached target of {num_targets} connections. Stopping.")
                break

            # Check for stop request
            if is_campaign_stop_requested(campaign_id):
                _status("Stop requested. Shutting down campaign.")
                break

            # Wait while paused
            while is_campaign_paused(campaign_id):
                if is_campaign_stop_requested(campaign_id):
                    break
                _status("[paused] Campaign paused. Waiting to resume...")
                time.sleep(3)

            _status(f"Connecting with {p['full_name']} ({i}/{len(people)}) [sent: {summary['sent']}/{num_targets}]...")
            try:
                status = bot.visit_and_connect(p, p["message"])
                update_person_status(p["id"], status)
                log_event(campaign_id, p["id"], "connect_attempt", status)
                increment_campaign_stat(campaign_id, status)

                if status == "connected":
                    summary["sent"] += 1
                elif status == "skipped":
                    summary["skipped"] += 1
                else:
                    summary["errors"] += 1

                _status(f"  -> {p['full_name']}: {status}")
            except Exception as e:
                status = "error"
                update_person_status(p["id"], "error", str(e))
                log_event(campaign_id, p["id"], "connect_error", str(e))
                summary["errors"] += 1
                _status(f"  -> {p['full_name']}: error ({e})")

            csv_rows.append({
                "Date": date.today().isoformat(),
                "Name": p.get("full_name", ""),
                "Role": p.get("title", ""),
                "Company": p.get("company", ""),
                "Status": status,
                "LinkedIn URL": p.get("linkedin_url", ""),
            })

            # --- CRITICAL: Delay between connections ---
            # Without this, LinkedIn detects rapid-fire requests and blocks actions.
            if i < len(people) and summary["sent"] < num_targets:
                delay = random.uniform(DELAY_MIN, DELAY_MAX)
                _status(f"  [wait] {delay:.0f}s before next connection...")
                time.sleep(delay)

        if csv_rows:
            _write_csv_update(csv_rows)
            _status(f"CSV updated — {len(csv_rows)} rows written to 'Daily Automation Updates/outreach_log.csv'")

        bot.close()
        final_status = "stopped" if is_campaign_stop_requested(campaign_id) else "completed"
        update_campaign_status(campaign_id, final_status)
        log_event(campaign_id, None, "campaign_complete", str(summary))
        _status(f"Done! Sent: {summary['sent']}, Skipped: {summary['skipped']}, Errors: {summary['errors']}")

    except Exception as e:
        tb = traceback.format_exc()
        update_campaign_status(campaign_id, "error")
        log_event(campaign_id, None, "campaign_error", tb)
        _status(f"Campaign failed: {e}")

    return summary


if __name__ == "__main__":
    campaign_id = int(sys.argv[1])
    user_request = sys.argv[2]
    result = run(campaign_id, user_request)

    # Send result as a tagged JSON line on stdout (no temp files)
    print(f"__RESULT__:{json.dumps(result)}", flush=True)
