"""YouTube Data API v3: reading trends (API key) and publishing (OAuth as the channel owner)."""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

UPLOAD_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    # edit your own uploads (titles / descriptions) — tokens from before this was added keep working
    # for uploads; `twin auth-youtube` asks again to add it
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
# Plan §6: every upload made with the digital twin is declared as altered/synthetic content.
# Deliberately a constant, not a parameter — no code path may upload without it.
CONTAINS_SYNTHETIC_MEDIA = True


class YouTubeConfigError(RuntimeError):
    pass


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().removesuffix("+00:00") + "Z"


class YouTubeReader:
    """Read-only access with an API key. Quota: search.list = 1 from its own 100/day bucket; videos.list = 1 unit (10,000/day pool)."""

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
        self,
        query: str,
        published_after: datetime,
        duration: str,
        max_results: int = 25,
        language: str = "en",
        region: str | None = None,
    ) -> list[str]:
        """Most-viewed video ids for `query` since `published_after`. duration: short | medium | long."""
        extra = {"regionCode": region} if region else {}
        resp = (
            self.yt.search()
            .list(
                part="id",
                q=query,
                type="video",
                order="viewCount",
                publishedAfter=_iso(published_after),
                videoDuration=duration,
                relevanceLanguage=language,
                maxResults=max_results,
                **extra,
            )
            .execute()
        )
        return [it["id"]["videoId"] for it in resp.get("items", []) if it.get("id", {}).get("videoId")]

    def channel_info(self, ref: str) -> dict | None:
        """A creator's channel by id (UC…) or @handle: {id, title, uploads, subscribers}. 1 unit."""
        key = (
            {"id": ref} if ref.startswith("UC") else {"forHandle": ref if ref.startswith("@") else f"@{ref}"}
        )
        items = (
            self.yt.channels()
            .list(part="snippet,contentDetails,statistics", **key)
            .execute()
            .get("items", [])
        )
        if not items:
            return None
        it = items[0]
        return {
            "id": it["id"],
            "title": it["snippet"]["title"],
            "uploads": it["contentDetails"]["relatedPlaylists"]["uploads"],
            "subscribers": int(it.get("statistics", {}).get("subscriberCount", 0) or 0),
        }

    def playlist_videos(self, playlist_id: str, max_results: int = 25) -> list[str]:
        """Newest video ids of a playlist (a channel's uploads). 1 unit."""
        resp = (
            self.yt.playlistItems()
            .list(part="contentDetails", playlistId=playlist_id, maxResults=max_results)
            .execute()
        )
        return [it["contentDetails"]["videoId"] for it in resp.get("items", [])]

    def subscribers(self, channel_ids: list[str]) -> dict[str, int]:
        """Subscriber counts by channel id (hidden counts come back as 0). 1 unit per 50."""
        out: dict[str, int] = {}
        for i in range(0, len(channel_ids), 50):
            resp = self.yt.channels().list(part="statistics", id=",".join(channel_ids[i : i + 50])).execute()
            out |= {
                it["id"]: int(it.get("statistics", {}).get("subscriberCount", 0) or 0)
                for it in resp.get("items", [])
            }
        return out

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
    def from_channel(cls, s, ch) -> "YouTubePublisher":
        """One sign-in per channel, stored in that channel's token file."""
        from src.channels import token_path

        return cls(s.secrets_path / "youtube_client_secret.json", token_path(s, ch), s.youtube_account)

    @classmethod
    def from_settings(cls, s, slug: str = "main-en") -> "YouTubePublisher":
        from src import channels

        return cls.from_channel(s, channels.get(s, slug))

    def authorize(self, interactive: bool = False):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        creds = None
        if self.token_path.exists():
            # the scopes this token was granted (asking for more on refresh would fail)
            creds = Credentials.from_authorized_user_file(str(self.token_path))
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        missing = bool(creds and interactive and not creds.has_scopes(UPLOAD_SCOPES))
        if not creds or not creds.valid or missing:
            if not interactive:
                raise YouTubeConfigError("YouTube not authorised — run `twin auth-youtube` once")
            if not self.client_secrets.exists():
                raise YouTubeConfigError(f"{self.client_secrets} missing — see README › Google setup")
            from google_auth_oauthlib.flow import InstalledAppFlow

            flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secrets), UPLOAD_SCOPES)
            creds = flow.run_local_server(
                # select_account: lets you pick which channel (Brand Account) this sign-in uploads to
                port=0,
                login_hint=self.account,
                prompt="consent select_account",
                access_type="offline",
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

    def stats(self) -> dict:
        """Your channel's public numbers: {id, title, subscribers, hidden, views, videos}. 1 unit."""
        items = self.yt.channels().list(part="snippet,statistics", mine=True).execute().get("items", [])
        if not items:
            raise YouTubeConfigError(f"{self.account} has no YouTube channel yet — create one first")
        st = items[0].get("statistics", {})
        return {
            "id": items[0]["id"],
            "title": items[0].get("snippet", {}).get("title", ""),
            "subscribers": int(st.get("subscriberCount", 0) or 0),
            "hidden": bool(st.get("hiddenSubscriberCount")),
            "views": int(st.get("viewCount", 0) or 0),
            "videos": int(st.get("videoCount", 0) or 0),
        }

    def subscriber_list(self, max_pages: int = 4) -> tuple[list[dict], int, int]:
        """People subscribed to your channel — YouTube only lists those whose subscriptions are public.
        Returns (people, how many YouTube says it can list, API calls made). 1 unit per page of 50."""
        people: list[dict] = []
        total, token, calls = 0, None, 0
        while calls < max_pages:
            resp = (
                self.yt.subscriptions()
                .list(part="subscriberSnippet", mySubscribers=True, maxResults=50, pageToken=token)
                .execute()
            )
            calls += 1
            total = int(resp.get("pageInfo", {}).get("totalResults", 0) or 0)
            for it in resp.get("items", []):
                sn = it.get("subscriberSnippet", {})
                thumbs = sn.get("thumbnails", {})
                people.append({
                    "channel_id": sn.get("channelId", ""),
                    "name": sn.get("title", ""),
                    "about": (sn.get("description") or "")[:160],
                    "avatar": (thumbs.get("default") or thumbs.get("medium") or {}).get("url", ""),
                })  # fmt: skip
            token = resp.get("nextPageToken")
            if not token:
                break
        return people, total, calls

    def upload(
        self,
        path: Path,
        *,
        title: str,
        description: str,
        tags: list[str],
        category_id: str,
        privacy: str = "private",
        language: str = "en",
        synthetic: bool = CONTAINS_SYNTHETIC_MEDIA,
        made_for_kids: bool = False,
    ) -> str:
        from googleapiclient.http import MediaFileUpload

        body = {
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags[:30],
                "categoryId": category_id,
                "defaultLanguage": language,
                "defaultAudioLanguage": language,
            },
            "status": {
                "privacyStatus": privacy,
                "selfDeclaredMadeForKids": made_for_kids,
                "containsSyntheticMedia": synthetic,
            },
        }
        media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        request = self.yt.videos().insert(part="snippet,status", body=body, media_body=media)
        response = None
        while response is None:
            _, response = request.next_chunk(num_retries=5)
        return response["id"]

    def remove_from_description(self, video_id: str, lines: list[str]) -> bool:
        """Drop these paragraphs from an uploaded video's description. True if it changed."""
        items = self.yt.videos().list(part="snippet", id=video_id).execute().get("items", [])
        if not items:
            raise YouTubeConfigError(f"video {video_id} not found on this channel")
        snippet = items[0]["snippet"]
        old = snippet.get("description", "")
        new = old
        for line in lines:
            new = new.replace(line, "")
        new = re.sub(r"\n{3,}", "\n\n", new).strip()
        if new == old.strip():
            return False
        keep = ("title", "categoryId", "tags", "defaultLanguage", "defaultAudioLanguage")
        body = {
            "id": video_id,
            "snippet": {k: snippet[k] for k in keep if k in snippet} | {"description": new},
        }
        self.yt.videos().update(part="snippet", body=body).execute()
        return True

    def create_playlist(self, title: str, description: str = "", privacy: str = "public") -> str:
        """A new playlist on this channel (50 units)."""
        body = {
            "snippet": {"title": title[:150], "description": description[:5000]},
            "status": {"privacyStatus": privacy},
        }
        return self.yt.playlists().insert(part="snippet,status", body=body).execute()["id"]

    def add_to_playlist(self, playlist_id: str, video_id: str) -> None:
        """Append a video to a playlist (50 units)."""
        body = {
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        }
        self.yt.playlistItems().insert(part="snippet", body=body).execute()

    def comment(self, video_id: str, text: str) -> str:
        """A top-level comment from the channel itself (50 units). Pinning isn't possible through the API."""
        body = {
            "snippet": {"videoId": video_id, "topLevelComment": {"snippet": {"textOriginal": text[:10000]}}}
        }
        return self.yt.commentThreads().insert(part="snippet", body=body).execute()["id"]

    def set_thumbnail(self, video_id: str, image: Path) -> None:
        from googleapiclient.http import MediaFileUpload

        self.yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image))).execute()
