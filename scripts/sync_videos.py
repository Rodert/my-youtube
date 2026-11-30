#!/usr/bin/env python3
"""Collect public videos from a YouTube channel and update the catalog."""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import Request, urlopen

from generate_catalog import CSV_PATH, read_videos, write_catalog


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
VIDEO_FIELDS = ("video_id", "title", "video_url", "thumbnail_url", "published_at")


def load_config(config_path=CONFIG_PATH):
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    channel_url = str(config.get("channel_url", "")).strip()
    parsed = urlsplit(channel_url)
    host = parsed.netloc.lower().removeprefix("www.")
    if parsed.scheme != "https" or host != "youtube.com":
        raise ValueError("config.json 中的 channel_url 必须是 HTTPS YouTube 频道地址")
    return channel_url


def channel_selector(channel_url):
    path_parts = [unquote(part) for part in urlsplit(channel_url).path.split("/") if part]
    if not path_parts:
        raise ValueError("频道地址中没有可识别的频道路径")

    if path_parts[0].startswith("@"):
        return "forHandle", path_parts[0][1:]
    if path_parts[0] == "channel" and len(path_parts) > 1:
        return "id", path_parts[1]
    if path_parts[0] == "user" and len(path_parts) > 1:
        return "forUsername", path_parts[1]
    raise ValueError("频道地址格式不支持 YouTube Data API，将尝试 yt-dlp")


def api_request(resource, params, api_key):
    query = dict(params)
    query["key"] = api_key
    request = Request(
        f"{YOUTUBE_API_BASE}/{resource}?{urlencode(query)}",
        headers={"Accept": "application/json", "User-Agent": "youtube-video-catalog/1.0"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        reason = ""
        try:
            response_body = json.loads(error.read().decode("utf-8"))
            api_errors = response_body.get("error", {}).get("errors", [])
            if api_errors:
                reason = api_errors[0].get("reason", "")
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        detail = f" ({reason})" if reason else ""
        raise RuntimeError(f"YouTube Data API {resource} failed with HTTP {error.code}{detail}") from None
    except URLError as error:
        raise RuntimeError(f"YouTube Data API network request failed: {error.reason}") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(f"YouTube Data API {resource} returned invalid JSON") from None


def preferred_thumbnail(thumbnails):
    if isinstance(thumbnails, dict):
        thumbnail_values = list(thumbnails.values())
    elif isinstance(thumbnails, list):
        thumbnail_values = thumbnails
    else:
        thumbnail_values = []

    thumbnail_values = [item for item in thumbnail_values if isinstance(item, dict) and item.get("url")]
    if thumbnail_values:
        largest = max(
            thumbnail_values,
            key=lambda item: (item.get("width") or 0) * (item.get("height") or 0),
        )
        return largest["url"]
    return ""


def fetch_from_youtube_api(channel_url, api_key):
    selector_name, selector_value = channel_selector(channel_url)
    channel_response = api_request(
        "channels",
        {"part": "contentDetails", selector_name: selector_value},
        api_key,
    )
    channels = channel_response.get("items", [])
    if not channels:
        raise RuntimeError("YouTube Data API did not find the configured channel")

    uploads_playlist = (
        channels[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
    )
    if not uploads_playlist:
        raise RuntimeError("YouTube Data API did not return the channel uploads playlist")

    upload_ids = {}
    page_token = None
    seen_page_tokens = set()
    while True:
        params = {
            "part": "contentDetails",
            "maxResults": 50,
            "playlistId": uploads_playlist,
        }
        if page_token:
            params["pageToken"] = page_token
        page = api_request("playlistItems", params, api_key)

        for item in page["items"]:
            upload_ids[item["contentDetails"]["videoId"]] = None

        page_token = page.get("nextPageToken")
        if not page_token:
            break
        if page_token in seen_page_tokens:
            raise RuntimeError("YouTube Data API repeated a page token")
        seen_page_tokens.add(page_token)

    video_ids = list(upload_ids)
    videos = []
    for start in range(0, len(video_ids), 50):
        batch = api_request(
            "videos",
            {"part": "snippet,status", "id": ",".join(video_ids[start:start + 50])},
            api_key,
        )
        for item in batch["items"]:
            snippet = item["snippet"]
            if item["status"]["privacyStatus"] != "public":
                continue
            if snippet.get("liveBroadcastContent") in {"live", "upcoming"}:
                continue
            video_id = item["id"]
            videos.append({
                "video_id": video_id,
                "title": snippet["title"],
                "video_url": f"https://www.youtube.com/watch?v={video_id}",
                "thumbnail_url": preferred_thumbnail(snippet.get("thumbnails"))
                or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                "published_at": snippet["publishedAt"],
            })
    return videos


def normalize_yt_dlp_date(entry):
    for field in ("release_timestamp", "timestamp"):
        timestamp = entry.get(field)
        if isinstance(timestamp, (int, float)):
            return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for field in ("release_date", "upload_date"):
        date_value = entry.get(field)
        if isinstance(date_value, str) and len(date_value) == 8 and date_value.isdigit():
            return f"{date_value[:4]}-{date_value[4:6]}-{date_value[6:8]}"
    return ""


def yt_dlp_entries(args, *, input_text=None, timeout=900):
    try:
        result = subprocess.run(
            ["yt-dlp", "--ignore-config", "--skip-download",
             "--no-warnings", *args],
            input=input_text,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError:
        raise RuntimeError("yt-dlp is not installed") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("yt-dlp timed out while reading the channel") from None

    errors = [line for line in result.stderr.splitlines() if line.startswith("ERROR:")]
    unexpected = [line for line in errors if not (
        input_text is not None and "Sign in to confirm your age" in line
    )]
    if unexpected or (result.returncode != 0 and not errors):
        detail = result.stderr.strip().splitlines()
        message = (unexpected or detail or ["unknown yt-dlp error"])[-1][:400]
        raise RuntimeError(f"yt-dlp failed: {message}")

    entries = []
    for line_number, line in enumerate(result.stdout.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise RuntimeError(f"yt-dlp returned invalid JSON on output line {line_number}: {error}") from None

    return entries


def fetch_with_yt_dlp(channel_url, existing=()):
    # Passing the channel root lets yt-dlp enumerate its video tabs.
    root_url = channel_url.split("?", 1)[0].rstrip("/")
    if root_url.rsplit("/", 1)[-1] in {"videos", "shorts", "streams", "featured"}:
        root_url = root_url.rsplit("/", 1)[0]
    entries = yt_dlp_entries(["--flat-playlist", "--dump-json", root_url])
    known_dates = {video["video_id"]: video["published_at"] for video in existing}
    videos_by_id = {}
    for entry in entries:
        if entry.get("ie_key") != "Youtube" or entry.get("live_status") in {"is_live", "is_upcoming"}:
            continue
        if entry.get("availability") in {"private", "unlisted", "subscriber_only", "premium_only", "needs_auth"}:
            continue
        video_id = str(entry.get("id") or "").strip()
        title = str(entry.get("title") or "").strip()
        if not video_id or not title:
            continue
        thumbnail_url = preferred_thumbnail(entry.get("thumbnails"))
        videos_by_id[video_id] = {
            "video_id": video_id,
            "title": title,
            "video_url": f"https://www.youtube.com/watch?v={video_id}",
            "thumbnail_url": thumbnail_url.split("?", 1)[0] if thumbnail_url
            else f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            "published_at": normalize_yt_dlp_date(entry),
        }

    missing = {
        video_id for video_id, video in videos_by_id.items()
        if not video["published_at"] and not known_dates.get(video_id)
    }
    if missing:
        urls = [videos_by_id[video_id]["video_url"] for video_id in sorted(missing)]
        details = fetch_yt_dlp_dates(urls)
        for entry in details:
            video_id = entry.get("id")
            if video_id not in missing:
                continue
            if entry.get("availability") in {"private", "unlisted", "subscriber_only", "premium_only", "needs_auth"}:
                del videos_by_id[video_id]
                missing.remove(video_id)
                continue
            published_at = normalize_yt_dlp_date(entry)
            if published_at:
                videos_by_id[video_id]["published_at"] = published_at
                missing.remove(video_id)
        if missing:
            print(f"yt-dlp could not determine dates for {len(missing)} videos.", file=sys.stderr)
    return list(videos_by_id.values())


def fetch_yt_dlp_dates(urls):
    return yt_dlp_entries(
        [
            "--ignore-errors", "--no-playlist", "--sleep-requests", "0.5",
            "--print", "%(.{id,availability,release_timestamp,timestamp,release_date,upload_date})j",
            "--batch-file", "-",
        ],
        input_text="\n".join(urls) + "\n",
        timeout=3300,
    )


def collect_videos(channel_url, api_key, existing=()):
    api_error = None
    if api_key:
        try:
            videos = fetch_from_youtube_api(channel_url, api_key)
            print(f"YouTube Data API returned {len(videos)} public videos.")
            return videos
        except Exception as error:
            api_error = error
            print(f"YouTube Data API failed, trying yt-dlp: {error}", file=sys.stderr)

    try:
        videos = fetch_with_yt_dlp(channel_url, existing)
        print(f"yt-dlp returned {len(videos)} public videos.")
        return videos
    except Exception as error:
        if api_error:
            raise RuntimeError(
                f"Both collection methods failed. Data API: {api_error}; yt-dlp: {error}"
            ) from None
        raise RuntimeError(f"yt-dlp collection failed: {error}") from None


def merge_videos(existing, fetched):
    merged = {video["video_id"]: video for video in existing}
    for video in fetched:
        video_id = video["video_id"]
        previous = merged.get(video_id, {})
        merged[video_id] = {
            field: video.get(field) or previous.get(field, "") for field in VIDEO_FIELDS
        }
    return sorted(
        merged.values(),
        key=lambda video: (video["published_at"], video["video_id"]),
        reverse=True,
    )


def main():
    try:
        channel_url = load_config()
        existing = read_videos() if CSV_PATH.exists() else []
        fetched = collect_videos(channel_url, os.environ.get("YOUTUBE_API_KEY", "").strip(), existing)
        videos = merge_videos(existing, fetched)
        write_catalog(videos)
        print(f"目录同步完成，共 {len(videos)} 个视频。")
    except Exception as error:
        print(f"视频采集失败，原有数据保持不变：{error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
