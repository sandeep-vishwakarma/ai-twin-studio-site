"""Telegram Bot API (httpx): sends you content for approval and reads your button taps.

Only messages and button taps from TELEGRAM_CHAT_ID are acted on.
"""

from pathlib import Path
from typing import Any

import httpx

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # Bot API limit for sendVideo


class TelegramConfigError(RuntimeError):
    pass


def buttons(*rows: list[tuple[str, str]]) -> dict:
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


class Telegram:
    def __init__(self, token: str, chat_id: str, client: httpx.Client | None = None):
        if not token or not chat_id:
            raise TelegramConfigError(
                "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set — see README › Phone approval"
            )
        self.chat_id = str(chat_id)
        self.http = client or httpx.Client(base_url=f"https://api.telegram.org/bot{token}/", timeout=120)

    @classmethod
    def from_settings(cls, s) -> "Telegram":
        return cls(s.telegram_bot_token, s.telegram_chat_id)

    def _call(self, method: str, files: dict | None = None, **params: Any) -> Any:
        for attempt in (1, 2):
            try:
                if files:
                    for _, (_, fh, *_rest) in files.items():
                        fh.seek(0)  # a retry must re-send the whole file
                    # Fresh connection for uploads: a reused idle keep-alive socket that Telegram already
                    # closed fails mid-upload with "Broken pipe".
                    resp = self.http.post(
                        method,
                        data={k: _form(v) for k, v in params.items()},
                        files=files,
                        headers={"Connection": "close"},
                        timeout=httpx.Timeout(30, write=300, read=300),
                    )
                else:
                    resp = self.http.post(method, json=params)
                break
            except httpx.TransportError:
                if attempt == 2:
                    raise
        payload = resp.json()
        if not payload.get("ok"):
            raise RuntimeError(f"telegram {method}: {payload.get('description')}")
        return payload["result"]

    def send_text(self, text: str, markup: dict | None = None) -> int:
        params: dict[str, Any] = {"chat_id": self.chat_id, "text": text[:4096]}
        if markup:
            params["reply_markup"] = markup
        return self._call("sendMessage", **params)["message_id"]

    def send_file(self, kind: str, path: Path, caption: str, markup: dict | None = None) -> int:
        """kind: video | photo. Falls back to a text message when the file is too big for the Bot API."""
        if path.stat().st_size > MAX_UPLOAD_BYTES:
            return self.send_text(f"{caption}\n\n(file too large to preview: {path})", markup)
        params: dict[str, Any] = {"chat_id": self.chat_id, "caption": caption[:1024]}
        if markup:
            params["reply_markup"] = markup
        with path.open("rb") as f:
            method = {"video": "sendVideo", "photo": "sendPhoto"}[kind]
            mime = "video/mp4" if kind == "video" else "image/jpeg"
            return self._call(method, files={kind: (path.name, f, mime)}, **params)["message_id"]

    def taps(self, offset: int) -> tuple[list[tuple[str, str]], int]:
        """Button taps and typed /commands since `offset`: ([(callback_id, data), …], next_offset).
        A command comes back as (None, "cmd:/pause aiguru-hi"). Only your own chat is trusted."""
        updates = self._call(
            "getUpdates", offset=offset, timeout=0, allowed_updates=["callback_query", "message"]
        )
        taps: list[tuple[str | None, str]] = []
        for u in updates:
            offset = max(offset, u["update_id"] + 1)
            cq = u.get("callback_query")
            if cq and str(cq.get("message", {}).get("chat", {}).get("id")) == self.chat_id:
                taps.append((cq["id"], cq.get("data", "")))
            msg = u.get("message") or {}
            text = (msg.get("text") or "").strip()
            if text.startswith("/") and str(msg.get("chat", {}).get("id")) == self.chat_id:
                taps.append((None, f"cmd:{text}"))
        return taps, offset

    def ack(self, callback_id: str, text: str) -> None:
        self._call("answerCallbackQuery", callback_query_id=callback_id, text=text)


def _form(v: Any) -> Any:
    import json

    return json.dumps(v) if isinstance(v, dict | list) else v
