import re
import requests

from config import LINKUP_API_KEY, LINKUP_MONTHLY_SEARCH_LIMIT
from database import get_monthly_search_count, log_search_call

LINKUP_ENDPOINT = "https://api.linkup.so/v1/search"


def _extract_name_from_url(url: str) -> str:
    match = re.search(r"linkedin\.com/in/([^/?#]+)", url)
    if not match:
        return ""
    slug = match.group(1)
    slug = re.sub(r"-[a-f0-9]{6,}$", "", slug)
    return slug.replace("-", " ").title()


def _search_linkup(query: str) -> list[dict]:
    """Call LinkUp API and return raw results."""
    monthly_count = get_monthly_search_count()
    if monthly_count >= LINKUP_MONTHLY_SEARCH_LIMIT:
        print(f"[researcher] Monthly LinkUp limit reached ({monthly_count}/{LINKUP_MONTHLY_SEARCH_LIMIT}). Skipping.")
        return []

    headers = {
        "Authorization": f"Bearer {LINKUP_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "q": query,
        "depth": "standard",
        "outputType": "searchResults",
        "includeDomains": ["linkedin.com"],
    }

    try:
        resp = requests.post(LINKUP_ENDPOINT, json=payload, headers=headers, timeout=15)
        resp.raise_for_status()
        log_search_call()
        return resp.json().get("results", [])
    except Exception as e:
        print(f"[researcher] LinkUp search error: {e}")
        return []


def get_remaining_searches() -> int:
    return max(0, LINKUP_MONTHLY_SEARCH_LIMIT - get_monthly_search_count())


def _extract_name_from_result(result: dict, url: str) -> str:
    """Extract the best name from a LinkUp result. Prefers result metadata over URL slug."""
    # Try the result's "name" field first (most accurate)
    name = result.get("name", "")
    if name:
        # LinkedIn result names often have " - Title" or " | Company"
        for sep in [" - ", " | ", " \u2013 "]:
            if sep in name:
                name = name.split(sep)[0].strip()
                break
        # Remove "LinkedIn" suffix
        name = re.sub(r'\s*[-|]\s*LinkedIn.*$', '', name, flags=re.IGNORECASE).strip()
        if name and len(name) > 1 and not name.startswith("http"):
            return name

    # Fallback to URL slug
    return _extract_name_from_url(url)


def discover_keywords(queries: list[str]) -> list[str]:
    """
    Use LinkUp to discover real titles, companies, and industries from the web.
    Returns a list of refined keyword strings suitable for LinkedIn People search.
    Does NOT return people/leads -- only search terms.
    """
    titles = set()
    companies = set()

    for query in queries:
        results = _search_linkup(query)

        for result in results:
            url = result.get("url", "")
            if "linkedin.com/in/" not in url:
                continue

            # Parse only the name field (page title) -- content produces garbage keywords
            name_field = result.get("name", "") or ""

            # Strip "| LinkedIn" suffix, then split by - – | separators
            name_clean = re.sub(r'\s*\|\s*LinkedIn.*$', '', name_field, flags=re.IGNORECASE).strip()
            parts = re.split(r'\s*[-\u2013|]\s*', name_clean)
            # Skip first part (person's name), process remaining parts
            title_words = ["ceo", "cto", "cfo", "vp", "director", "manager",
                           "engineer", "developer", "founder", "head", "chief",
                           "president", "analyst", "consultant", "lead", "senior",
                           "officer", "partner", "advisor", "specialist", "coordinator"]
            for part in parts[1:]:
                cleaned = part.strip()
                if not cleaned or len(cleaned) < 3:
                    continue
                if len(cleaned) > 60:
                    continue
                if cleaned.lower() in ("linkedin", "profile", "professional"):
                    continue
                if any(tw in cleaned.lower() for tw in title_words):
                    titles.add(cleaned)
                elif len(cleaned.split()) <= 4:
                    companies.add(cleaned)

    # Build refined keyword combinations
    refined = []

    # Add the most common titles found (up to 3)
    for title in list(titles)[:3]:
        refined.append(title)

    # Add title + company combos (up to 3)
    title_list = list(titles)[:2]
    company_list = list(companies)[:2]
    for t in title_list:
        for c in company_list:
            refined.append(f"{t} {c}")
            if len(refined) >= 6:
                break
        if len(refined) >= 6:
            break

    print(f"[researcher] Discovered keywords from LinkUp:", flush=True)
    print(f"    Titles: {list(titles)[:5]}", flush=True)
    print(f"    Companies: {list(companies)[:5]}", flush=True)
    print(f"    Refined queries: {refined}", flush=True)

    return refined


def find_people(queries: list[str], num_targets: int) -> list[dict]:
    seen_urls = set()
    people = []

    # Request more than needed to account for already-connected people being skipped
    fetch_target = num_targets * 3

    for query in queries:
        if len(people) >= fetch_target:
            break

        results = _search_linkup(query)

        for result in results:
            url = result.get("url", "")
            if "linkedin.com/in/" not in url:
                continue

            clean_url = url.split("?")[0].rstrip("/")
            if clean_url in seen_urls:
                continue
            seen_urls.add(clean_url)

            name = _extract_name_from_result(result, clean_url)
            if not name:
                continue

            # Try to extract title hint from content/snippet
            content = result.get("content", "") or result.get("name", "")
            title_hint = ""
            for separator in [" - ", " | ", " at "]:
                if separator in content:
                    title_hint = content.split(separator)[0].strip()
                    break

            people.append({
                "full_name": name,
                "first_name": name.split()[0] if name else "",
                "linkedin_url": clean_url,
                "title": title_hint or "N/A",
                "company": "TBD",
            })

            if len(people) >= fetch_target:
                break

    return people
