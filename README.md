# AutoShortBot

<p align="center">
  <img src="https://img.shields.io/badge/Telegram-Bot-26A5E4?style=for-the-badge&logo=telegram&logoColor=white" />
  <img src="https://img.shields.io/badge/YouTube-Auto%20Upload-FF0000?style=for-the-badge&logo=youtube&logoColor=white" />
  <img src="https://img.shields.io/badge/FFmpeg-Video%20Editing-007808?style=for-the-badge&logo=ffmpeg&logoColor=white" />
  <img src="https://img.shields.io/badge/OpenAI-AI%20Metadata-412991?style=for-the-badge&logo=openai&logoColor=white" />
</p>

<p align="center">
  <b>From Instagram Reel link to edited video + YouTube upload in one Telegram chat flow.</b>
</p>

---

## What This Project Does

`AutoShortBot` is a Telegram bot that:

- takes an Instagram reel URL
- downloads the video using `yt-dlp`
- edits the video using `ffmpeg` (adds on-screen CTA text near the end)
- generates YouTube-ready title/description/tags (with optional OpenAI enhancement)
- uploads the final video to YouTube
- lets you send a link to auto-append it in YouTube description under:
  `There is the link`

---

## Features

- Fast reel download + processing workflow
- Auto metadata generation for YouTube
- Optional AI-optimized metadata via OpenAI API
- OAuth-based YouTube upload integration
- Retry logic for Telegram send failures (timeouts/network issues)
- Automatic cleanup of temporary files

---

## Tech Stack

- Python
- `python-telegram-bot`
- `yt-dlp`
- `ffmpeg`
- `google-api-python-client` + OAuth
- `openai` (optional metadata enhancement)

---

## Project Structure

```text
AutoShortBot/
├─ bot.py
├─ requirements.txt
├─ client_secret.json
├─ youtube_token.json          # generated after first Google OAuth login
├─ ffmpeg.exe
└─ downloads/
```

---

## Setup

### 1) Clone and enter project

```bash
git clone <your-repo-url>
cd AutoShortBot
```

### 2) Create virtual environment

```bash
python -m venv .venv
```

Windows:

```bash
.venv\Scripts\activate
```

macOS/Linux:

```bash
source .venv/bin/activate
```

### 3) Install dependencies

```bash
pip install -r requirements.txt
```

### 4) Configure environment variables

Set these before running:

- `TELEGRAM_BOT_TOKEN` (required)
- `OPENAI_API_KEY` (optional, for AI metadata improvement)

Windows PowerShell:

```powershell
$env:TELEGRAM_BOT_TOKEN="your_telegram_bot_token"
$env:OPENAI_API_KEY="your_openai_key"
```

### 5) Add Google OAuth file

- Download your OAuth client JSON from Google Cloud Console.
- Place it in project root as `client_secret.json`.
- Ensure YouTube Data API v3 is enabled in your Google Cloud project.

### 6) Run bot

```bash
python bot.py
```

---

## How To Use

1. Start your Telegram bot and send an Instagram reel URL.
2. Bot downloads + edits + uploads to YouTube.
3. After upload, bot asks for a link.
4. Send the link; bot appends it in YouTube description under:
   `There is the link`

---

## OAuth Notes

- First YouTube upload opens Google OAuth consent flow.
- Token is saved to `youtube_token.json`.
- If scope/auth errors occur, delete `youtube_token.json` and re-run bot to re-authorize.

---

## Important Security Note

- Do not hardcode secrets in source code.
- Use environment variables for all tokens/keys.
- Add sensitive files to `.gitignore`:
  - `youtube_token.json`
  - `client_secret.json` (if private)
  - `.env` (if used)

---

## Requirements

From current `requirements.txt`:

- `google-api-python-client==2.190.0`
- `google-auth==2.48.0`
- `google-auth-oauthlib==1.2.4`
- `openai==2.21.0`
- `python-telegram-bot==22.6`
- `yt-dlp==2026.2.4`

---

## Future Improvements

- Queue system for multiple parallel uploads
- Docker support
- Better logging and monitoring
- Auto thumbnail generation
- Multi-platform support (Reels, Shorts, TikTok links)

---

## License

Add your preferred license (MIT recommended for open-source projects).

