#!/usr/bin/env python3
"""Generate the CSV, JSON, README, and Pages catalog from the video CSV."""

import csv
import html
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
CSV_PATH = DATA_DIR / "youtube_videos.csv"
JSON_PATH = DATA_DIR / "youtube_videos.json"
README_PATH = ROOT / "README.md"
PAGE_PATH = ROOT / "docs" / "index.html"
CSV_FIELDS = ("视频ID", "视频标题", "视频链接", "封面链接", "发布时间")


def extract_video_id(video_url):
    parsed = urlsplit(video_url)
    host = parsed.netloc.lower().removeprefix("www.")
    if host == "youtu.be":
        return parsed.path.strip("/").split("/")[0] or None

    if host not in {"youtube.com", "m.youtube.com", "music.youtube.com"}:
        return None

    query_video_id = parse_qs(parsed.query).get("v", [None])[0]
    if query_video_id:
        return query_video_id

    path_parts = [part for part in parsed.path.split("/") if part]
    if len(path_parts) >= 2 and path_parts[0] in {"shorts", "embed", "live", "v"}:
        return path_parts[1]
    return None


def is_https_url(value):
    parsed = urlsplit(value)
    return parsed.scheme == "https" and bool(parsed.netloc)


def read_videos(csv_path=CSV_PATH):
    with Path(csv_path).open(encoding="utf-8-sig", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        required_columns = {"视频标题", "视频链接", "封面链接"}
        missing_columns = required_columns - set(reader.fieldnames or ())
        if missing_columns:
            missing = ", ".join(sorted(missing_columns))
            raise ValueError(f"CSV 缺少必需列：{missing}")

        videos_by_id = {}
        for line_number, row in enumerate(reader, start=2):
            title = (row.get("视频标题") or "").strip()
            video_url = (row.get("视频链接") or "").strip()
            thumbnail_url = (row.get("封面链接") or "").strip()
            video_id = (row.get("视频ID") or "").strip() or extract_video_id(video_url)
            published_at = (row.get("发布时间") or "").strip()

            if (
                not video_id
                or not title
                or not is_https_url(video_url)
                or not is_https_url(thumbnail_url)
            ):
                raise ValueError(f"CSV 第 {line_number} 行标题、视频 ID 或 HTTPS 链接无效")

            videos_by_id[video_id] = {
                "video_id": video_id,
                "title": title,
                "video_url": video_url,
                "thumbnail_url": thumbnail_url,
                "published_at": published_at,
            }

    return list(videos_by_id.values())


def write_csv(videos):
    with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        for video in videos:
            writer.writerow(
                {
                    "视频ID": video["video_id"],
                    "视频标题": video["title"],
                    "视频链接": video["video_url"],
                    "封面链接": video["thumbnail_url"],
                    "发布时间": video["published_at"],
                }
            )


def build_readme(videos):
    lines = [
        "# YouTube 视频",
        "",
        "频道视频目录每 6 小时同步一次，按发布时间倒序展示。",
        "",
        "下载数据：[CSV](data/youtube_videos.csv) · [JSON](data/youtube_videos.json)",
        "",
        "## 配置与运行",
        "",
        "1. 在 [config.json](config.json) 设置 YouTube 频道地址，支持 `@handle`、`/channel/ID` 和 `/user/用户名`。",
        "2. 在 Google Cloud 启用 YouTube Data API v3，并在仓库 Settings → Secrets and variables → Actions 添加 `YOUTUBE_API_KEY`。没有密钥或 API 请求失败时，自动改用 yt-dlp。需要登录验证年龄的视频可能缺少发布时间。",
        "3. 到 Actions → Sync YouTube Videos → Run workflow 手动运行。启用独立站点时，在 Settings → Pages 将 Source 设为 GitHub Actions。",
        "",
        "本地运行先安装 `python3 -m pip install -r requirements.txt`，再执行 `python3 scripts/sync_videos.py`。同步按视频 ID 更新已有记录并追加新视频，保留源列表中暂时缺失的历史记录。",
        "GitHub 托管运行器上的 yt-dlp 可能遇到 YouTube 登录验证。配置 `YOUTUBE_API_KEY` 可优先使用官方接口。采集失败时保留上次的数据，无变化时跳过提交。",
        "",
        f"共收录 {len(videos)} 个视频。",
        "",
        "| 封面 | 标题 | 发布时间 | 链接 |",
        "| --- | --- | --- | --- |",
    ]

    for video in videos:
        title = html.escape(" ".join(video["title"].splitlines()), quote=True).replace("|", "&#124;")
        video_url = html.escape(video["video_url"], quote=True)
        thumbnail_url = html.escape(video["thumbnail_url"], quote=True)
        published_at = html.escape(video["published_at"][:10] or "—")
        lines.append(
            f'| <a href="{video_url}"><img src="{thumbnail_url}" alt="{title}" width="160"></a> '
            f'| <a href="{video_url}">{title}</a> | {published_at} '
            f'| <a href="{video_url}">YouTube</a> |'
        )

    return "\n".join(lines) + "\n"


def build_page(videos):
    rows = []
    for video in videos:
        title = html.escape(video["title"], quote=True)
        video_url = html.escape(video["video_url"], quote=True)
        thumbnail_url = html.escape(video["thumbnail_url"], quote=True)
        published_at = html.escape(video["published_at"][:10] or "—")
        rows.append(
            "          <tr>\n"
            f'            <td><a href="{video_url}" target="_blank" rel="noopener noreferrer">'
            f'<img src="{thumbnail_url}" alt="{title}" loading="lazy"></a></td>\n'
            f'            <td><a href="{video_url}" target="_blank" rel="noopener noreferrer">{title}</a></td>\n'
            f"            <td>{published_at}</td>\n"
            f'            <td><a href="{video_url}" target="_blank" rel="noopener noreferrer">YouTube</a></td>\n'
            "          </tr>"
        )

    return """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="light">
    <title>YouTube 视频</title>
    <style>
      :root { color-scheme: light; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: #1f2328; background: #fff; }
      body { margin: 0; }
      main { width: min(100% - 32px, 960px); margin: 40px auto; }
      h1 { margin: 0 0 8px; font-size: 1.7rem; }
      .count { margin: 0 0 24px; color: #656d76; }
      .table-wrap { overflow-x: auto; }
      table { width: 100%; border-collapse: collapse; }
      th, td { padding: 10px 12px; border-bottom: 1px solid #d1d9e0; text-align: left; vertical-align: middle; }
      th { color: #656d76; font-size: .9rem; font-weight: 600; }
      tbody tr:hover { background: #f6f8fa; }
      td:first-child { width: 184px; }
      td img { display: block; width: 160px; height: 90px; object-fit: cover; background: #f6f8fa; }
      a { color: #0969da; text-decoration: none; }
      a:hover { text-decoration: underline; }
      @media (max-width: 600px) { main { margin: 24px auto; } td:first-child { width: 136px; } td img { width: 120px; height: 68px; } }
    </style>
  </head>
  <body>
    <main>
      <h1>YouTube 视频</h1>
      <p class="count">共收录 """ + str(len(videos)) + """ 个视频</p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th scope="col">封面</th><th scope="col">标题</th><th scope="col">发布时间</th><th scope="col">链接</th></tr>
          </thead>
          <tbody>
""" + "\n".join(rows) + """
          </tbody>
        </table>
      </div>
    </main>
  </body>
</html>
"""


def write_catalog(videos):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_csv(videos)
    JSON_PATH.write_text(
        json.dumps(videos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    README_PATH.write_text(build_readme(videos), encoding="utf-8")
    PAGE_PATH.write_text(build_page(videos), encoding="utf-8")


def main():
    videos = read_videos()
    write_catalog(videos)
    print(f"已生成 CSV、JSON、README.md 和 docs/index.html，共 {len(videos)} 个视频。")


if __name__ == "__main__":
    main()
