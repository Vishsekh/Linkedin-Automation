"""
Debug script — tests Connect button finding on a real LinkedIn profile.
Does NOT click anything or send any requests.

Usage:
    python test_connect_button.py https://www.linkedin.com/in/some-person

Chrome must already be running with --remote-debugging-port=9333.
If it's not, the script will launch it and wait for you to log in.
"""

import sys
import time

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from webdriver_manager.chrome import ChromeDriverManager

from linkedin_bot import (
    DEBUG_PORT,
    _LEAF_SPAN_JS,
    _extract_first_name,
    _scroll_to_load_buttons,
    _launch_chrome,
    _human_delay,
)

# ── Target profile ────────────────────────────────────────────────────────────
TEST_URL  = sys.argv[1] if len(sys.argv) > 1 else "https://www.linkedin.com/in/williamhgates"
LEAD_NAME = sys.argv[2] if len(sys.argv) > 2 else "Bill Gates"
# ─────────────────────────────────────────────────────────────────────────────


def connect_chrome():
    opts = Options()
    opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{DEBUG_PORT}")
    service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=opts)


def run_test():
    print(f"\n{'='*60}")
    print(f"  Connect Button Debug")
    print(f"  Profile : {TEST_URL}")
    print(f"  Name    : {LEAD_NAME}")
    print(f"{'='*60}\n")

    _launch_chrome()
    driver = connect_chrome()

    print(f"[*] Navigating to profile...")
    driver.get(TEST_URL)
    time.sleep(4)

    print(f"[*] Current URL: {driver.current_url}")
    _scroll_to_load_buttons(driver)

    first_lower = _extract_first_name(LEAD_NAME).lower()
    print(f"[*] First name for aria-label matching: '{first_lower}'\n")

    # ── Strategy 0: aria-label ────────────────────────────────────────────────
    print("--- Strategy 0: aria-label (name + connect/invite) ---")
    try:
        result = driver.execute_script("""
            var fname = arguments[0];
            var found = [];
            var els = document.querySelectorAll('button, a');
            for (var i = 0; i < els.length; i++) {
                var b = els[i];
                if (!b.offsetParent) continue;
                var aria = (b.getAttribute('aria-label') || '').toLowerCase();
                if (aria.indexOf(fname) !== -1 &&
                        (aria.indexOf('connect') !== -1 || aria.indexOf('invite') !== -1)) {
                    found.push({tag: b.tagName, aria: b.getAttribute('aria-label'), text: b.innerText.trim().substring(0,80)});
                }
            }
            return found;
        """, first_lower)
        if result:
            print(f"  FOUND {len(result)} candidate(s):")
            for r in result:
                print(f"    aria-label='{r['aria']}' | text='{r['text']}'")
        else:
            print("  Not found.")
    except Exception as e:
        print(f"  Error: {e}")

    # ── Strategy 1: leaf-span text scan ──────────────────────────────────────
    print("\n--- Strategy 1: leaf-span JS scan for 'Connect' (not in aside) ---")
    try:
        result = driver.execute_script(_LEAF_SPAN_JS + """
            var found = [];
            var els = document.querySelectorAll('button, a');
            for (var i = 0; i < els.length; i++) {
                var b = els[i];
                if (!b.offsetParent) continue;
                if (!leafSpanText(b, 'Connect')) continue;
                var el = b, inAside = false;
                while (el) {
                    if (el.tagName === 'ASIDE') { inAside = true; break; }
                    el = el.parentElement;
                }
                found.push({
                    aria: b.getAttribute('aria-label'),
                    text: b.innerText.trim().substring(0,80),
                    inAside: inAside
                });
            }
            return found;
        """)
        if result:
            print(f"  FOUND {len(result)} candidate(s):")
            for r in result:
                aside_note = " [ASIDE - would skip]" if r['inAside'] else ""
                print(f"    aria='{r['aria']}' | text='{r['text']}'{aside_note}")
        else:
            print("  Not found.")
    except Exception as e:
        print(f"  Error: {e}")

    # ── Strategy 2: More button ───────────────────────────────────────────────
    print("\n--- Strategy 2: More button detection ---")
    try:
        result = driver.execute_script(_LEAF_SPAN_JS + """
            var found = [];
            var els = document.querySelectorAll('button, a');
            for (var i = 0; i < els.length; i++) {
                var b = els[i];
                if (!b.offsetParent) continue;
                var aria = (b.getAttribute('aria-label') || '').toLowerCase();
                if (aria.indexOf('more actions') !== -1 || leafSpanText(b, 'More')) {
                    found.push({tag: b.tagName, aria: b.getAttribute('aria-label'), text: b.innerText.trim().substring(0,80)});
                }
            }
            return found;
        """)
        if result:
            print(f"  FOUND {len(result)} More button(s):")
            for r in result:
                print(f"    aria='{r['aria']}' | text='{r['text']}'")
            print("  (would open dropdown and scan for Connect inside [role=menu])")
        else:
            print("  No More button found.")
    except Exception as e:
        print(f"  Error: {e}")

    # ── Strategy 3: XPath fallback ───────────────────────────────────────────
    print("\n--- Strategy 3: XPath fallback (//main//button[.//span[text()='Connect']]) ---")
    try:
        btns = driver.find_elements(
            By.XPATH,
            "//main//button[.//span[text()='Connect']] | //main//button[text()='Connect']"
        )
        visible = [b for b in btns if b.is_displayed() and b.is_enabled()]
        if visible:
            print(f"  FOUND {len(visible)} button(s):")
            for b in visible:
                print(f"    aria='{b.get_attribute('aria-label')}' | text='{b.text.strip()[:80]}'")
        else:
            print("  Not found.")
    except Exception as e:
        print(f"  Error: {e}")

    # ── All visible buttons dump ──────────────────────────────────────────────
    print("\n--- All visible buttons on the page (for debugging) ---")
    try:
        all_btns = driver.execute_script("""
            var out = [];
            var buttons = document.querySelectorAll('button');
            for (var i = 0; i < buttons.length; i++) {
                var b = buttons[i];
                if (!b.offsetParent) continue;
                out.push({
                    aria: b.getAttribute('aria-label') || '',
                    text: b.innerText.trim().substring(0, 60)
                });
            }
            return out;
        """)
        for b in all_btns:
            print(f"    [{b['text']!r:40s}]  aria={b['aria']!r}")
    except Exception as e:
        print(f"  Error: {e}")

    print(f"\n{'='*60}")
    print("  Done. No clicks were made.")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    run_test()
