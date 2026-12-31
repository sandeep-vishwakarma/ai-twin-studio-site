"""Subscriber counts and lists per channel — cached so the portal never burns YouTube quota."""

from fastapi.testclient import TestClient

from src import channels, db
from src.portal import subscribers
from src.portal.api import create_app
from src.services.youtube import YouTubePublisher


class FakeYT:
    """Just enough of googleapiclient's youtube service."""

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def channels(self):
        return self

    def subscriptions(self):
        return self

    def list(self, **kw):
        self.calls.append(kw)
        self._kw = kw
        return self

    def execute(self):
        if "mine" in self._kw:
            return {"items": [{"id": "UC1", "snippet": {"title": "Mine"},
                               "statistics": {"subscriberCount": "1234", "viewCount": "99", "videoCount": "7"}}]}  # fmt: skip
        return self.pages[self._kw.get("pageToken")]


def person(i):
    return {
        "subscriberSnippet": {
            "channelId": f"UC{i}",
            "title": f"Fan {i}",
            "thumbnails": {"default": {"url": f"u{i}"}},
        }
    }


PAGES = {
    None: {"pageInfo": {"totalResults": 3}, "items": [person(1), person(2)], "nextPageToken": "p2"},
    "p2": {"pageInfo": {"totalResults": 3}, "items": [person(3)]},
}


def test_publisher_reads_stats_and_pages_through_public_subscribers():
    yt = FakeYT(PAGES)
    pub = YouTubePublisher(None, None, "me", service=yt)
    assert pub.stats() == {
        "id": "UC1",
        "title": "Mine",
        "subscribers": 1234,
        "hidden": False,
        "views": 99,
        "videos": 7,
    }
    people, total, calls = pub.subscriber_list()
    assert [p["name"] for p in people] == ["Fan 1", "Fan 2", "Fan 3"] and people[0]["avatar"] == "u1"
    assert (total, calls) == (3, 2)
    assert all(c.get("mySubscribers") for c in yt.calls[1:])


def test_counts_are_cached_and_skip_channels_without_sign_in(settings):
    ch = channels.all_channels(settings)[0]
    path = channels.token_path(settings, ch)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    made = []

    def publisher(s, c):
        made.append(c.slug)
        return YouTubePublisher(None, None, "me", service=FakeYT(PAGES))

    first = subscribers.counts(settings, publisher=publisher)
    assert first[ch.slug]["subscribers"] == 1234
    assert all(v == {"error": "not signed in"} for k, v in first.items() if k != ch.slug)
    subscribers.counts(settings, publisher=publisher)  # second read comes from the cache
    assert made == [ch.slug]
    subscribers.counts(settings, force=True, publisher=publisher)
    assert made == [ch.slug, ch.slug]
    with db.session(settings.db_path) as ses:
        assert db.quota_used(ses) == 2

    lst = subscribers.subscriber_list(settings, ch.slug, publisher=publisher)
    assert len(lst["people"]) == 3 and lst["public"] == 3
    assert subscribers.subscriber_list(settings, ch.slug, publisher=publisher)["people"] == lst["people"]
    assert made.count(ch.slug) == 3  # list fetched once, then cached


def test_api_subscriber_routes(settings):
    client = TestClient(create_app(settings))
    slug = channels.all_channels(settings)[0].slug
    assert client.get("/api/channels/subscribers").json()[slug] == {"error": "not signed in"}
    assert "isn't signed in" in client.get(f"/api/channels/{slug}/subscribers").json()["error"]
    assert client.get("/api/channels/nope/subscribers").status_code == 404
