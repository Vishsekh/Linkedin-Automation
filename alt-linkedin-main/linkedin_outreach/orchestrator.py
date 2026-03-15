from database import (
    init_db,
    create_campaign,
    insert_person,
    update_person_status,
    save_message,
    log_event,
    update_campaign_status,
)
from ai_engine import parse_intent, build_search_queries, generate_message
from researcher import find_people
from linkedin_bot import LinkedInBot


def run_campaign(
    user_request: str,
    campaign_id: int,
    status_callback=None,
) -> dict:
    """Run the full outreach pipeline. Returns summary dict."""

    def _status(msg: str):
        if status_callback:
            status_callback(msg)
        print(f"[orchestrator] {msg}")

    summary = {"sent": 0, "skipped": 0, "errors": 0, "total": 0}

    try:
        init_db()
        log_event(campaign_id, None, "campaign_start", user_request)

        # Step 1: Parse intent
        _status("Parsing your request with AI...")
        parsed = parse_intent(user_request)
        num_targets = parsed.get("num_targets", 10)
        log_event(campaign_id, None, "intent_parsed", str(parsed))
        _status(f"Looking for: {parsed.get('job_titles', [])} in {parsed.get('industry', 'N/A')}")

        # Step 2: Build Bing-style queries for LinkUp web search
        _status("Building search queries...")
        queries = build_search_queries(parsed)
        log_event(campaign_id, None, "queries_built", str(queries))

        # Step 3: LinkUp search — finds LinkedIn profile URLs via web search (no browser needed)
        _status("Searching for profiles via LinkUp...")
        linkup_people = find_people(queries, num_targets)
        log_event(campaign_id, None, "linkup_found", f"{len(linkup_people)} profiles")
        _status(f"LinkUp found {len(linkup_people)} profiles.")

        # Step 4: Build clean keyword string for LinkedIn's own People search
        job_titles = parsed.get("job_titles") or []
        industry   = parsed.get("industry") or ""
        location   = parsed.get("location") or ""
        kw_parts   = list(job_titles[:2])
        if industry:
            kw_parts.append(industry)
        if location:
            kw_parts.append(location)
        keywords = " ".join(kw_parts) if kw_parts else user_request
        log_event(campaign_id, None, "keywords_built", keywords)

        # Step 5: Launch browser and login
        _status("Opening browser — please log into LinkedIn (you have 2 minutes)...")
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

        # Step 6: LinkedIn People search — direct scrape of LinkedIn search results
        _status(f"Searching LinkedIn directly for: {keywords}")
        linkedin_people = bot.search_linkedin(keywords, num_targets)
        log_event(campaign_id, None, "linkedin_found", f"{len(linkedin_people)} profiles")
        _status(f"LinkedIn search found {len(linkedin_people)} profiles.")

        # Step 7: Merge both sources, deduplicate by URL
        # LinkUp profiles go first (they tend to be more targeted)
        seen_urls = set()
        people = []
        for p in linkup_people + linkedin_people:
            url = p.get("linkedin_url", "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                people.append(p)
            if len(people) >= num_targets * 3:
                break

        summary["total"] = len(people)
        log_event(campaign_id, None, "people_merged", f"{len(people)} unique profiles")
        _status(
            f"Combined: {len(people)} unique profiles "
            f"(LinkUp: {len(linkup_people)}, LinkedIn: {len(linkedin_people)})."
        )

        if not people:
            _status("No people found. Campaign ended.")
            bot.close()
            update_campaign_status(campaign_id, "completed")
            return summary

        # Step 8: Insert people into DB
        for p in people:
            p["id"] = insert_person(
                campaign_id, p["full_name"], p["title"], p["company"], p["linkedin_url"]
            )

        # Step 9: Generate personalized messages
        _status("Generating personalized messages...")
        for p in people:
            msg = generate_message(p)
            p["message"] = msg
            save_message(p["id"], msg)
        log_event(campaign_id, None, "messages_generated", f"{len(people)} messages")

        # Step 10: Visit and connect
        for i, p in enumerate(people, 1):
            _status(f"Connecting with {p['full_name']} ({i}/{len(people)})...")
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

        bot.close()
        update_campaign_status(campaign_id, "completed")
        log_event(campaign_id, None, "campaign_complete", str(summary))
        _status(f"Done! Sent: {summary['sent']}, Skipped: {summary['skipped']}, Errors: {summary['errors']}")

    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        update_campaign_status(campaign_id, "error")
        log_event(campaign_id, None, "campaign_error", tb)
        _status(f"Campaign failed: {e}\n{tb}")

    return summary
