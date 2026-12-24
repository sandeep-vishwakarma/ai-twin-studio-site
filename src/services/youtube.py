"""YouTube Data API v3: reading trends (API key) and publishing (OAuth as the channel owner)."""

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

UPLOAD_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
# Plan §6: every upload made with the digital twin is declared as altered/synthetic content.
# Deliberately a constant, not a parameter — no code path may upload without it.
CONTAINS_SYNTHETIC_MEDIA = True


class YouTubeConfigError(RuntimeError):
    pass


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().removesuffix("+00:00") + "Z"


class YouTubeReader:
    """Read-only access with an API key. Quota: search = 100 units, videos.list = 1 (10,000/day)."""

    def __init__(self, api_key: str, service: Any | None = None):
        if service is None:
            if not api_key:
                raise YouTubeConfigError("YOUTUBE_API_KEY is not set — see README › Google setup")
            from googleapiclient.discovery import build

            service = build("youtube", "v3", developerKey=api_key, cache_discovery=False)
        self.yt = service

    def most_popular(self, region: str, category_id: str, max_results: int = 50) -> list[dict]:
        from googleapiclient.errors import HttpError

        try:
            resp = (
                self.yt.videos()
                .list(
                    part="snippet,statistics,contentDetails",
                    chart="mostPopular",
                    regionCode=region,
                    videoCategoryId=category_id,
                    maxResults=max_results,
                )
                .execute()
            )
        except HttpError as e:  # some categories have no chart in some regions
            log.info("no chart for %s/%s: %s", region, category_id, e.status_code)
            return []
        return resp.get("items", [])

    def search_recent(
        self, query: str, published_after: datetime, duration: str, max_results: int = 25
    ) -> list[str]:
        """Most-viewed video ids for `query` since `published_after`. duration: short | medium | long."""
        resp = (
            self.yt.search()
            .list(
                part="id",
                q=query,
                type="video",
                order="viewCount",
                publishedAfter=_iso(published_after),
                videoDuration=duration,
                relevanceLanguage="en",
                maxResults=max_results,
            )
            .execute()
        )
        return [it["id"]["videoId"] for it in resp.get("items", []) if it.get("id", {}).get("videoId")]

    def videos(self, ids: list[str]) -> list[dict]:
        out: list[dict] = []
        for i in range(0, len(ids), 50):
            resp = (
                self.yt.videos()
                .list(part="snippet,statistics,contentDetails", id=",".join(ids[i : i + 50]))
                .execute()
            )
            out += resp.get("items", [])
        return out


class YouTubePublisher:
    """Uploads as the channel owner. First use opens a browser to sign in (`twin auth-youtube`)."""

    def __init__(self, client_secrets: Path, token_path: Path, account: str, service: Any | None = None):
        self.client_secrets = client_secrets
        self.token_path = token_path
        self.account = account
        self._yt = service

    @classmethod
    def from_settings(cls, s) -> "YouTubePublisher":
        return cls(
            s.secrets_path / "youtube_client_secret.json",
            s.secrets_path / "youtube_token.json",
            s.youtube_account,
        )

    def authorize(self, interactive: bool = False):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        creds = None
        if self.token_path.exists():
            creds = Credentials.from_authorized_user_file(str(self.token_path), UPLOAD_SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        if not creds or not creds.valid:
            if not interactive:
                raise YouTubeConfigError("YouTube not authorised — run `twin auth-youtube` once")
            if not self.client_secrets.exists():
                raise YouTubeConfigError(f"{self.client_secrets} missing — see README › Google setup")
            from google_auth_oauthlib.flow import InstalledAppFlow

            flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secrets), UPLOAD_SCOPES)
            creds = flow.run_local_server(
                port=0, login_hint=self.account, prompt="consent", access_type="offline"
            )
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(creds.to_json())
        self.token_path.chmod(0o600)
        return creds

    @property
    def yt(self):
        if self._yt is None:
            from googleapiclient.discovery import build

            self._yt = build("youtube", "v3", credentials=self.authorize(), cache_discovery=False)
        return self._yt

    def channel(self) -> dict:
        items = self.yt.channels().list(part="snippet", mine=True).execute().get("items", [])
        if not items:
            raise YouTubeConfigError(f"{self.account} has no YouTube channel yet — create one first")
        return items[0]

    def upload(self, path: Path, *, title: str, description: str, tags: list[str], category_id: str) -> str:
        from googleapiclient.http import MediaFileUpload

        body = {
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags[:30],
                "categoryId": category_id,
                "defaultLanguage": "en",
            },
            "status": {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False,
                "containsSyntheticMedia": CONTAINS_SYNTHETIC_MEDIA,
            },
        }
        media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        request = self.yt.videos().insert(part="snippet,status", body=body, media_body=media)
        response = None
        while response is None:
            _, response = request.next_chunk(num_retries=5)
        return response["id"]

    def set_thumbnail(self, video_id: str, image: Path) -> None:
        from googleapiclient.http import MediaFileUpload

        self.yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image))).execute()
