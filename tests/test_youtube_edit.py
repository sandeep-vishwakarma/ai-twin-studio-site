from unittest.mock import MagicMock

from src.languages import LANGS
from src.services.youtube import YouTubePublisher


def _publisher(description: str) -> tuple[YouTubePublisher, MagicMock]:
    yt = MagicMock()
    yt.videos().list().execute.return_value = {
        "items": [{"snippet": {"title": "T", "categoryId": "28", "tags": ["a"], "description": description,
                               "channelTitle": "not sent back"}}]
    }  # fmt: skip
    return YouTubePublisher(None, None, "x", service=yt), yt


def test_removes_disclosure_and_keeps_the_rest():
    pub, yt = _publisher(f"Hook line.\n\n{LANGS['en'].disclosure}\n\n#ai #tips")
    assert pub.remove_from_description("abc", [lang.disclosure for lang in LANGS.values()])
    body = yt.videos().update.call_args.kwargs["body"]
    assert body["snippet"] == {
        "title": "T",
        "categoryId": "28",
        "tags": ["a"],
        "description": "Hook line.\n\n#ai #tips",
    }


def test_clean_description_is_left_alone():
    pub, yt = _publisher("Hook line.\n\n#ai")
    assert not pub.remove_from_description("abc", [LANGS["hi"].disclosure])
    yt.videos().update.assert_not_called()
