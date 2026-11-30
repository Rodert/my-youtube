import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import sync_videos


class SyncVideosTests(unittest.TestCase):
    def test_api_collection_paginates_filters_private_and_deduplicates(self):
        channel = {
            "items": [
                {"contentDetails": {"relatedPlaylists": {"uploads": "uploads-id"}}}
            ]
        }
        first_page = {
            "items": [
                {
                    "status": {"privacyStatus": "public"},
                    "snippet": {
                        "title": "Public video",
                        "publishedAt": "2026-01-01T00:00:00Z",
                        "thumbnails": {"high": {"url": "https://example.com/cover.jpg"}},
                    },
                    "contentDetails": {
                        "videoId": "video-1",
                        "videoPublishedAt": "2026-01-01T00:00:00Z",
                    },
                },
                {
                    "status": {"privacyStatus": "unlisted"},
                    "snippet": {"title": "Unlisted video"},
                    "contentDetails": {"videoId": "video-2"},
                },
            ],
            "nextPageToken": "page-2",
        }
        second_page = {
            "items": [
                {
                    "status": {"privacyStatus": "public"},
                    "snippet": {
                        "title": "Second public video",
                        "thumbnails": {"default": {"url": "https://example.com/cover-2.jpg"}},
                    },
                    "contentDetails": {"videoId": "video-3"},
                }
            ]
        }

        video_details = {
            "items": [
                {
                    "id": item["contentDetails"]["videoId"],
                    "status": item["status"],
                    "snippet": {
                        "publishedAt": "2026-01-01T00:00:00Z",
                        **item["snippet"],
                    },
                }
                for item in first_page["items"] + second_page["items"]
            ]
        }
        second_page["items"].append(first_page["items"][0])
        with patch.object(
            sync_videos,
            "api_request",
            side_effect=[channel, first_page, second_page, video_details],
        ) as request:
            videos = sync_videos.fetch_from_youtube_api(
                "https://www.youtube.com/@example/videos", "test-key"
            )

        self.assertEqual([video["video_id"] for video in videos], ["video-1", "video-3"])
        self.assertEqual(videos[0]["published_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(request.call_count, 4)
        self.assertEqual(request.call_args.args[1]["id"], "video-1,video-2,video-3")

    def test_yt_dlp_only_fetches_missing_dates(self):
        entries = [
            {"ie_key": "Youtube", "id": "old", "title": "Updated title"},
            {"ie_key": "Youtube", "id": "new", "title": "New video"},
        ]
        details = [{"id": "new", "upload_date": "20261130"}]
        existing = [{"video_id": "old", "published_at": "2026-11-29"}]
        with patch.object(sync_videos, "yt_dlp_entries", side_effect=[entries, details]) as run:
            fetched = sync_videos.fetch_with_yt_dlp(
                "https://www.youtube.com/@example/videos", existing
            )
        self.assertEqual(run.call_args_list[0].args[0][-1], "https://www.youtube.com/@example")
        self.assertEqual(run.call_args.kwargs["input_text"], "https://www.youtube.com/watch?v=new\n")
        self.assertEqual(fetched[0]["title"], "Updated title")
        self.assertEqual(fetched[1]["published_at"], "2026-11-30")

    def test_yt_dlp_allows_only_age_restriction_errors_in_video_details(self):
        age_error = "ERROR: [youtube] restricted: Sign in to confirm your age."
        result = subprocess.CompletedProcess([], 1, '{"id":"public"}\n', age_error)
        with patch.object(sync_videos.subprocess, "run", return_value=result):
            self.assertEqual(sync_videos.fetch_yt_dlp_dates(["url"]), [{"id": "public"}])

        result.stderr += "\nERROR: [youtube] another: Connection timed out."
        with patch.object(sync_videos.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "Connection timed out"):
                sync_videos.fetch_yt_dlp_dates(["url"])

    def test_merge_updates_existing_records_and_keeps_unseen_records(self):
        existing = [
            {
                "video_id": "video-1",
                "title": "Old title",
                "video_url": "https://www.youtube.com/watch?v=video-1",
                "thumbnail_url": "https://example.com/old.jpg",
                "published_at": "",
            },
            {
                "video_id": "video-2",
                "title": "Existing video",
                "video_url": "https://www.youtube.com/watch?v=video-2",
                "thumbnail_url": "https://example.com/two.jpg",
                "published_at": "2025-01-01",
            },
        ]
        fetched = [
            {
                "video_id": "video-1",
                "title": "Updated title",
                "video_url": "https://www.youtube.com/watch?v=video-1",
                "thumbnail_url": "https://example.com/new.jpg",
                "published_at": "2026-01-01",
            },
            {
                "video_id": "video-1",
                "title": "Updated title",
                "video_url": "https://www.youtube.com/watch?v=video-1",
                "thumbnail_url": "https://example.com/new.jpg",
                "published_at": "2026-01-01",
            },
        ]

        merged = sync_videos.merge_videos(existing, fetched)

        self.assertEqual([video["video_id"] for video in merged], ["video-1", "video-2"])
        self.assertEqual(merged[0]["title"], "Updated title")
        self.assertEqual(merged[1]["title"], "Existing video")

    def test_collection_failure_does_not_write_catalog(self):
        with (
            patch.object(sync_videos, "load_config", return_value="https://www.youtube.com/@example/videos"),
            patch.object(sync_videos, "read_videos", return_value=[]),
            patch.object(sync_videos, "collect_videos", side_effect=RuntimeError("network error")),
            patch.object(sync_videos, "write_catalog") as write_catalog,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as error:
                sync_videos.main()

        self.assertEqual(error.exception.code, 1)
        write_catalog.assert_not_called()


if __name__ == "__main__":
    unittest.main()
