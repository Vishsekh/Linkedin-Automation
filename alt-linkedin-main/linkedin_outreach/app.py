import json
import os
import subprocess
import sys

import streamlit as st

from database import (
    init_db,
    create_campaign,
    get_all_campaigns,
    get_campaign_people,
    get_today_request_count,
)
from researcher import get_remaining_searches

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

init_db()

st.set_page_config(page_title="LinkedIn Outreach", page_icon="🔗", layout="wide")

# --- Sidebar ---
with st.sidebar:
    st.title("LinkedIn Outreach")
    page = st.radio("Navigate", ["New Campaign", "Campaign History"])
    st.divider()
    today_count = get_today_request_count()
    remaining_searches = get_remaining_searches()
    st.metric("Today's Campaigns", today_count)
    st.metric("LinkUp Searches Left", f"{remaining_searches} this month")

# ========================
# PAGE: New Campaign
# ========================
if page == "New Campaign":
    st.header("Start a New Campaign")

    user_request = st.text_input(
        "Describe who you want to reach",
        placeholder="Find me 10 retail CEOs in the US at companies over $500M revenue",
    )

    st.caption("AI will generate a personalized connection note for each person. Your real Chrome will open — log into LinkedIn via Google or any method. Close all Chrome windows before starting.")

    if st.button("Start Campaign", type="primary"):
        if not user_request.strip():
            st.error("Please describe who you want to reach.")
        elif remaining_searches < 5:
            st.error("Not enough LinkUp API searches remaining this month.")
        else:
            campaign_id = create_campaign(user_request)

            status_container = st.status("Running campaign...", expanded=True)

            worker_script = os.path.join(PROJECT_DIR, "worker.py")
            proc = subprocess.Popen(
                [sys.executable, worker_script, str(campaign_id), user_request],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=PROJECT_DIR,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
            )

            log_lines = []
            summary = None

            for line in iter(proc.stdout.readline, ""):
                line = line.rstrip()
                if not line:
                    continue
                if line.startswith("__RESULT__:"):
                    try:
                        summary = json.loads(line.split(":", 1)[1])
                    except json.JSONDecodeError:
                        pass
                else:
                    log_lines.append(line)
                    with status_container:
                        st.write(line)

            proc.wait()

            if proc.returncode == 0 and summary:
                with status_container:
                    status_container.update(label="Campaign complete!", state="complete")

                col_a, col_b, col_c, col_d = st.columns(4)
                col_a.metric("Total Found", summary["total"])
                col_b.metric("Sent", summary["sent"])
                col_c.metric("Skipped", summary["skipped"])
                col_d.metric("Errors", summary["errors"])
            else:
                with status_container:
                    status_container.update(label="Campaign failed", state="error")
                st.error("Campaign failed. Check the logs in Campaign History.")

# ========================
# PAGE: Campaign History
# ========================
elif page == "Campaign History":
    st.header("Campaign History")

    campaigns = get_all_campaigns()
    if not campaigns:
        st.info("No campaigns yet. Start one from the 'New Campaign' page.")
    else:
        for c in campaigns:
            people = get_campaign_people(c["id"])
            sent = sum(1 for p in people if p["status"] == "connected")
            skipped = sum(1 for p in people if p["status"] == "skipped")
            errors = sum(1 for p in people if p["status"] == "error")

            with st.expander(
                f"Campaign #{c['id']} — {c['user_request'][:80]}  |  "
                f"Status: {c['status']}  |  {len(people)} people  |  "
                f"{c['created_at']}"
            ):
                col1, col2, col3, col4 = st.columns(4)
                col1.metric("Total", len(people))
                col2.metric("Sent", sent)
                col3.metric("Skipped", skipped)
                col4.metric("Errors", errors)

                if people:
                    st.table(
                        [
                            {
                                "Name": p["full_name"],
                                "Title": p["title"],
                                "Company": p["company"],
                                "Status": p["status"],
                                "Message": (p["message_sent"] or "")[:100],
                                "LinkedIn": p["linkedin_url"],
                            }
                            for p in people
                        ]
                    )
