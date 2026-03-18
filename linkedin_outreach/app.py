import os
import subprocess
import sys
import time

import streamlit as st

from database import (
    init_db,
    create_campaign,
    get_all_campaigns,
    get_campaign_people,
    get_today_request_count,
    get_campaign_by_id,
    set_campaign_paused,
    get_daily_stats,
    request_campaign_stop,
)
from researcher import get_remaining_searches

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

init_db()

if "running_campaign_id" not in st.session_state:
    st.session_state.running_campaign_id = None
if "running_proc" not in st.session_state:
    st.session_state.running_proc = None

st.set_page_config(page_title="LinkedIn Outreach", page_icon="🔗", layout="wide")

# --- Sidebar ---
with st.sidebar:
    st.title("LinkedIn Outreach")
    if st.session_state.running_campaign_id:
        st.info(f"Campaign #{st.session_state.running_campaign_id} running...")
    page = st.radio("Navigate", ["New Campaign", "Campaign History", "Dashboard"])
    st.divider()
    today_count = get_today_request_count()
    remaining_searches = get_remaining_searches()
    st.metric("Today's Campaigns", today_count)
    st.metric("LinkUp Searches Left", f"{remaining_searches} this month")

# ========================
# ACTIVE CAMPAIGN UI
# ========================
if st.session_state.running_campaign_id:
    cid = st.session_state.running_campaign_id
    campaign = get_campaign_by_id(cid)

    if campaign and campaign["status"] in ("running", "paused"):
        st.subheader(f"Campaign #{cid} — {'Paused' if campaign['paused'] else 'Live Progress'}")
        st.caption(f"> {campaign['user_request']}")

        total = campaign["total_found"] or 0
        sent = campaign["sent_count"] or 0
        skipped = campaign["skipped_count"] or 0
        errors = campaign["error_count"] or 0
        processed = sent + skipped + errors
        is_paused = bool(campaign["paused"])

        if total == 0:
            st.info("Finding people to connect with... this may take a minute.")
            with st.spinner("Working..."):
                time.sleep(2)
            st.rerun()
        else:
            remaining = total - processed
            progress_val = min(processed / total, 1.0)

            st.progress(
                progress_val,
                text=f"**{processed} of {total}** people processed ({remaining} remaining)",
            )

            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Connected", sent)
            c2.metric("Skipped", skipped)
            c3.metric("Errors", errors)
            c4.metric("Remaining", remaining)

            col_pause, col_stop, _ = st.columns([1, 1, 2])
            with col_pause:
                if is_paused:
                    if st.button("▶  Resume", type="primary"):
                        set_campaign_paused(cid, False)
                        st.rerun()
                else:
                    if st.button("⏸  Pause"):
                        set_campaign_paused(cid, True)
                        st.rerun()
            with col_stop:
                if st.button("⏹  Stop", type="secondary"):
                    request_campaign_stop(cid)
                    proc = st.session_state.get("running_proc")
                    if proc and proc.poll() is None:
                        proc.terminate()
                    st.session_state.running_campaign_id = None
                    st.session_state.running_proc = None
                    st.warning(f"Campaign #{cid} stopped. Partial results saved.")
                    st.rerun()

            st.divider()
            time.sleep(2)
            st.rerun()

    else:
        # Campaign just finished — show result once, then clear
        if campaign:
            if campaign["status"] == "completed":
                st.success(
                    f"Campaign #{cid} complete! "
                    f"Connected: **{campaign['sent_count']}** | "
                    f"Skipped: {campaign['skipped_count']} | "
                    f"Errors: {campaign['error_count']}"
                )
            elif campaign["status"] == "stopped":
                st.warning(
                    f"Campaign #{cid} was stopped early. "
                    f"Connected: **{campaign['sent_count']}** | "
                    f"Skipped: {campaign['skipped_count']} | "
                    f"Results saved to CSV."
                )
            else:
                st.error(f"Campaign #{cid} failed. Check Campaign History for details.")
        st.session_state.running_campaign_id = None
        st.session_state.running_proc = None

# ========================
# PAGE: New Campaign
# ========================
if page == "New Campaign" and not st.session_state.running_campaign_id:
    st.header("Start a New Campaign")

    user_request = st.text_input(
        "Describe who you want to reach",
        placeholder="Find me 10 retail CEOs in the US at companies over $500M revenue",
    )
    st.caption(
        "A personalized connection note will be sent with each request. "
        "Your real Chrome must be open and logged into LinkedIn before starting."
    )

    if st.button("Start Campaign", type="primary"):
        if not user_request.strip():
            st.error("Please describe who you want to reach.")
        elif remaining_searches < 5:
            st.error("Not enough LinkUp API searches remaining this month.")
        else:
            campaign_id = create_campaign(user_request)
            worker_script = os.path.join(PROJECT_DIR, "worker.py")
            proc = subprocess.Popen(
                [sys.executable, worker_script, str(campaign_id), user_request],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=PROJECT_DIR,
            )
            st.session_state.running_campaign_id = campaign_id
            st.session_state.running_proc = proc
            st.rerun()

elif page == "New Campaign" and st.session_state.running_campaign_id:
    st.info("A campaign is already running. Wait for it to finish before starting a new one.")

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

# ========================
# PAGE: Dashboard
# ========================
elif page == "Dashboard":
    st.header("Dashboard & Analytics")

    campaigns = get_all_campaigns()
    all_people = []
    for c in campaigns:
        all_people.extend(get_campaign_people(c["id"]))

    total_campaigns = len(campaigns)
    total_found = len(all_people)
    total_sent = sum(1 for p in all_people if p["status"] == "connected")
    connect_rate = round(total_sent / total_found * 100, 1) if total_found else 0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Campaigns", total_campaigns)
    c2.metric("People Found", total_found)
    c3.metric("Connections Sent", total_sent)
    c4.metric("Connect Rate", f"{connect_rate}%")

    st.divider()

    # Daily connections bar chart
    daily = get_daily_stats()
    if daily:
        st.subheader("Daily Connections Sent (last 30 days)")
        chart_data = {row["day"]: row["sent"] for row in daily}
        st.bar_chart(chart_data)
    else:
        st.info("No connection data yet — run a campaign to see stats here.")

    st.divider()

    # Per-campaign table
    st.subheader("Campaign Breakdown")
    if campaigns:
        people_by_campaign = {}
        for p in all_people:
            people_by_campaign.setdefault(p["campaign_id"], []).append(p)

        rows = []
        for c in campaigns:
            people = people_by_campaign.get(c["id"], [])
            sent = sum(1 for p in people if p["status"] == "connected")
            found = len(people)
            rate = round(sent / found * 100, 1) if found else 0
            rows.append(
                {
                    "#": c["id"],
                    "Request": c["user_request"][:60],
                    "Found": found,
                    "Connected": sent,
                    "Rate %": rate,
                    "Status": c["status"],
                    "Date": c["created_at"][:10],
                }
            )
        st.table(rows)
