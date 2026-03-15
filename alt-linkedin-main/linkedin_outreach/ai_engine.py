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
                    "You extract structured search intent from a natural language request. "
                    "Return JSON with these fields: "
                    "industry (str), job_titles (list[str]), location (str), "
                    "company_size_hint (str or null), num_targets (int). "
                    "If num_targets is not specified, default to 10."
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
                    "Return JSON with a single key 'queries' containing a list of 3-5 search query strings. "
                    "Each query MUST include site:linkedin.com/in and relevant keywords for the target person. "
                    "Example: 'retail CEO site:linkedin.com/in United States'"
                ),
            },
            {"role": "user", "content": json.dumps(parsed_intent)},
        ],
    )
    data = json.loads(response.choices[0].message.content)
    return data["queries"]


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
