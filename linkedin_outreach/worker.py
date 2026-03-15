"""
Worker script — runs in a separate process so Playwright doesn't conflict with Streamlit.
Usage: python worker.py <campaign_id> "<user_request>"
Streams progress to stdout; prints __RESULT__:{json} as the last line.

Pipeline:
  1. AI parses intent (job titles, industry, location)
  2. AI builds search queries
  3. LinkUp discovers real keywords (titles, companies) from the web
  4. LinkedIn People search with refined keywords + 2nd/3rd degree filter
  5. Dedup against previously visited profiles in DB
  6. Generate personalized messages
  7. Visit profiles and send connection requests with notes
"""
import json
import random
import sys
import os
import io
import time
import traceback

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
)
from ai_engine import parse_intent, build_search_queries, generate_message
from researcher import discover_keywords
from linkedin_bot import LinkedInBot
from config import DELAY_MIN, DELAY_MAX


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
        _status("Parsing your request with AI...")
        parsed = parse_intent(user_request)
        log_event(campaign_id, None, "intent_parsed", str(parsed))
        _status(f"Looking for: {parsed.get('job_titles', [])} in {parsed.get('industry', 'N/A')}")

        num_targets = parsed.get("num_targets", 10)
        job_titles = parsed.get("job_titles", [])
        location = parsed.get("location", "")
        industry = parsed.get("industry", "")

        # --- Step 2: AI builds search queries ---
        _status("Building search queries with AI...")
        queries = build_search_queries(parsed)
        log_event(campaign_id, None, "queries_built", str(queries))

        # --- Step 3: LinkUp discovers real keywords from the web ---
        _status("Discovering real titles & companies via LinkUp...")
        refined_keywords = discover_keywords(queries)
        log_event(campaign_id, None, "keywords_discovered", str(refined_keywords))

        # Build the base LinkedIn keyword from AI intent (used as fallback)
        base_keywords = " ".join(job_titles[:2])
        if industry:
            base_keywords += f" {industry}"
        if location:
            base_keywords += f" {location}"

        # --- Step 4: Launch browser and search LinkedIn ---
        _status("Opening browser -- please log into LinkedIn if prompted...")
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

        people = []
        seen_urls = set()

        # Search LinkedIn with each refined keyword (from LinkUp discovery)
        # These are real titles/companies found on the web, so they produce better matches
        if refined_keywords:
            for kw in refined_keywords:
                if len(people) >= num_targets:
                    break
                # Add location to refined keyword for better targeting
                search_kw = f"{kw} {location}".strip() if location else kw
                _status(f"Searching LinkedIn: {search_kw}")
                results = bot.search_linkedin(search_kw, num_targets - len(people))
                for p in results:
                    if p["linkedin_url"] not in seen_urls:
                        people.append(p)
                        seen_urls.add(p["linkedin_url"])
                    if len(people) >= num_targets:
                        break

        # Fallback: if refined keywords didn't find enough, use base AI keywords
        if len(people) < num_targets:
            _status(f"Found {len(people)} so far, searching with base keywords: {base_keywords}")
            results = bot.search_linkedin(base_keywords, num_targets - len(people))
            for p in results:
                if p["linkedin_url"] not in seen_urls:
                    people.append(p)
                    seen_urls.add(p["linkedin_url"])
                if len(people) >= num_targets:
                    break

        log_event(campaign_id, None, "linkedin_search", f"Found {len(people)} unconnected people")

        # --- Step 5: Dedup against previously visited profiles ---
        before = len(people)
        people = [p for p in people if p["linkedin_url"] not in visited_urls]
        deduped = before - len(people)
        if deduped:
            _status(f"Skipped {deduped} previously visited profiles.")

        summary["total"] = len(people)
        log_event(campaign_id, None, "people_found", f"Found {len(people)} people (after dedup)")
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

        # --- Step 6: Generate personalized AI message for each person ---
        _status("Generating personalized messages with AI...")
        for p in people:
            try:
                p["first_name"] = p["full_name"].split()[0] if p["full_name"] else ""
                msg = generate_message(p)
                # Ensure under 300 chars (LinkedIn limit)
                if len(msg) > 300:
                    msg = msg[:297] + "..."
                p["message"] = msg
                save_message(p["id"], msg)
                _status(f"  Message for {p['full_name']}: {msg[:80]}...")
            except Exception as e:
                _status(f"  [!] Failed to generate message for {p['full_name']}: {e}")
                p["message"] = f"Hi {p.get('first_name', 'there')}, I'd love to connect!"
                save_message(p["id"], p["message"])
        log_event(campaign_id, None, "messages_generated", f"{len(people)} personalized messages")

        # --- Step 7: Visit profiles and connect ---
        _status("Starting connections...")

        for i, p in enumerate(people, 1):
            # Stop once we've sent enough
            if summary["sent"] >= num_targets:
                _status(f"Reached target of {num_targets} connections. Stopping.")
                break

            _status(f"Connecting with {p['full_name']} ({i}/{len(people)}) [sent: {summary['sent']}/{num_targets}]...")
            try:
                status = bot.visit_and_connect(p, p["message"])
                update_person_status(p["id"], status)
                log_event(campaign_id, p["id"], "connect_attempt", status)

                if status == "connected":
                    summary["sent"] += 1
                elif status == "skipped":
                    summary["skipped"] += 1
                else:
                    summary["errors"] += 1

                _status(f"  -> {p['full_name']}: {status}")
            except Exception as e:
                update_person_status(p["id"], "error", str(e))
                log_event(campaign_id, p["id"], "connect_error", str(e))
                summary["errors"] += 1
                _status(f"  -> {p['full_name']}: error ({e})")

            # --- CRITICAL: Delay between connections ---
            # Without this, LinkedIn detects rapid-fire requests and blocks actions.
            if i < len(people) and summary["sent"] < num_targets:
                delay = random.uniform(DELAY_MIN, DELAY_MAX)
                _status(f"  [wait] {delay:.0f}s before next connection...")
                time.sleep(delay)

        bot.close()
        update_campaign_status(campaign_id, "completed")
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
