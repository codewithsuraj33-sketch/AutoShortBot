import os
import subprocess
import asyncio
import uuid
import re
import json
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from openai import OpenAI
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from telegram import Update
from telegram.error import NetworkError, TimedOut
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes, MessageHandler, filters

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
DOWNLOAD_FOLDER = "downloads"
FFMPEG_PATH = os.getenv("FFMPEG_PATH") or ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube"]
YOUTUBE_TOKEN_PATH = Path("youtube_token.json")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None

os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)


async def cleanup_files(paths, delay_seconds=180):
    await asyncio.sleep(delay_seconds)
    for path in paths:
        await delete_file_with_retries(path)


async def delete_file_with_retries(path, retries=8, retry_delay=15):
    for _ in range(retries):
        try:
            if not os.path.exists(path):
                return
            os.remove(path)
            return
        except OSError:
            await asyncio.sleep(retry_delay)


def is_valid_http_url(value):
    try:
        parsed = urlparse(value.strip())
    except Exception:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def is_low_quality_title(text):
    normalized = (text or "").strip().lower()
    if not normalized:
        return True
    bad_patterns = [
        "video posted by",
        "posted by",
        "instagram",
        "reel",
        "original audio",
    ]
    return any(pattern in normalized for pattern in bad_patterns)


def clean_caption_for_title(text):
    if not text:
        return ""
    cleaned = re.sub(r"https?://\S+", "", text)
    cleaned = re.sub(r"[@#]\w+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|:,.")
    return cleaned


def pick_title_from_caption(raw_title, raw_description):
    lines = [line.strip() for line in (raw_description or "").splitlines() if line.strip()]
    candidate = ""

    for line in lines:
        cleaned_line = clean_caption_for_title(line)
        if not cleaned_line:
            continue
        if is_low_quality_title(cleaned_line):
            continue
        candidate = cleaned_line
        break

    if not candidate:
        cleaned_title = clean_caption_for_title(raw_title)
        if cleaned_title and not is_low_quality_title(cleaned_title):
            candidate = cleaned_title

    if not candidate:
        candidate = clean_caption_for_title(raw_description) or clean_caption_for_title(raw_title)

    return candidate[:100] if candidate else "Instagram Reel Upload"


def upload_to_youtube(video_path, title, description, tags):
    credentials = get_youtube_credentials()

    youtube = build("youtube", "v3", credentials=credentials)

    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": title,
                "description": description,
                "tags": tags,
                "categoryId": "22",
            },
            "status": {
                "privacyStatus": "public",
            },
        },
        media_body=MediaFileUpload(video_path),
    )

    response = request.execute()
    return response["id"]


def add_link_to_video_description(video_id, link_url):
    credentials = get_youtube_credentials()
    youtube = build("youtube", "v3", credentials=credentials)

    video_response = youtube.videos().list(part="snippet", id=video_id).execute()
    items = video_response.get("items") or []
    if not items:
        raise RuntimeError("Uploaded video not found for description update.")

    snippet = items[0].get("snippet") or {}
    current_description = (snippet.get("description") or "").rstrip()
    link_block = f"There is the link\n{link_url}"

    if "There is the link" in current_description:
        updated_description = re.sub(
            r"There is the link\s*\n[^\n\r]*",
            link_block,
            current_description,
            count=1,
        )
    else:
        if current_description:
            updated_description = f"{current_description}\n\n{link_block}"
        else:
            updated_description = link_block

    update_snippet = {
        "title": snippet.get("title", "Untitled"),
        "description": updated_description[:5000],
        "categoryId": snippet.get("categoryId", "22"),
    }

    tags = snippet.get("tags")
    if isinstance(tags, list):
        update_snippet["tags"] = tags

    youtube.videos().update(
        part="snippet",
        body={
            "id": video_id,
            "snippet": update_snippet,
        },
    ).execute()

def get_youtube_credentials(required_scopes=None):
    scopes = required_scopes or YOUTUBE_SCOPES

    def load_env_token_credentials():
        raw_json = os.getenv("YOUTUBE_TOKEN_JSON")
        if not raw_json:
            return None
        try:
            token_data = json.loads(raw_json)
            return Credentials.from_authorized_user_info(token_data, scopes=scopes)
        except Exception:
            return None

    def authorize_with_scopes(scopes):
        credentials = load_env_token_credentials()

        if credentials is None and YOUTUBE_TOKEN_PATH.is_file():
            credentials = Credentials.from_authorized_user_file(str(YOUTUBE_TOKEN_PATH), scopes=scopes)

        if credentials and credentials.expired and credentials.refresh_token:
            try:
                credentials.refresh(Request())
            except Exception:
                credentials = None

        if not credentials or not credentials.valid:
            client_config = resolve_client_secret_config()
            flow = InstalledAppFlow.from_client_config(client_config, scopes)
            credentials = flow.run_local_server(port=0)

        return credentials

    credentials = authorize_with_scopes(scopes)

    if credentials and not os.getenv("YOUTUBE_TOKEN_JSON"):
        YOUTUBE_TOKEN_PATH.write_text(credentials.to_json(), encoding="utf-8")

    return credentials


def build_youtube_metadata(info, source_link):
    raw_title = (info.get("title") or "").strip()
    raw_description = (info.get("description") or "").strip()
    raw_tags = info.get("tags") if isinstance(info.get("tags"), list) else []

    hashtag_pattern = re.compile(r"#\w+")
    hashtags = []
    seen_hashtags = set()
    for text in (raw_title, raw_description):
        for match in hashtag_pattern.findall(text):
            key = match.lower()
            if key not in seen_hashtags:
                seen_hashtags.add(key)
                hashtags.append(match)

    tags = []
    seen_tags = set()
    for item in raw_tags:
        if not isinstance(item, str):
            continue
        cleaned = item.strip().replace("#", "")
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen_tags:
            seen_tags.add(key)
            tags.append(cleaned)

    for hashtag in hashtags:
        cleaned = hashtag.replace("#", "")
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen_tags:
            seen_tags.add(key)
            tags.append(cleaned)

    if "shorts" not in seen_tags:
        tags.append("shorts")

    tags = tags[:30]

    title = pick_title_from_caption(raw_title, raw_description)

    # If title has space and available room, append top hashtags for better discoverability.
    hash_tokens = [h for h in hashtags if len(h) <= 25]
    for token in hash_tokens:
        candidate = f"{title} {token}".strip()
        if len(candidate) > 100:
            break
        if token.lower() not in title.lower():
            title = candidate

    if raw_description:
        description = raw_description
    else:
        description = raw_title if raw_title else "Uploaded from Instagram Reel."

    if hashtags:
        description = f"{description}\n\n{' '.join(hashtags)}"

    description = f"{description}\n\nSource: {source_link}"

    return title, description[:5000], tags


def generate_ai_metadata(topic_text):
    if client is None:
        raise RuntimeError("OPENAI_API_KEY is not configured.")

    prompt = f"""
    You are a YouTube Shorts growth expert.
    Use this input topic/caption and generate metadata that can improve CTR and retention:

    {topic_text}

    Rules:
    - Title must be under 90 characters, specific, curiosity-driven, non-generic.
    - Description should be 2-4 short lines with a clear hook and CTA.
    - Provide exactly 15 hashtags, relevant and SEO-friendly.
    - Avoid repeating same words and avoid clickbait spam.
    - Keep language natural and audience-friendly.

    Format strictly:
    TITLE: <one line>
    DESCRIPTION: <multi-line>
    HASHTAGS: #tag1 #tag2 #tag3 ...
    """

    response = client.chat.completions.create(
        model="gpt-4.1-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.9,
    )

    return response.choices[0].message.content


def parse_ai_metadata(ai_text, fallback_title, fallback_description, fallback_tags):
    title = fallback_title
    description = fallback_description
    tags = list(fallback_tags)

    title_match = re.search(r"TITLE:\s*(.+?)(?:\n[A-Z_ ]+:|$)", ai_text, flags=re.DOTALL)
    desc_match = re.search(r"DESCRIPTION:\s*(.+?)(?:\n[A-Z_ ]+:|$)", ai_text, flags=re.DOTALL)
    hashtags_match = re.search(r"HASHTAGS:\s*(.+)$", ai_text, flags=re.DOTALL)

    if title_match:
        ai_title = title_match.group(1).strip().splitlines()[0][:100]
        if ai_title and not is_low_quality_title(ai_title):
            title = ai_title

    if desc_match:
        description = desc_match.group(1).strip()[:5000]

    if hashtags_match:
        parsed_tags = []
        seen = set()
        for hashtag in re.findall(r"#([A-Za-z0-9_]+)", hashtags_match.group(1)):
            normalized = hashtag.lower()
            if normalized not in seen:
                seen.add(normalized)
                parsed_tags.append(hashtag)
        if parsed_tags:
            tags = parsed_tags[:30]

    if "shorts" not in {t.lower() for t in tags}:
        tags.append("shorts")

    cleaned_tags = []
    seen_cleaned = set()
    for tag in tags:
        tag_text = str(tag).strip().replace("#", "")
        if not tag_text:
            continue
        key = tag_text.lower()
        if key in seen_cleaned:
            continue
        seen_cleaned.add(key)
        cleaned_tags.append(tag_text[:30])

    return title, description, cleaned_tags[:30]


def resolve_client_secret_config():
    client_secret_json = os.getenv("GOOGLE_CLIENT_SECRET_JSON")
    if client_secret_json:
        try:
            parsed = json.loads(client_secret_json)
            if isinstance(parsed, dict) and parsed:
                return parsed
        except Exception as e:
            raise RuntimeError("GOOGLE_CLIENT_SECRET_JSON is not valid JSON.") from e

    base = Path("client_secret.json")

    if base.is_file():
        try:
            return json.loads(base.read_text(encoding="utf-8"))
        except Exception as e:
            raise RuntimeError("client_secret.json exists but cannot be parsed.") from e

    if base.is_dir():
        nested = base / "client_secret.json"
        if nested.is_file():
            try:
                return json.loads(nested.read_text(encoding="utf-8"))
            except Exception as e:
                raise RuntimeError(
                    "client_secret.json/client_secret.json exists but cannot be parsed."
                ) from e

        json_files = list(base.glob("*.json"))
        if len(json_files) == 1:
            try:
                return json.loads(json_files[0].read_text(encoding="utf-8"))
            except Exception as e:
                raise RuntimeError(
                    f"{json_files[0].name} exists in client_secret.json folder but cannot be parsed."
                ) from e
        raise FileNotFoundError(
            "client_secret.json is a folder. Put OAuth JSON file at project root as 'client_secret.json' "
            "or keep exactly one .json file inside that folder."
        )

    raise FileNotFoundError(
        "client_secret.json file not found. Download OAuth client file and place it in project root."
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Send Instagram Reel link")


async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    link = update.message.text.strip()
    pending_video_id = context.user_data.get("pending_link_video_id")
    if pending_video_id:
        if not is_valid_http_url(link):
            await update.message.reply_text("Please send a valid URL starting with http:// or https://")
            return

        await update.message.reply_text("Adding link to YouTube description...")
        try:
            await asyncio.to_thread(add_link_to_video_description, pending_video_id, link)
            await update.message.reply_text("Done. Link added in description.")
            context.user_data.pop("pending_link_video_id", None)
        except HttpError as e:
            status_code = getattr(e.resp, "status", None)
            error_text = str(e)
            if status_code == 403 and "insufficient" in error_text.lower():
                await update.message.reply_text(
                    "YouTube permission scope is insufficient for description update.\n"
                    "Delete youtube_token.json and send the link again to re-authorize with required scopes."
                )
            else:
                await update.message.reply_text(f"Failed to add link\n{e}")
        except Exception as e:
            await update.message.reply_text(f"Failed to add link\n{e}")
        return

    job_id = uuid.uuid4().hex[:8]
    input_video = None
    output_video = None
    await update.message.reply_text("Downloading video...")

    ydl_opts = {
        "outtmpl": f"{DOWNLOAD_FOLDER}/video_{job_id}.%(ext)s",
        "format": "best",
        "overwrites": True,
    }

    try:
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(link, download=True)
                input_video = ydl.prepare_filename(info)
                duration = info.get("duration")
                title, description, tags = build_youtube_metadata(info, link)
                topic_text = (info.get("description") or info.get("title") or "").strip()
                if client and topic_text:
                    try:
                        ai_text = generate_ai_metadata(topic_text)
                        title, description, tags = parse_ai_metadata(ai_text, title, description, tags)
                    except Exception:
                        pass
        except Exception as e:
            await update.message.reply_text(f"Download failed\n{e}")
            return

        output_video = os.path.join(DOWNLOAD_FOLDER, f"final_video_{job_id}.mp4")

        if not input_video or not os.path.exists(input_video):
            await update.message.reply_text("Downloaded video not found")
            return

        await update.message.reply_text("Editing video...")

        # Escape drive-letter colon for FFmpeg drawtext parser on Windows.
        font_path = "C\\:/Windows/Fonts/arial.ttf"
        text_start = max(float(duration or 0) - 10.0, 0.0)

        command = [
            FFMPEG_PATH,
            "-i",
            input_video,
            "-vf",
            f"drawtext=fontfile='{font_path}':text='LINK IN DESCRIPTION':fontcolor=red:fontsize=44:box=1:boxcolor=black@0.6:boxborderw=20:x=(w-text_w)/2:y=80:enable=gte(t\\,{text_start:.2f})",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            output_video,
            "-y",
        ]

        try:
            process = subprocess.run(command, capture_output=True, text=True)
        except Exception as e:
            await update.message.reply_text(f"FFmpeg execution error\n{e}")
            return

        if process.returncode != 0:
            await update.message.reply_text(f"FFmpeg failed\n{process.stderr}")
            return

        if not os.path.exists(output_video):
            await update.message.reply_text("Edited video not created")
            return

        await update.message.reply_text("Uploading to YouTube...")

        try:
            video_id = await asyncio.to_thread(upload_to_youtube, output_video, title, description, tags)
            await update.message.reply_text(f"Uploaded successfully\nhttps://youtube.com/watch?v={video_id}")
            context.user_data["pending_link_video_id"] = video_id
            await update.message.reply_text("Now send the link to add under 'There is the link' in description.")
        except Exception as e:
            err_text = str(e)
            if "invalid_scope" in err_text.lower():
                await update.message.reply_text(
                    "YouTube upload failed: invalid OAuth scope.\n"
                    "Delete youtube_token.json, restart bot, and re-login Google.\n"
                    "Also ensure YouTube Data API v3 is enabled in your Google Cloud project."
                )
            else:
                await update.message.reply_text(f"YouTube upload failed\n{e}")

        await update.message.reply_text("Sending video...")

        file_size_mb = os.path.getsize(output_video) / (1024 * 1024)

        for attempt in range(1, 4):
            try:
                with open(output_video, "rb") as video_file:
                    await update.message.reply_video(
                        video=video_file,
                        read_timeout=600,
                        write_timeout=600,
                        connect_timeout=90,
                        pool_timeout=90,
                    )
                return
            except (TimedOut, NetworkError) as e:
                if attempt < 3:
                    await asyncio.sleep(2 * attempt)
                    continue
                await update.message.reply_text(
                    f"Video send timeout/network issue after retries.\nTrying as file...\nSize: {file_size_mb:.1f} MB\n{e}"
                )
            except Exception as e:
                await update.message.reply_text(f"Sending failed\n{e}")
                return

        for attempt in range(1, 4):
            try:
                with open(output_video, "rb") as video_file:
                    await update.message.reply_document(
                        document=video_file,
                        filename=os.path.basename(output_video),
                        read_timeout=600,
                        write_timeout=600,
                        connect_timeout=90,
                        pool_timeout=90,
                    )
                return
            except (TimedOut, NetworkError) as e:
                if attempt < 3:
                    await asyncio.sleep(2 * attempt)
                    continue
                await update.message.reply_text(f"Sending file also failed after retries\n{e}")
            except Exception as e:
                await update.message.reply_text(f"Sending file failed\n{e}")
                return
    finally:
        paths_to_cleanup = [path for path in (input_video, output_video) if path]
        if paths_to_cleanup:
            asyncio.create_task(cleanup_files(paths_to_cleanup, delay_seconds=180))


app = (
    ApplicationBuilder()
    .token(TOKEN)
    .read_timeout(300)
    .write_timeout(300)
    .connect_timeout(60)
    .pool_timeout(60)
    .build()
)

app.add_handler(CommandHandler("start", start))
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))

print("Bot is running...")
if not TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is required. Set it as an environment variable.")
app.run_polling()
