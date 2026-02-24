# WhatsApp Scheduler

Sends scheduled text messages and photos via WhatsApp Web. Text messages can be paraphrased with Google Gemini (same meaning, different wording). Optional time jitter and photo bank support.

## Requirements

- Python 3.9+
- Chrome browser. ChromeDriver is **auto-downloaded** by Selenium to match your Chrome version; optionally set `CHROMEDRIVER_PATH` to use a specific driver.
- [Google Gemini API key](https://aistudio.google.com/apikey) (optional; for message variation)

## Setup

```bash
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and set `GEMINI_API_KEY` if you want AI message variation.

1. Run once and log in to [WhatsApp Web](https://web.whatsapp.com) in the opened Chrome window; the profile is saved for next runs.
2. Edit `schedule.txt` with your times and contacts.

## Schedule format

**New format (message + photo):**

```text
# Time,Frequency,Type,Payload,Contact[,Caption]
# Type: message | photo
# Payload: message = text template (AI varied); photo = folder name under photo bank or path
# Caption: optional, for photo only
06:00,daily,message,Good morning!,Status Report
10:30,daily,photo,breakfast,Status Report,Breakfast krra hu
19:30,daily,photo,dinner,Status Report,Dinner krra hu
```

**Backward compatible (text only):** 4 columns are treated as message:

```text
Time,Frequency,Message,Contact
06:00,daily,Good morning!,Status Report
```

- **Frequency:** `daily` (every day), `weekdays` (Mon–Fri), `weekends` (Sat–Sun), or comma-separated days (e.g. `mon,wed,fri`). Case-insensitive.
- **Photo payload:** If it contains `/` or `\` it is treated as a path (file or folder). Otherwise it is a folder name under the photo bank directory (default `photos/`). For folders, a random image (`.jpg`, `.jpeg`, `.png`, etc.) is chosen each time.

## Holidays

Scheduled jobs are skipped on holidays. Create `holidays.txt` (or set `HOLIDAYS_FILE`) with one date per line:

- **Annual (every year):** `MM-DD` (e.g. `12-25`, `01-26`).
- **Specific date only:** `YYYY-MM-DD` (e.g. `2025-10-20`).

Lines starting with `#` and blank lines are ignored. If the file is missing or empty, no dates are excluded.

## Photo bank

Create a folder (default: `photos/`) and add subfolders or files:

```text
photos/
  breakfast/
    img1.jpg
    img2.png
  dinner/
    meal1.jpg
```

Set `PHOTO_BANK_DIR` to use another directory.

## Environment variables

| Variable | Description | Default |
|----------|-------------|---------|
| `GEMINI_API_KEY` | Google Gemini API key for message variation | (none) |
| `PHOTO_BANK_DIR` | Directory for photo bank | `photos` |
| `TIME_JITTER_MAX_SECONDS` | Max random delay (seconds) before each send | `180` |
| `SCHEDULE_FILE` | Schedule CSV path | `schedule.txt` |
| `HOLIDAYS_FILE` | Holiday dates file (skip sending on these days) | `holidays.txt` |
| `WHATSAPP_PROFILE_DIR` | Chrome profile for WhatsApp Web | `~/.whatsapp-profile` |
| `CHROMEDRIVER_PATH` | Path to chromedriver | (auto) |

## Run

```bash
python main.py
```

Keep the process running; jobs run at the scheduled times (with up to `TIME_JITTER_MAX_SECONDS` random delay). Jobs for specific weekdays or holidays are skipped when not applicable.

## Testing

Unit tests cover schedule parsing, frequency/days, holidays, photo path resolution, and message variation (no Chrome or Gemini calls):

```bash
pip install -r requirements.txt
python -m pytest tests/ -v
```

## Notes

- WhatsApp Web’s HTML can change; if sending messages or photos stops working, the XPaths in `main.py` may need to be updated (search for `contenteditable`, `data-tab`, `Attach`, `accept="image/*"`, etc.).
- Contact names must match exactly as in WhatsApp (chat title).
