"""
LinkedIn bot using Selenium + real Chrome via remote debugging.
Uses a dedicated user-data-dir and port 9333 to avoid conflicts
with Lenovo Vantage (which grabs port 9222) and existing Chrome instances.

Connect button finding and modal handling ported from openclaw-vish project.
"""

import os
import platform
import random
import re
import subprocess
import time

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    TimeoutException,
    NoSuchElementException,
    ElementClickInterceptedException,
    ElementNotInteractableException,
    StaleElementReferenceException,
)
from selenium.webdriver.common.action_chains import ActionChains
from webdriver_manager.chrome import ChromeDriverManager

from config import DELAY_MIN, DELAY_MAX

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DEBUG_PORT = 9333
CHROME_PROFILE_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "chrome_debug_profile"
)


# ---------------------------------------------------------------------------
# Chrome launch helpers
# ---------------------------------------------------------------------------

def _find_chrome() -> str:
    for path in [
        CHROME_EXE,
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]:
        if os.path.exists(path):
            return path
    raise FileNotFoundError("Chrome not found. Update CHROME_EXE in linkedin_bot.py")


def _is_chrome_debug_running():
    """Check if Chrome is already running with the debug port."""
    import urllib.request
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/version", timeout=2)
        return True
    except Exception:
        return False


def _launch_chrome():
    """Launch Chrome with debug port only if not already running."""
    if _is_chrome_debug_running():
        print(f"[+] Chrome already running on port {DEBUG_PORT}.", flush=True)
        return

    chrome_path = _find_chrome()
    os.makedirs(CHROME_PROFILE_DIR, exist_ok=True)

    print(f"[*] Launching Chrome (port {DEBUG_PORT})...", flush=True)
    subprocess.Popen(
        [
            chrome_path,
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={CHROME_PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            "https://www.linkedin.com/login",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    import urllib.request
    for _ in range(15):
        time.sleep(2)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/version")
            print("[+] Chrome is ready.", flush=True)
            return
        except Exception:
            pass
    raise RuntimeError("Chrome failed to start with debugging enabled.")


def _connect_to_chrome():
    opts = Options()
    opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{DEBUG_PORT}")
    service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=opts)


# ---------------------------------------------------------------------------
# LinkedIn helpers (ported from openclaw-vish)
# ---------------------------------------------------------------------------

def _human_delay(low=0.5, high=2.0):
    time.sleep(random.uniform(low, high))


def _js_click(driver, element):
    """
    Click an element reliably — four escalating strategies:
    1. Selenium native .click() (CDP trusted event, React handles it)
    2. Scroll into view + retry (fixes ElementClickInterceptedException)
    3. ActionChains move + click (fixes ElementNotInteractableException)
    4. JS element.click() as last resort
    """
    try:
        element.click()
        return True
    except ElementClickInterceptedException:
        try:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
            time.sleep(0.4)
            element.click()
            return True
        except Exception:
            pass
    except StaleElementReferenceException:
        print("    [!] _js_click: element became stale.", flush=True)
        return False
    except (ElementNotInteractableException, Exception):
        pass
    # Strategy 3: ActionChains — bypasses ElementNotInteractableException
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
        time.sleep(0.5)
        ActionChains(driver).move_to_element(element).click().perform()
        return True
    except Exception:
        pass
    # Strategy 4: JS element.click() — last resort
    try:
        driver.execute_script("arguments[0].click();", element)
        return True
    except Exception as e:
        print(f"    [!] _js_click failed: {e}", flush=True)
        return False


def _extract_first_name(full_name: str) -> str:
    first = full_name.split()[0] if full_name else ""
    return re.sub(r'[.\-,]+$', '', first)


def _close_modal_if_present(driver):
    try:
        for btn in driver.find_elements(By.CSS_SELECTOR, "button[aria-label='Dismiss']"):
            if btn.is_displayed():
                btn.click()
                time.sleep(1)
                return True
    except Exception:
        pass
    return False


def _scroll_to_load_buttons(driver):
    driver.execute_script("window.scrollTo(0, 400);")
    _human_delay(0.8, 1.5)
    driver.execute_script("window.scrollTo(0, 0);")
    _human_delay(0.5, 1.0)


def _is_profile_404(driver):
    """Check if the page is a 404 or auth wall."""
    url = driver.current_url.lower()
    if "/404" in url:
        return "404"
    if "/authwall" in url or "/checkpoint" in url:
        return "authwall"
    try:
        body_text = driver.find_element(By.TAG_NAME, "body").text.lower()
        if "this page doesn" in body_text or "page not found" in body_text:
            return "404"
    except Exception:
        pass
    return None


def _check_already_connected(driver, first_name: str):
    first_lower = first_name.lower()

    has_message = False
    has_follow = False
    has_connect = False
    has_pending = False

    try:
        for btn in driver.find_elements(By.CSS_SELECTOR, "button"):
            if not btn.is_displayed():
                continue
            aria = (btn.get_attribute("aria-label") or "").lower()
            text = btn.text.strip().lower()

            if "message" in aria and first_lower in aria:
                has_message = True
            if text == "follow" or ("follow" in aria and first_lower in aria):
                has_follow = True
            if text == "connect" or ("connect" in aria and first_lower in aria):
                has_connect = True
            if text == "pending":
                has_pending = True
    except Exception:
        pass

    # Pending = already sent request
    if has_pending:
        return "already_pending"

    # Has Message WITHOUT Follow or Connect = truly connected (1st degree)
    # If Follow or Connect is also visible, they're NOT connected
    # (Message can appear for Open Profile / Premium users)
    if has_message and not has_follow and not has_connect:
        return "already_connected"

    return None


_LEAF_SPAN_JS = """
function leafSpanText(el, text) {
    // LinkedIn buttons hide accessibility text in extra <span>s so
    // textContent != 'Connect'. Check only leaf spans (no child elements).
    var spans = el.querySelectorAll('span');
    for (var i = 0; i < spans.length; i++) {
        if (spans[i].childElementCount === 0 &&
            spans[i].textContent.trim() === text) return true;
    }
    // Plain button/element with no children
    if (el.childElementCount === 0 && el.textContent.trim() === text) return true;
    return false;
}
"""


def _find_connect_button(driver, lead_name: str):
    """
    Find the Connect button on a LinkedIn profile. Covers all known layouts:
      - aria-label with person's name + connect/invite  (Strategy 0)
      - leaf-span JS scan, skips <aside> sidebar        (Strategy 1)
      - Connect hidden behind "More" dropdown           (Strategy 2)
      - XPath fallback scoped to <main>                 (Strategy 3)
    Returns a button element, "clicked_from_dropdown", or None.
    """
    first_name = _extract_first_name(lead_name)
    first_lower = first_name.lower()
    _human_delay(1.0, 2.0)
    _scroll_to_load_buttons(driver)

    # --- Strategy 0: aria-label contains person's first name + connect/invite ---
    # LinkedIn 2025 uses <a> tags (not <button>) for profile actions.
    # aria-label="Invite Vishnu Sekhar to connect" — not obfuscated, always reliable.
    try:
        btn = driver.execute_script("""
            var fname = arguments[0];
            var els = document.querySelectorAll('button, a');
            for (var i = 0; i < els.length; i++) {
                var b = els[i];
                if (!b.offsetParent) continue;
                var aria = (b.getAttribute('aria-label') || '').toLowerCase();
                if (aria.indexOf(fname) !== -1 &&
                        (aria.indexOf('connect') !== -1 || aria.indexOf('invite') !== -1)) {
                    return b;
                }
            }
            return null;
        """, first_lower)
        if btn:
            return btn
    except Exception:
        pass

    # --- Strategy 1: leaf-span scan on button + a, scoped to profile action bar ---
    # Only match Connect buttons in the profile header/action area, NOT in
    # "People you may know" sidebar or recommendations section lower on the page.
    try:
        btn = driver.execute_script(_LEAF_SPAN_JS + """
            var els = document.querySelectorAll('button, a');
            for (var i = 0; i < els.length; i++) {
                var b = els[i];
                if (!b.offsetParent) continue;
                if (!leafSpanText(b, 'Connect')) continue;
                // Skip if button's aria-label mentions someone else's name
                // (i.e., "Invite X to connect" from People You May Know)
                var aria = (b.getAttribute('aria-label') || '').toLowerCase();
                if (aria.indexOf('invite') !== -1) continue;
                // Skip if inside a "People you may know" or recommendation section
                var el = b, inSidebar = false;
                while (el) {
                    if (el.tagName === 'ASIDE') { inSidebar = true; break; }
                    var cls = (el.className || '');
                    if (typeof cls === 'string' && (
                        cls.indexOf('pymk') !== -1 ||
                        cls.indexOf('people-also-viewed') !== -1 ||
                        cls.indexOf('artdeco-card') !== -1
                    )) { inSidebar = true; break; }
                    el = el.parentElement;
                }
                if (!inSidebar) return b;
            }
            return null;
        """)
        if btn:
            return btn
    except Exception:
        pass

    # --- Strategy 2: "More" dropdown (Follow-primary profiles hide Connect here) ---
    # LinkedIn hides Connect inside a "More" dropdown for Follow-primary profiles.
    # The dropdown items are <div role="button" class="artdeco-dropdown__item">
    # with aria-label like "Invite <Name> to connect".
    #
    # IMPORTANT: Find and click the More button in a single JS call to avoid
    # stale element errors (LinkedIn re-renders the DOM frequently).
    try:
        more_clicked = driver.execute_script("""
            var els = document.querySelectorAll('button, a');
            for (var i = 0; i < els.length; i++) {
                var b = els[i];
                if (!b.offsetParent) continue;
                var aria = (b.getAttribute('aria-label') || '').toLowerCase();
                var text = b.textContent.trim();
                if (aria.indexOf('more actions') !== -1 || aria.indexOf('more options') !== -1 ||
                    (text === 'More' && b.tagName === 'BUTTON')) {
                    b.scrollIntoView({block: 'center'});
                    b.click();
                    return true;
                }
            }
            return false;
        """)

        if more_clicked:
            _human_delay(1.5, 2.5)

            # Find the Connect item in the dropdown — it's a <div role="button">
            # with aria-label like "Invite <Name> to connect", inside an
            # artdeco-dropdown__content container.
            # Click it directly via JS to avoid stale element issues.
            # NOTE: Don't check offsetParent on individual items — LinkedIn
            # renders some dropdown items with empty text but valid aria-labels.
            connect_clicked = driver.execute_script("""
                // Strategy A: Find any visible artdeco-dropdown__item with connect/invite aria
                var items = document.querySelectorAll(
                    '.artdeco-dropdown__item, [role="button"], [role="menuitem"]'
                );
                for (var i = 0; i < items.length; i++) {
                    var item = items[i];
                    var aria = (item.getAttribute('aria-label') || '').toLowerCase();
                    if ((aria.indexOf('connect') !== -1 || aria.indexOf('invite') !== -1) &&
                        aria.indexOf('send') === -1 && aria.indexOf('profile') === -1) {
                        // Verify it's inside an open dropdown, not a sidebar
                        var p = item;
                        var inDropdown = false;
                        while (p) {
                            var cls = (p.className || '');
                            if (typeof cls === 'string' && cls.indexOf('artdeco-dropdown__content') !== -1) {
                                inDropdown = true; break;
                            }
                            p = p.parentElement;
                        }
                        if (inDropdown) {
                            item.click();
                            return true;
                        }
                    }
                }

                // Strategy B: Find open dropdown containers and look for text "Connect"
                var containers = document.querySelectorAll(
                    '.artdeco-dropdown__content--is-open, .artdeco-dropdown__content-inner'
                );
                for (var m = 0; m < containers.length; m++) {
                    var menu = containers[m];
                    if (!menu.offsetParent) continue;
                    var spans = menu.querySelectorAll('span');
                    for (var i = 0; i < spans.length; i++) {
                        if (spans[i].textContent.trim() === 'Connect') {
                            // Click the parent dropdown item, not the span
                            var target = spans[i].closest('.artdeco-dropdown__item, [role=button]') || spans[i];
                            target.click();
                            return true;
                        }
                    }
                }
                return false;
            """)

            if connect_clicked:
                _human_delay(0.5, 1.0)
                return "clicked_from_dropdown"

            # Close dropdown — Connect not found inside it
            try:
                driver.execute_script("""
                    var els = document.querySelectorAll('button');
                    for (var i = 0; i < els.length; i++) {
                        var b = els[i];
                        if (!b.offsetParent) continue;
                        var aria = (b.getAttribute('aria-label') || '').toLowerCase();
                        if (aria.indexOf('more actions') !== -1 || aria.indexOf('more options') !== -1) {
                            b.click(); return;
                        }
                    }
                """)
                _human_delay(0.3, 0.5)
            except Exception:
                pass
    except Exception:
        pass

    # --- Strategy 3: XPath fallback — scoped to <main>, covers button + a ---
    # Only match buttons whose aria-label references the target person (or has no
    # aria-label at all). Buttons with "Invite <other person>" are sidebar items.
    try:
        for btn in driver.find_elements(
            By.XPATH,
            "//main//button[.//span[text()='Connect']] | //main//button[text()='Connect'] | "
            "//main//a[.//span[text()='Connect']] | //main//a[text()='Connect']"
        ):
            try:
                if not btn.is_displayed() or not btn.is_enabled():
                    continue
                aria = (btn.get_attribute("aria-label") or "").lower()
                # Skip "People you may know" buttons referencing other people
                if "invite" in aria and first_lower not in aria:
                    continue
                # Also skip buttons whose aria-label contains a name that isn't ours
                if aria and "connect" in aria and first_lower not in aria and "invite" not in aria:
                    continue
                return btn
            except StaleElementReferenceException:
                continue
    except Exception:
        pass

    return None


# ---------------------------------------------------------------------------
# Main bot class
# ---------------------------------------------------------------------------

class LinkedInBot:
    def __init__(self):
        _launch_chrome()  # Only launches if not already running
        print("[*] Connecting Selenium to Chrome...", flush=True)
        self.driver = _connect_to_chrome()
        print("[+] Connected.", flush=True)

    def login(self):
        self.driver.get("https://www.linkedin.com/feed/")
        time.sleep(4)

        if "/login" not in self.driver.current_url and "signin" not in self.driver.current_url:
            print("[+] Already logged in.", flush=True)
            return

        print("[*] Please log in to LinkedIn in the Chrome window.", flush=True)
        print("    Use Google sign-in or any method you prefer.", flush=True)

        for _ in range(60):
            time.sleep(5)
            url = self.driver.current_url
            if "/feed" in url or "/mynetwork" in url:
                print("[+] Login detected! Continuing...", flush=True)
                return
            if "/login" not in url and "signin" not in url:
                print("[+] Login detected! Continuing...", flush=True)
                return

        raise RuntimeError("Login timed out after 5 minutes.")

    def search_linkedin(self, keywords: str, num_targets: int) -> list:
        """
        Search LinkedIn People directly and return ONLY unconnected profiles.
        Uses network filter for 2nd and 3rd+ degree connections.
        This guarantees new leads every time.
        """
        import urllib.parse
        encoded = urllib.parse.quote(keywords)
        # network=["S","O"] = 2nd and 3rd+ degree only (excludes 1st = already connected)
        search_url = (
            f"https://www.linkedin.com/search/results/people/"
            f"?keywords={encoded}"
            f"&network=%5B%22S%22%2C%22O%22%5D"
            f"&origin=FACETED_SEARCH"
        )
        print(f"[*] Searching LinkedIn: {keywords}", flush=True)
        self.driver.get(search_url)
        _human_delay(3.0, 5.0)

        people = []
        seen_urls = set()
        pages_checked = 0
        max_pages = 5

        while len(people) < num_targets and pages_checked < max_pages:
            pages_checked += 1

            # Scroll down to load all results
            for _ in range(4):
                self.driver.execute_script("window.scrollBy(0, 800);")
                _human_delay(0.5, 1.0)

            # LinkedIn uses obfuscated classes. The reliable approach:
            # Find all <a> links to /in/ profiles. Each search result has two:
            #   - A card-level link with full text: "Name • 2nd Title Location"
            #   - A name-only link with just the name
            # We use the card-level links (they have longer text with degree info)
            links = self.driver.find_elements(By.CSS_SELECTOR, 'a[href*="/in/"]')

            for link in links:
                if len(people) >= num_targets:
                    break

                try:
                    if not link.is_displayed():
                        continue

                    href = link.get_attribute("href") or ""
                    if "/in/" not in href:
                        continue
                    profile_url = href.split("?")[0].rstrip("/")
                    if profile_url in seen_urls:
                        continue

                    full_text = link.text.strip()
                    if not full_text or len(full_text) < 5:
                        continue

                    # Card-level links have multi-line text with degree + title
                    # Name-only links are short (just the name)
                    # We want the card-level ones that contain degree info
                    lines = [l.strip() for l in full_text.split("\n") if l.strip()]
                    if len(lines) < 2:
                        continue  # Skip name-only links

                    # First line is typically the name
                    name_line = lines[0]
                    # Clean the degree marker from name
                    name = re.sub(r'\s*\u2022\s*(1st|2nd|3rd\+?)\s*$', '', name_line).strip()
                    if not name or len(name) < 2:
                        continue

                    # Check degree -- skip 1st (connected) and Pending
                    text_lower = full_text.lower()
                    if "1st" in text_lower.split("\n")[0]:
                        continue  # Already connected
                    if "pending" in text_lower:
                        continue  # Already sent request

                    seen_urls.add(profile_url)

                    # Extract title from remaining lines
                    title = ""
                    location = ""
                    for line in lines[1:]:
                        line_clean = line.strip()
                        if not line_clean:
                            continue
                        # Skip degree markers, buttons, and action text
                        if re.match(r'^[\u2022\s]*(1st|2nd|3rd\+?)\s*$', line_clean):
                            continue
                        if any(skip in line_clean.lower() for skip in [
                            "connect", "message", "follow", "pending",
                            "current:", "mutual connection"
                        ]):
                            continue
                        if not title:
                            title = line_clean
                        elif not location:
                            location = line_clean

                    people.append({
                        "full_name": name,
                        "first_name": name.split()[0] if name else "",
                        "linkedin_url": profile_url,
                        "title": title or "N/A",
                        "company": location or "TBD",
                    })
                    print(f"    [+] {name} - {title[:50]}", flush=True)

                except (StaleElementReferenceException, NoSuchElementException):
                    continue

            if len(people) >= num_targets:
                break

            # Try next page
            try:
                next_btn = self.driver.find_element(By.CSS_SELECTOR,
                    "button[aria-label='Next'], button.artdeco-pagination__button--next"
                )
                if next_btn.is_enabled():
                    _js_click(self.driver, next_btn)
                    _human_delay(2.0, 4.0)
                else:
                    break
            except NoSuchElementException:
                break

        print(f"[+] Found {len(people)} unconnected people on LinkedIn.", flush=True)
        return people

    def visit_and_connect(self, person: dict, message: str) -> str:
        url = person.get("linkedin_url", "")
        if not url:
            return "error"

        name = person.get("full_name", "?")
        first_name = _extract_first_name(name)

        try:
            # If a previous connect click navigated away, recover by switching to
            # any surviving window handle before trying to navigate.
            try:
                _ = self.driver.current_url
            except Exception:
                handles = self.driver.window_handles
                if handles:
                    self.driver.switch_to.window(handles[-1])
                else:
                    print(f"    [!] No browser windows left — cannot continue.", flush=True)
                    return "error"

            print(f"[*] Visiting {name}: {url}", flush=True)
            self.driver.get(url)
            _human_delay(3.0, 5.0)

            _close_modal_if_present(self.driver)

            # Check for 404 / auth wall
            page_status = _is_profile_404(self.driver)
            if page_status == "404":
                print(f"    [!] Profile not found (404) for {name}.", flush=True)
                return "error"
            if page_status == "authwall":
                print(f"    [!] Auth wall hit -- may need to re-login.", flush=True)
                return "error"

            # Scrape real name from profile h1
            try:
                h1 = self.driver.find_element(By.TAG_NAME, "h1")
                real_name = h1.text.strip()
                if real_name:
                    person["full_name"] = real_name
                    person["first_name"] = real_name.split()[0]
                    name = real_name
                    first_name = _extract_first_name(name)
            except Exception:
                pass

            # Scrape headline/company
            try:
                el = self.driver.find_element(By.CSS_SELECTOR, "div.text-body-medium")
                txt = el.text.strip()
                if txt:
                    person["company"] = txt
            except Exception:
                pass

            # Check already connected / pending
            status = _check_already_connected(self.driver, first_name)
            if status == "already_connected":
                print(f"    [i] Already connected with {name}.", flush=True)
                return "skipped"
            if status == "already_pending":
                print(f"    [i] Pending request for {name}.", flush=True)
                return "skipped"

            # --- Find Connect button (all strategies) ---
            connect_result = _find_connect_button(self.driver, name)

            if connect_result is None:
                print(f"    [!] No Connect button found for {name}.", flush=True)
                return "skipped"

            # If it wasn't already clicked from dropdown, click it now.
            # LinkedIn 2025 uses <a> tags with href='/preload/custom-invite/?vanityName=...'
            # Clicking them always navigates (React handler never fires), so we navigate
            # to the href directly for a reliable invite flow.
            connect_href = None
            used_href_nav = False
            if connect_result != "clicked_from_dropdown":
                try:
                    tag = connect_result.tag_name.upper()
                    if tag == "A":
                        raw = connect_result.get_attribute("href") or ""
                        if raw.startswith("/"):
                            connect_href = "https://www.linkedin.com" + raw
                        elif raw.startswith("http"):
                            connect_href = raw
                except Exception:
                    pass

                if connect_href and "custom-invite" in connect_href:
                    print(f"    [>] Using invite URL: {connect_href}", flush=True)
                    self.driver.get(connect_href)
                    _human_delay(2.5, 4.0)
                    used_href_nav = True
                else:
                    print(f"    [>] Clicking Connect...", flush=True)
                    if not _js_click(self.driver, connect_result):
                        # Retry once by re-finding the button
                        print(f"    [i] Retrying Connect click...", flush=True)
                        connect_result = _find_connect_button(self.driver, name)
                        if not connect_result or connect_result == "clicked_from_dropdown":
                            pass  # dropdown click already happened
                        elif not _js_click(self.driver, connect_result):
                            print(f"    [!] Connect click failed for {name}.", flush=True)
                            return "error"
                    _human_delay(1.5, 2.5)

            # --- Handle connection modal ---
            # Close any chat popups that might interfere
            # IMPORTANT: Only target msg-overlay elements, never artdeco-modal buttons
            try:
                for cb in self.driver.find_elements(By.CSS_SELECTOR,
                    "div.msg-overlay-list-bubble button[aria-label*='Close'], "
                    "div.msg-overlay-bubble-header button.msg-overlay-bubble-header__control, "
                    "aside.msg-overlay-container button[aria-label*='close']"
                ):
                    # Safety: skip if inside an artdeco-modal (connection dialog)
                    try:
                        cb.find_element(By.XPATH, "./ancestor::div[contains(@class, 'artdeco-modal')]")
                        continue
                    except NoSuchElementException:
                        pass
                    if cb.is_displayed():
                        cb.click()
                        _human_delay(0.3, 0.5)
            except Exception:
                pass

            # Wait for connection dialog OR standalone invite page textarea
            try:
                WebDriverWait(self.driver, 8).until(
                    EC.presence_of_element_located((
                        By.CSS_SELECTOR,
                        "div[role='dialog'], div[role='alertdialog'], div.artdeco-modal, "
                        "div.send-invite, section.artdeco-modal, textarea"
                    ))
                )
                print(f"    [i] Invite form detected.", flush=True)
            except TimeoutException:
                # Nothing appeared.
                if used_href_nav:
                    print(f"    [!] Invite URL produced no form. Skipping.", flush=True)
                else:
                    print(f"    [!] No modal appeared -- trying to withdraw...", flush=True)
                    try:
                        for btn in self.driver.find_elements(By.XPATH,
                            "//button[contains(@aria-label, 'Pending')] | "
                            "//button[.//span[text()='Pending']]"
                        ):
                            if btn.is_displayed():
                                btn.click()
                                _human_delay(0.5, 1.0)
                                for confirm in self.driver.find_elements(By.XPATH,
                                    "//button[.//span[text()='Withdraw']] | "
                                    "//button[contains(@aria-label, 'Withdraw')]"
                                ):
                                    confirm.click()
                                    _human_delay(0.5, 1.0)
                                    print(f"    [i] Withdrew blank request.", flush=True)
                                break
                    except Exception:
                        pass
                return "skipped"

            # Validate this is actually a CONNECTION dialog (not a chat popup)
            is_connection_dialog = False
            for dialog in self.driver.find_elements(By.CSS_SELECTOR,
                "div[role='dialog'], div.artdeco-modal, section.artdeco-modal"
            ):
                if not dialog.is_displayed():
                    continue
                dialog_text = dialog.text.lower()
                if any(kw in dialog_text for kw in [
                    "add a note", "send invitation", "send now",
                    "how do you know", "connect", "invitation"
                ]):
                    is_connection_dialog = True
                    break

            if not is_connection_dialog:
                print(f"    [!] Dialog is not a connection dialog -- dismissing...", flush=True)
                try:
                    dismiss = self.driver.find_element(By.XPATH,
                        "//button[@aria-label='Dismiss'] | //button[.//span[text()='Not interested']]"
                    )
                    dismiss.click()
                    _human_delay(0.5, 1.0)
                except Exception:
                    pass
                # Wait for the real connection dialog
                try:
                    WebDriverWait(self.driver, 3).until(lambda d: any(
                        any(kw in (dlg.text or "").lower() for kw in ["add a note", "send invitation", "invitation"])
                        for dlg in d.find_elements(By.CSS_SELECTOR, "div[role='dialog']")
                        if dlg.is_displayed()
                    ))
                except TimeoutException:
                    print(f"    [!] No connection dialog. Refusing to send without a message.", flush=True)
                    return "skipped"

            # --- Detect Premium/email-required dialog ---
            # LinkedIn shows "enter their email to connect" for Premium users you
            # don't know. Send stays disabled until email is filled. We can't
            # connect without their email, so skip gracefully.
            try:
                for dialog in self.driver.find_elements(By.CSS_SELECTOR,
                    "div[role='dialog'], div.artdeco-modal"
                ):
                    if not dialog.is_displayed():
                        continue
                    dialog_text = dialog.text.lower()
                    if "enter their email" in dialog_text or "verify this member" in dialog_text:
                        print(f"    [!] Email required to connect with {name} (Premium). Skipping.", flush=True)
                        self._dismiss_dialog()
                        return "skipped"
            except Exception:
                pass

            # Handle "How do you know this person?" popover
            try:
                for btn in self.driver.find_elements(By.XPATH,
                    "//button[@aria-label='Other'] | "
                    "//button[.//span[text()='Other']] | "
                    "//label[contains(text(), 'Other')]"
                ):
                    if btn.is_displayed():
                        print(f"    [i] Handling 'How do you know?' -- selecting Other", flush=True)
                        btn.click()
                        _human_delay(0.5, 1.0)

                        # Try multiple selectors for the proceed button
                        proceed_clicked = False
                        for proceed_xpath in [
                            "//div[role='dialog']//button[@aria-label='Connect']",
                            "//div[role='dialog']//button[@aria-label='Send']",
                            "//div[role='dialog']//button[.//span[text()='Connect']]",
                            "//div[contains(@class, 'artdeco-modal')]//button[contains(@class, 'artdeco-button--primary')]",
                        ]:
                            try:
                                proceed = self.driver.find_element(By.XPATH, proceed_xpath)
                                if proceed.is_displayed():
                                    proceed.click()
                                    _human_delay(1.0, 2.0)
                                    proceed_clicked = True
                                    break
                            except NoSuchElementException:
                                continue

                        if not proceed_clicked:
                            print(f"    [!] Could not advance past 'How do you know?' for {name}.", flush=True)
                            self._dismiss_dialog()
                            return "skipped"

                        # Verify we advanced past the relationship screen
                        _human_delay(0.5, 1.0)
                        for dlg in self.driver.find_elements(By.CSS_SELECTOR, "div[role='dialog']"):
                            if dlg.is_displayed() and "how do you know" in dlg.text.lower():
                                print(f"    [!] Still stuck on 'How do you know?' for {name}.", flush=True)
                                self._dismiss_dialog()
                                return "skipped"

                        break
            except Exception:
                pass

            # --- Click "Add a note" (REQUIRED -- we never send without a note) ---
            # LinkedIn modal buttons require ActionChains click to trigger React
            # handlers — native .click() succeeds silently but doesn't fire events.
            note_added = False
            for xpath in [
                "//div[contains(@class,'artdeco-modal')]//button[@aria-label='Add a note']",
                "//div[role='dialog']//button[@aria-label='Add a note']",
                "//button[contains(@aria-label, 'Add a note')]",
                "//button[.//span[text()='Add a note']]",
                "//button[.//span[contains(text(),'Add a note')]]",
                "//button[contains(text(), 'Add a note')]",
            ]:
                try:
                    add_note_btn = WebDriverWait(self.driver, 5).until(
                        EC.element_to_be_clickable((By.XPATH, xpath))
                    )
                    # Use ActionChains for React compatibility
                    ActionChains(self.driver).move_to_element(add_note_btn).click().perform()
                    _human_delay(1.0, 2.0)

                    # Verify textarea appeared (confirms click worked)
                    textarea_appeared = False
                    for _ in range(3):
                        for sel in ["textarea[name='message']", "textarea#custom-message", "div[role='dialog'] textarea"]:
                            try:
                                ta = self.driver.find_element(By.CSS_SELECTOR, sel)
                                if ta.is_displayed():
                                    textarea_appeared = True
                                    break
                            except NoSuchElementException:
                                continue
                        if textarea_appeared:
                            break
                        time.sleep(0.5)

                    if textarea_appeared:
                        note_added = True
                        print(f"    [i] 'Add a note' clicked -- textarea visible.", flush=True)
                        break
                    else:
                        # Click didn't work, try next xpath
                        print(f"    [i] Click didn't reveal textarea, retrying...", flush=True)
                        continue
                except TimeoutException:
                    continue

            if not note_added:
                # Maybe textarea is already visible (some layouts skip "Add a note")
                print(f"    [i] 'Add a note' button not found -- checking for textarea directly...", flush=True)

            # --- Type message (REQUIRED) ---
            message_typed = False
            textarea = None
            for sel in [
                "textarea[name='message']",
                "textarea#custom-message",
                "div[role='dialog'] textarea",
                "div.artdeco-modal textarea",
                "div.send-invite textarea",
                "textarea.connect-button-send-invite__custom-message",
                "textarea",  # standalone invite page fallback
            ]:
                try:
                    textarea = self.driver.find_element(By.CSS_SELECTOR, sel)
                    if textarea.is_displayed():
                        break
                    textarea = None
                except NoSuchElementException:
                    continue

            if textarea:
                # Clear using select-all + backspace (BACK_SPACE clears selection on all platforms)
                textarea.click()
                _human_delay(0.2, 0.4)
                textarea.send_keys(Keys.COMMAND if platform.system() == "Darwin" else Keys.CONTROL, 'a')
                _human_delay(0.1, 0.2)
                textarea.send_keys(Keys.BACK_SPACE)
                _human_delay(0.2, 0.4)
                # Fallback if text remains
                remaining = textarea.get_attribute("value") or ""
                if remaining:
                    textarea.clear()
                    _human_delay(0.2, 0.3)

                for char in message:
                    textarea.send_keys(char)
                    time.sleep(random.uniform(0.02, 0.05))
                _human_delay(0.5, 1.0)

                # Use React's native input setter so LinkedIn's React state updates
                # and the Send button becomes enabled. Plain dispatchEvent alone is
                # not enough for React 16+ controlled components.
                self.driver.execute_script("""
                    var ta = arguments[0];
                    var msg = arguments[1];
                    try {
                        var setter = Object.getOwnPropertyDescriptor(
                            window.HTMLTextAreaElement.prototype, 'value'
                        ).set;
                        setter.call(ta, msg);
                    } catch(e) {}
                    ta.dispatchEvent(new Event('input', {bubbles: true}));
                    ta.dispatchEvent(new Event('change', {bubbles: true}));
                    ta.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true, key: 'a'}));
                """, textarea, message)
                _human_delay(1.0, 1.5)

                message_typed = True
                print(f"    [i] Message typed: {message[:60]}...", flush=True)
            else:
                print(f"    [!] Could not find message textarea.", flush=True)

            if not message_typed:
                # NEVER send without a message -- dismiss and skip
                print(f"    [!] Cancelling -- could not add note for {name}.", flush=True)
                self._dismiss_dialog()
                return "skipped"

            # Wait for LinkedIn JS to enable the Send button after typing
            _human_delay(1.5, 2.5)

            # --- Click Send ---
            # The Send button can be:
            #   - aria-label="Send invitation" (standard dialog after "Add a note")
            #   - aria-label="Send now" (some variants)
            #   - aria-label="Send" (rare)
            #   - Just text "Send" inside a <span> (Premium dialog)
            #   - Primary button inside artdeco-modal or div[role='dialog']
            #
            # The button starts DISABLED when textarea is empty and becomes
            # enabled after typing. We use element_to_be_clickable which
            # waits for enabled state, with a generous timeout.

            send_btn = self._find_send_button()

            if not send_btn:
                print(f"    [!] Could not find Send button for {name}.", flush=True)
                self._dismiss_dialog()
                return "error"

            # Use ActionChains for React compatibility (same as Add a note)
            try:
                ActionChains(self.driver).move_to_element(send_btn).click().perform()
                click_ok = True
            except Exception:
                click_ok = _js_click(self.driver, send_btn)
            if not click_ok:
                print(f"    [!] JS click on Send failed for {name}.", flush=True)
                self._dismiss_dialog()
                return "error"

            _human_delay(1.5, 2.5)

            # --- Post-send verification: modal should disappear ---
            send_verified = False
            for attempt in range(5):
                modal_still_open = False
                for dlg in self.driver.find_elements(By.CSS_SELECTOR,
                    "div.send-invite, div.artdeco-modal, div[role='dialog']"
                ):
                    if dlg.is_displayed():
                        dlg_text = dlg.text.lower()
                        if any(kw in dlg_text for kw in [
                            "send invitation", "add a note", "invitation", "connect"
                        ]):
                            modal_still_open = True
                            break

                if not modal_still_open:
                    send_verified = True
                    break

                # Retry Send click on second attempt
                if attempt == 1:
                    print(f"    [i] Modal still open, retrying Send click...", flush=True)
                    retry_btn = self._find_send_button()
                    if retry_btn:
                        _js_click(self.driver, retry_btn)

                time.sleep(1)

            if not send_verified:
                print(f"    [!] Modal did not close after Send for {name}.", flush=True)
                self._dismiss_dialog()
                return "error"

            # Check for LinkedIn error toasts
            try:
                for toast in self.driver.find_elements(By.CSS_SELECTOR,
                    "div.artdeco-toast-item, div[role='alert']"
                ):
                    if toast.is_displayed():
                        toast_text = toast.text.lower()
                        if any(kw in toast_text for kw in ["error", "failed", "couldn't", "limit"]):
                            print(f"    [!] LinkedIn error: {toast.text.strip()}", flush=True)
                            return "error"
            except Exception:
                pass

            print(f"    [+] Connection request with note SENT to {name}!", flush=True)
            return "connected"

        except Exception as e:
            print(f"[!] Error with {name}: {e}", flush=True)
            return "error"

    def _find_send_button(self):
        """Find the Send button in the connection modal. Tries multiple strategies."""
        # Strategy 1: XPath selectors with element_to_be_clickable (waits for enabled)
        xpaths = [
            "//button[@aria-label='Send invitation']",
            "//button[@aria-label='Send now']",
            "//button[@aria-label='Send']",
        ]
        for xpath in xpaths:
            try:
                btn = WebDriverWait(self.driver, 5).until(
                    EC.element_to_be_clickable((By.XPATH, xpath))
                )
                return btn
            except (TimeoutException, NoSuchElementException):
                continue

        # Strategy 2: CSS selectors for primary button in modal containers
        css_selectors = [
            "div.send-invite button.artdeco-button--primary",
            "div.artdeco-modal button.artdeco-button--primary",
            "div[role='dialog'] button.artdeco-button--primary",
            ".artdeco-modal button[aria-label*='Send']",
            "button[aria-label*='Send']",
            "button[type='submit']",  # standalone invite page fallback
        ]
        for sel in css_selectors:
            try:
                btn = WebDriverWait(self.driver, 3).until(
                    EC.element_to_be_clickable((By.CSS_SELECTOR, sel))
                )
                return btn
            except (TimeoutException, NoSuchElementException):
                continue

        # Strategy 3: Find "Send" button ONLY inside connection modal/dialog
        try:
            for modal in self.driver.find_elements(By.CSS_SELECTOR,
                "div.send-invite, div.artdeco-modal, section.artdeco-modal, div[role='dialog']"
            ):
                if not modal.is_displayed():
                    continue
                for btn in modal.find_elements(By.TAG_NAME, "button"):
                    text = btn.text.strip().lower()
                    if text in ("send", "send invitation", "send now") and btn.is_displayed() and btn.is_enabled():
                        return btn
        except Exception:
            pass

        # Strategy 4: Force-enable and click (LinkedIn disables until typing registers)
        try:
            for sel in [
                "div.send-invite button.artdeco-button--primary",
                "div.artdeco-modal button.artdeco-button--primary",
            ]:
                for btn in self.driver.find_elements(By.CSS_SELECTOR, sel):
                    if btn.is_displayed():
                        # Remove disabled attribute via JS
                        self.driver.execute_script(
                            "arguments[0].removeAttribute('disabled'); "
                            "arguments[0].classList.remove('artdeco-button--disabled');",
                            btn
                        )
                        time.sleep(0.5)
                        if btn.is_enabled():
                            return btn
        except Exception:
            pass

        return None

    def _dismiss_dialog(self):
        """Dismiss any open dialog/modal."""
        try:
            for btn in self.driver.find_elements(By.XPATH,
                "//button[@aria-label='Dismiss'] | //button[@aria-label='Close'] | "
                "//button[normalize-space()='Cancel'] | //button[.//span[text()='Dismiss']]"
            ):
                if btn.is_displayed():
                    btn.click()
                    _human_delay(0.5, 1.0)
                    return
        except Exception:
            pass
        try:
            self.driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
            time.sleep(1)
        except Exception:
            pass

    def close(self):
        print("[i] Chrome left open.", flush=True)
