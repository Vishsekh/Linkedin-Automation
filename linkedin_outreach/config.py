import os
from dotenv import load_dotenv

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
LINKUP_API_KEY = os.getenv("LINKUP_API_KEY", "")

DELAY_MIN = 8
DELAY_MAX = 20
MODEL = "gpt-4o-mini"
HEADLESS = False
DB_PATH = "outreach.db"

# LinkUp budget: €5/month free, standard search = €0.005 each = 1000 searches
# Reserve 10% buffer → cap at 900
LINKUP_MONTHLY_SEARCH_LIMIT = 900
