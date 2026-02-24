"""
WhatsApp Scheduler: scheduled messages (with AI variation) and photos via WhatsApp Web.
"""

from __future__ import annotations

import logging
import os
import random
import sys
import time
from datetime import date
from pathlib import Path

# Load .env so GEMINI_API_KEY (and other vars) work without setting them in the terminal
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import schedule
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# -----------------------------------------------------------------------------
# Config (env + defaults)
# -----------------------------------------------------------------------------
PROFILE_DIR = os.environ.get("WHATSAPP_PROFILE_DIR") or os.path.expanduser("~/.whatsapp-profile")
# If set, use this ChromeDriver; otherwise Selenium Manager auto-downloads one matching your Chrome version.
CHROMEDRIVER_PATH = os.environ.get("CHROMEDRIVER_PATH") or None
PHOTO_BANK_DIR = os.environ.get("PHOTO_BANK_DIR") or os.path.join(os.path.dirname(__file__) or ".", "photos")
TIME_JITTER_MAX_SECONDS = int(os.environ.get("TIME_JITTER_MAX_SECONDS", "180"))
SCHEDULE_FILE = os.environ.get("SCHEDULE_FILE") or "schedule.txt"
HOLIDAYS_FILE = os.environ.get("HOLIDAYS_FILE") or os.path.join(os.path.dirname(__file__) or ".", "holidays.txt")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

# Image extensions for photo bank folders
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}

# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# Gemini: message variation
# -----------------------------------------------------------------------------
def get_message_variation(template: str) -> str:
    """
    Paraphrase the template using Gemini (same meaning, different wording).
    Returns the original template on failure or if API key is missing.
    """
    if not template or not template.strip():
        return template
    if not GEMINI_API_KEY:
        logger.warning("GEMINI_API_KEY not set; using original message.")
        return template

    prompt = (
        "You are rephrasing a daily status update meant for my mom (wake up, office, meals, going/returning home, etc.). "
        "Keep the exact same meaning and keep it in Hinglish (Hindi + English mix). "
        "Make it sound casual, natural and believable—like something I’d actually text. "
        "Output only the rephrased message, nothing else: no quotes, no explanation, no extra lines."
    )
    # Free-tier models first (set GEMINI_MODEL in .env to force a specific model)
    models_to_try = [
        os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
    ]
    seen = set()
    for model in models_to_try:
        if not model or model in seen:
            continue
        seen.add(model)
        try:
            from google import genai

            client = genai.Client(api_key=GEMINI_API_KEY)
            response = client.models.generate_content(
                model=model,
                contents=f"{prompt}\n\n{template}",
            )
            if response and response.text:
                result = response.text.strip()
                if result:
                    return result
        except Exception as e:
            logger.warning("Gemini variation failed with %s (%s); trying next model.", model, e)
    return template


# -----------------------------------------------------------------------------
# Photo bank: resolve file or folder to image path
# -----------------------------------------------------------------------------
def resolve_photo_path(payload: str) -> str | None:
    """
    Resolve payload to an absolute image path.
    - If payload looks like a path (contains / or \\) or exists as path: use it.
    - Else treat as folder name under PHOTO_BANK_DIR and pick a random image.
    Returns None if no image found.
    """
    payload = payload.strip()
    if not payload:
        return None

    base = Path(PHOTO_BANK_DIR)
    # Absolute or path-like
    if "/" in payload or "\\" in payload:
        p = Path(payload)
        if not p.is_absolute():
            p = base / p
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS:
            return str(p.resolve())
        if p.is_dir():
            images = [f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTENSIONS]
            if images:
                return str(random.choice(images).resolve())
        return None

    # Folder name under photo bank
    folder = base / payload
    if folder.is_dir():
        images = [f for f in folder.iterdir() if f.suffix.lower() in IMAGE_EXTENSIONS]
        if images:
            return str(random.choice(images).resolve())
    # Single file under photo bank
    if folder.is_file() and folder.suffix.lower() in IMAGE_EXTENSIONS:
        return str(folder.resolve())
    return None


# -----------------------------------------------------------------------------
# Holidays and frequency (days) for schedule
# -----------------------------------------------------------------------------
def load_holidays(file_path: str) -> tuple[set[tuple[int, int, int]], set[tuple[int, int]]]:
    """
    Load holiday dates from file. Returns (specific_dates, annual_dates).
    - specific_dates: set of (year, month, day) for YYYY-MM-DD lines.
    - annual_dates: set of (month, day) for MM-DD lines (every year).
    """
    specific: set[tuple[int, int, int]] = set()
    annual: set[tuple[int, int]] = set()
    if not os.path.exists(file_path):
        return specific, annual
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if len(line) == 10 and line[4] == "-" and line[7] == "-":
                try:
                    y, m, d = int(line[:4]), int(line[5:7]), int(line[8:10])
                    specific.add((y, m, d))
                except ValueError:
                    logger.warning("Invalid holiday date (use YYYY-MM-DD or MM-DD): %s", line)
            elif len(line) == 5 and line[2] == "-":
                try:
                    m, d = int(line[:2]), int(line[3:5])
                    annual.add((m, d))
                except ValueError:
                    logger.warning("Invalid holiday date (use YYYY-MM-DD or MM-DD): %s", line)
            else:
                logger.warning("Invalid holiday date (use YYYY-MM-DD or MM-DD): %s", line)
    return specific, annual


def is_holiday(
    d: date,
    specific: set[tuple[int, int, int]],
    annual: set[tuple[int, int]],
) -> bool:
    """Return True if d is in specific (exact date) or annual (month, day) sets."""
    if (d.year, d.month, d.day) in specific:
        return True
    if (d.month, d.day) in annual:
        return True
    return False


# Day name -> weekday (0=Monday, 6=Sunday)
_DAY_NAMES: dict[str, int] = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
}


def parse_frequency_days(freq: str) -> set[int] | None:
    """
    Parse frequency string into allowed weekdays (0=Monday .. 6=Sunday).
    Returns None if invalid. Supports: daily, weekdays, weekends, or mon,tue,wed,...
    """
    f = freq.strip().lower()
    if not f:
        return None
    if f == "daily":
        return set(range(7))
    if f == "weekdays":
        return {0, 1, 2, 3, 4}
    if f == "weekends":
        return {5, 6}
    # Comma-separated day names
    days: set[int] = set()
    for part in f.split(","):
        part = part.strip().lower()
        if part in _DAY_NAMES:
            days.add(_DAY_NAMES[part])
        else:
            return None
    return days if days else None


# -----------------------------------------------------------------------------
# WhatsApp Web: driver and chat
# -----------------------------------------------------------------------------
def _chrome_options() -> Options:
    opts = Options()
    opts.add_argument(f"--user-data-dir={PROFILE_DIR}")
    opts.add_argument("--start-maximized")
    return opts


# WhatsApp Web selectors (DOM changes often; update if automation breaks)
SEARCH_BOX_SELECTORS = [
    (By.XPATH, '//div[@contenteditable="true"][@data-tab="3"]'),
    (By.CSS_SELECTOR, "div[contenteditable='true'][data-tab='3']"),
    (By.CSS_SELECTOR, "#side div[contenteditable='true']"),
    (By.CSS_SELECTOR, "header + div div[contenteditable='true'], [data-testid='chat-list-search'] div[contenteditable='true']"),
    (By.CSS_SELECTOR, "div.copyable-text.selectable-text[contenteditable='true']"),
    (By.XPATH, "//div[contains(@class,'copyable-text') and @contenteditable='true']"),
]
MESSAGE_INPUT_SELECTORS = [
    (By.XPATH, '//div[@contenteditable="true"][@data-tab="10"]'),
    (By.CSS_SELECTOR, "div[contenteditable='true'][data-tab='10']"),
    (By.CSS_SELECTOR, "div[contenteditable='true'].selectable-text"),
]
WAIT_TIMEOUT = 25


def _find_element(driver: webdriver.Chrome, selectors: list[tuple], timeout: int = WAIT_TIMEOUT):
    """Try each selector in order until one is found."""
    wait = WebDriverWait(driver, timeout)
    for by, value in selectors:
        try:
            el = wait.until(EC.presence_of_element_located((by, value)))
            if el.is_displayed():
                return el
        except Exception:
            continue
    raise LookupError(f"Could not find element with any of {len(selectors)} selectors")


def _open_chat(driver: webdriver.Chrome, contact_name: str) -> None:
    """Open WhatsApp Web and select the given contact."""
    driver.get("https://web.whatsapp.com")
    time.sleep(5)

    search_box = _find_element(driver, SEARCH_BOX_SELECTORS)
    search_box.click()
    time.sleep(0.5)
    search_box.send_keys(contact_name)
    time.sleep(2)

    contact = WebDriverWait(driver, 15).until(
        EC.element_to_be_clickable((By.XPATH, f'//span[@title="{contact_name}"]'))
    )
    contact.click()
    time.sleep(2)


def _create_driver() -> webdriver.Chrome:
    """Create Chrome driver. Uses CHROMEDRIVER_PATH if set, else webdriver-manager (ignores stale driver in PATH)."""
    opts = _chrome_options()
    if CHROMEDRIVER_PATH and os.path.isfile(CHROMEDRIVER_PATH):
        return webdriver.Chrome(service=Service(CHROMEDRIVER_PATH), options=opts)
    from webdriver_manager.chrome import ChromeDriverManager
    service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=opts)


def send_message(contact_name: str, message_text: str) -> None:
    """Open WhatsApp Web, open chat with contact_name, send message_text, then quit."""
    logger.info("Sending message to %s: %s", contact_name, message_text[:50] + ("..." if len(message_text) > 50 else ""))

    driver = _create_driver()
    try:
        _open_chat(driver, contact_name)
        input_box = _find_element(driver, MESSAGE_INPUT_SELECTORS)
        input_box.click()
        input_box.send_keys(Keys.CONTROL + "a")
        input_box.send_keys(Keys.BACKSPACE)
        input_box.send_keys(message_text)
        input_box.send_keys(Keys.ENTER)
        logger.info("Message sent.")
    except Exception as e:
        logger.error("Failed to send message: %s", e)
    finally:
        time.sleep(2)
        driver.quit()


def send_photo(contact_name: str, image_path: str, caption: str = "") -> None:
    """
    Open WhatsApp Web, open chat, attach image at image_path, optionally add caption, send.
    WhatsApp Web DOM may change; attachment selectors might need updates.
    """
    logger.info("Sending photo to %s: %s", contact_name, image_path)

    driver = _create_driver()
    try:
        _open_chat(driver, contact_name)
        # Attachment button
        attachment = driver.find_element(By.XPATH, '//div[@title="Attach"]')
        attachment.click()
        time.sleep(1)
        # File input (accepts images)
        file_input = driver.find_element(
            By.XPATH,
            '//input[@accept="image/*,video/mp4,video/3gpp,video/quicktime"]',
        )
        file_input.send_keys(os.path.abspath(image_path))
        time.sleep(3)
        if caption:
            caption_box = driver.find_element(By.XPATH, '//div[@contenteditable="true"][@data-tab="10"]')
            caption_box.click()
            time.sleep(0.5)
            caption_box.send_keys(caption)
            time.sleep(0.5)
        send_btn = driver.find_element(By.XPATH, '//span[@data-icon="send"]')
        send_btn.click()
        logger.info("Photo sent.")
    except Exception as e:
        logger.error("Failed to send photo: %s", e)
    finally:
        time.sleep(2)
        driver.quit()


# -----------------------------------------------------------------------------
# Schedule loader: new format + backward compat + jitter
# -----------------------------------------------------------------------------
def load_schedule(
    file_path: str,
    holiday_specific: set[tuple[int, int, int]] | None = None,
    holiday_annual: set[tuple[int, int]] | None = None,
) -> None:
    """
    Load schedule from CSV. Supports:
    - New format: Time,Frequency,Type,Payload,Contact[,Extra]
      For message: Extra = use AI (yes/no, default yes). For photo: Extra = Caption.
    - Backward compat: Time,Frequency,Message,Contact (treated as message, AI on).
    - Frequency: daily, weekdays, weekends, or mon,tue,wed,... (specific days).
    """
    if not os.path.exists(file_path):
        logger.warning("Schedule file not found: %s", file_path)
        return

    specific = holiday_specific or set()
    annual = holiday_annual or set()

    with open(file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",", 5)]  # max 6 columns
        try:
            if len(parts) == 4:
                # Backward compat: Time, Frequency, Message, Contact
                time_str, freq, payload, contact = parts
                row_type = "message"
                caption = ""
                use_ai = True
            elif len(parts) >= 5:
                time_str, freq, row_type, payload, contact = parts[0], parts[1], parts[2], parts[3], parts[4]
                row_type = row_type.lower()
                extra = parts[5] if len(parts) > 5 else ""
                if row_type == "message":
                    caption = ""
                    use_ai = extra.lower() not in ("no", "0", "false", "off") if extra else True
                else:
                    caption = extra
                    use_ai = False
            else:
                logger.warning("Skipping malformed line: %s", line)
                continue

            if row_type not in ("message", "photo"):
                logger.warning("Skipping invalid type '%s' in line: %s", row_type, line)
                continue

            allowed_weekdays = parse_frequency_days(freq)
            if allowed_weekdays is None:
                logger.warning("Skipping invalid frequency: %s", freq)
                continue

            def run_job(
                rt=row_type,
                pl=payload,
                c=contact,
                cap=caption,
                ai=use_ai,
                weekdays=allowed_weekdays,
                spec=specific,
                ann=annual,
            ) -> None:
                today = date.today()
                if is_holiday(today, spec, ann):
                    logger.info("Skipping (holiday): %s to %s", pl[:30] + ("..." if len(pl) > 30 else ""), c)
                    return
                if weekdays is not None and today.weekday() not in weekdays:
                    logger.info("Skipping (not scheduled for today): %s to %s", pl[:30] + ("..." if len(pl) > 30 else ""), c)
                    return
                time.sleep(random.randint(0, TIME_JITTER_MAX_SECONDS))
                if rt == "message":
                    text = (get_message_variation(pl) or pl) if ai else pl
                    send_message(c, text)
                else:
                    path = resolve_photo_path(pl)
                    if path:
                        send_photo(c, path, cap)
                    else:
                        logger.error("No image found for photo payload: %s", pl)

            schedule.every().day.at(time_str).do(run_job)
            ai_tag = "ai=on" if (row_type == "message" and use_ai) else ("ai=off" if row_type == "message" else "")
            logger.info(
                "Scheduled: %s at %s to %s → %s %s %s",
                freq,
                time_str,
                contact,
                row_type,
                payload[:40] + ("..." if len(payload) > 40 else ""),
                ai_tag,
            )
        except Exception as e:
            logger.warning("Error parsing line: %s — %s", line, e)


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------
def main() -> None:
    if not GEMINI_API_KEY:
        logger.warning("GEMINI_API_KEY not set; message variation disabled.")
    if not os.path.isdir(PHOTO_BANK_DIR):
        logger.info("Photo bank dir not found (optional): %s", PHOTO_BANK_DIR)

    holiday_specific, holiday_annual = load_holidays(HOLIDAYS_FILE)
    if holiday_specific or holiday_annual:
        logger.info("Loaded holidays: %s specific, %s annual", len(holiday_specific), len(holiday_annual))
    load_schedule(SCHEDULE_FILE, holiday_specific, holiday_annual)
    logger.info("Scheduler is running (jitter up to %s s).", TIME_JITTER_MAX_SECONDS)
    while True:
        schedule.run_pending()
        time.sleep(1)


def _test_gemini_key() -> bool:
    """Call Gemini with a simple prompt. Returns True if key works and prints the response."""
    if not GEMINI_API_KEY:
        logger.error("GEMINI_API_KEY not set. Add it to .env or set the env var.")
        return False
    models_to_try = [
        os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
    ]
    from google import genai
    client = genai.Client(api_key=GEMINI_API_KEY)
    for model in models_to_try:
        if not model:
            continue
        try:
            response = client.models.generate_content(
                model=model,
                contents="Reply with exactly: Key works!",
            )
            if response and response.text:
                logger.info("Gemini key OK. Model: %s", model)
                logger.info("Response: %s", response.text.strip())
                return True
        except Exception as e:
            logger.warning("Model %s failed: %s", model, e)
    logger.error("All models failed. Key may be invalid or quota exceeded.")
    return False


if __name__ == "__main__":
    # Key test (no WhatsApp): python main.py --test-key
    if len(sys.argv) >= 2 and sys.argv[1] == "--test-key":
        ok = _test_gemini_key()
        sys.exit(0 if ok else 1)
    # Quick test: python main.py --test "ContactName" "Your message"
    # Optional: python main.py --test "ContactName" "Template" --ai  (use Gemini to vary the message)
    if len(sys.argv) >= 4 and sys.argv[1] == "--test":
        contact = sys.argv[2]
        message = sys.argv[3]
        use_ai = "--ai" in sys.argv
        if use_ai:
            message = get_message_variation(message) or message
        logger.info("Test send to %s (AI=%s)", contact, use_ai)
        send_message(contact, message)
        sys.exit(0)
    main()
