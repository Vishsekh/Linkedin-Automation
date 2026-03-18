import json
from openai import OpenAI

from config import OPENAI_API_KEY, MODEL

client = OpenAI(api_key=OPENAI_API_KEY)


def parse_intent(user_request: str) -> dict:
    response = client.chat.completions.create(
        model=MODEL,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "You extract structured search intent from a LinkedIn outreach request. "
                    "Return JSON with these fields:\n"
                    "- job_titles (list[str]): 2-4 titles. ALWAYS include the department/function — "
                    "e.g. 'CSR Manager', 'Head of Corporate Social Responsibility', 'Sustainability Director'. "
                    "Never return a bare seniority like 'Senior Manager' alone.\n"
                    "- industry (str): the sector the person WORKS IN (e.g. 'Manufacturing', 'FMCG', 'Banking'). "
                    "CRITICAL: if the user mentions an NGO, cause, or topic as something the target is "
                    "'looking for', 'interested in', or 'open to' — that is NOT the industry. "
                    "Extract the actual company sector instead. If unclear, use 'corporate'.\n"
                    "- location (str): city or country.\n"
                    "- company_size_hint (str or null): e.g. '1000+', 'large enterprise'. null if not mentioned.\n"
                    "- num_targets (int): number of people. Default 10 if not specified."
                ),
            },
            {"role": "user", "content": user_request},
        ],
    )
    return json.loads(response.choices[0].message.content)


def build_search_queries(parsed_intent: dict) -> list[str]:
    response = client.chat.completions.create(
        model=MODEL,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "You generate Bing search queries to find LinkedIn profiles. "
                    "Return JSON with a single key 'queries' containing a list of 3-5 strings.\n"
                    "Rules:\n"
                    "- Each query MUST include site:linkedin.com/in\n"
                    "- Always include the full job title WITH department (e.g. 'CSR Manager', not 'Manager')\n"
                    "- Always include the location\n"
                    "- The person WORKS AT a company — do NOT search for people working at NGOs unless asked\n"
                    "- Vary title synonyms across queries\n"
                    "Example: ['CSR Manager Mumbai site:linkedin.com/in', "
                    "'Head of Corporate Social Responsibility Mumbai site:linkedin.com/in', "
                    "'Sustainability Director Mumbai site:linkedin.com/in']"
                ),
            },
            {"role": "user", "content": json.dumps(parsed_intent)},
        ],
    )
    data = json.loads(response.choices[0].message.content)
    return data["queries"]


def get_target_companies(location: str, company_size_hint: str) -> list[str]:
    """Return real well-known large companies in the given location matching the size hint."""
    response = client.chat.completions.create(
        model=MODEL,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "Return JSON with key 'companies' — a list of 12-15 real, well-known companies "
                    "in the given city that match the size criteria. "
                    "Only include companies that genuinely have that headcount. "
                    "Use the company's most common short name."
                ),
            },
            {
                "role": "user",
                "content": f"City: {location}. Company size: {company_size_hint}.",
            },
        ],
    )
    data = json.loads(response.choices[0].message.content)
    return data.get("companies", [])


def generate_message(person: dict) -> str:
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    "Write a warm, concise LinkedIn connection request message. "
                    "Rules:\n"
                    "- Under 300 characters\n"
                    "- Sound human and genuine, not salesy\n"
                    "- Reference the person's name, title, or company naturally\n"
                    "- Vary sentence structure so messages aren't identical\n"
                    "- Do NOT use placeholder brackets\n"
                    "- Return ONLY the message text, nothing else"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Name: {person.get('first_name', '')} ({person.get('full_name', '')})\n"
                    f"Title: {person.get('title', 'N/A')}\n"
                    f"Company: {person.get('company', 'N/A')}"
                ),
            },
        ],
    )
    return response.choices[0].message.content.strip()
