# 开发与维护

## GitHub 配置

1. 在 [config.json](config.json) 设置 YouTube 频道地址，支持 `@handle`、`/channel/ID` 和 `/user/用户名`。
2. 在 Google Cloud 启用 YouTube Data API v3，并在仓库 **Settings → Secrets and variables → Actions** 添加 `YOUTUBE_API_KEY`。没有密钥或 API 请求失败时，脚本会改用 yt-dlp。
3. 如需发布 GitHub Pages，在仓库 **Settings → Pages** 将 **Source** 设为 **GitHub Actions**。

## 视频同步

GitHub Actions 每周日 10:00（中国标准时间）同步一次，也可以在 **Actions → Sync YouTube Videos → Run workflow** 手动触发。

本地运行时，在仓库根目录执行：

```bash
python3 -m pip install -r requirements.txt
python3 scripts/sync_videos.py
```

同步按视频 ID 更新已有记录并追加新视频，保留源列表中暂时缺失的历史记录。采集失败时保留原有数据，无变化时跳过提交。

GitHub 托管运行器上的 yt-dlp 可能遇到 YouTube 登录验证。配置 `YOUTUBE_API_KEY` 可优先使用官方接口。需要登录验证年龄的视频可能缺少发布时间。

README 和 Pages 视频表格由 [scripts/generate_catalog.py](scripts/generate_catalog.py) 生成。可运行 `python3 scripts/generate_catalog.py`，用现有 CSV 重新生成页面和数据文件。
