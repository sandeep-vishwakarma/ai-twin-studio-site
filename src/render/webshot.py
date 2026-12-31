"""Screenshots of official pages (government sites, Wikipedia) with the fact the voice-over states
highlighted, for "page" scenes (src/desks.SOURCE_KINDS). News sites are never shot — see desks.official.

Headless Chrome is driven over the DevTools protocol: the page is opened in a phone-like (Shorts) or
laptop-like (long videos) viewport, cookie banners / sticky bars / pop-ups are hidden, the first text that
contains one of the fact's numbers is marked in the channel colour and scrolled to the middle, then the
viewport is captured. Anything unexpected (no number found, slow site, paywall) raises WebshotError and the
caller shows our own article card instead.
"""

import asyncio
import base64
import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

from src.render.slides import chrome


class WebshotError(RuntimeError):
    pass


# CSS pixels and device scale: the screenshot fills the slide card's frame at full sharpness.
VIEWPORTS = {
    "portrait": {"width": 360, "height": 245, "deviceScaleFactor": 2.6, "mobile": True},
    "landscape": {"width": 1000, "height": 250, "deviceScaleFactor": 1.5, "mobile": False},
}

MARK_JS = """
(() => {
  const needles = NEEDLES, colour = COLOUR;
  for (const el of document.querySelectorAll('body *')) {
    const s = getComputedStyle(el);
    if (s.position === 'fixed' || s.position === 'sticky') el.style.setProperty('display', 'none', 'important');
  }
  for (const el of document.querySelectorAll('[class*="cookie" i],[id*="cookie" i],[class*="consent" i],[id*="consent" i],[class*="popup" i],[class*="modal" i]'))
    el.style.setProperty('display', 'none', 'important');
  // other people's photos and logos are never shown — only the page's text
  for (const el of document.querySelectorAll('img,picture,video,svg,canvas,iframe'))
    el.style.setProperty('visibility', 'hidden', 'important');
  document.documentElement.style.setProperty('overflow', 'auto', 'important');
  document.body.style.setProperty('overflow', 'auto', 'important');
  // the text holding the fact's number wins; else the one sharing most of its words (at least 3)
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node, best = null, bestScore = 0;
  while ((node = walker.nextNode())) {
    const t = node.nodeValue || '';
    if (t.trim().length < 3 || !node.parentElement || !node.parentElement.offsetHeight) continue;
    const low = t.toLowerCase();
    let score = 0;
    for (const n of needles) if (low.includes(n.toLowerCase())) score += /\d/.test(n) ? 10 : 1;
    if (score > bestScore) { best = node; bestScore = score; }
  }
  if (best && bestScore >= 3) {
    node = best;
    const mark = document.createElement('mark');
    mark.style.cssText = `background:${colour}88;color:inherit;padding:.1em .15em;border-radius:.2em;` +
      `box-shadow:0 0 0 .18em ${colour}88`;
    node.parentNode.replaceChild(mark, node);
    mark.appendChild(node);
    mark.scrollIntoView({block: 'center'});
    return true;
  }
  return false;
})()
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _cdp(ws_url: str, url: str, viewport: dict, js: str, timeout: float) -> bytes:
    import websockets

    async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as ws:
        ids = iter(range(1, 10_000))
        loaded = asyncio.Event()

        async def call(method: str, **params):
            mid = next(ids)
            await ws.send(json.dumps({"id": mid, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("method") == "Page.loadEventFired":
                    loaded.set()
                if msg.get("id") == mid:
                    if "error" in msg:
                        raise WebshotError(f"{method}: {msg['error'].get('message')}")
                    return msg.get("result", {})

        await call("Page.enable")
        await call("Emulation.setDeviceMetricsOverride", **viewport)
        await call("Page.navigate", url=url)
        deadline = time.monotonic() + timeout
        while not loaded.is_set() and time.monotonic() < deadline:
            try:
                msg = json.loads(
                    await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - time.monotonic()))
                )
            except TimeoutError:
                break
            if msg.get("method") == "Page.loadEventFired":
                loaded.set()
        await asyncio.sleep(1.5)  # late layout (web fonts, lazy text)
        found = await call("Runtime.evaluate", expression=js, returnByValue=True)
        if not found.get("result", {}).get("value"):
            raise WebshotError("the fact's number isn't on the page")
        await asyncio.sleep(0.6)
        shot = await call("Page.captureScreenshot", format="png")
        return base64.b64decode(shot["data"])


def capture(url: str, out: Path, needles: list[str], portrait: bool, colour: str = "#FFD400",
            timeout: float = 25.0) -> Path:  # fmt: skip
    """Shoot `url` with the first text holding one of `needles` highlighted; PNG at `out`."""
    if not needles:
        raise WebshotError("no number to highlight")
    profile = Path(tempfile.mkdtemp(prefix="webshot-"))
    port = _free_port()
    proc = subprocess.Popen(
        [chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
         "--no-default-browser-check", "--mute-audio", f"--user-data-dir={profile}",
         f"--remote-debugging-port={port}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        ws_url = None
        for _ in range(50):
            try:
                pages = httpx.get(f"http://127.0.0.1:{port}/json/list", timeout=1).json()
                ws_url = next((p["webSocketDebuggerUrl"] for p in pages if p.get("type") == "page"), None)
                if ws_url:
                    break
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.2)
        if not ws_url:
            raise WebshotError("Chrome didn't start")
        js = MARK_JS.replace("NEEDLES", json.dumps(needles)).replace("COLOUR", json.dumps(colour))
        viewport = VIEWPORTS["portrait" if portrait else "landscape"]
        if portrait:  # Wikipedia's mobile layout fills a phone-shaped frame
            url = url.replace(".wikipedia.org/", ".m.wikipedia.org/").replace(".m.m.", ".m.")
        try:
            png = asyncio.run(asyncio.wait_for(_cdp(ws_url, url, viewport, js, timeout), timeout + 20))
        except TimeoutError as e:
            raise WebshotError("the page took too long") from e
        except OSError as e:
            raise WebshotError(f"Chrome connection failed: {e}") from e
        if len(png) < 5000:
            raise WebshotError("blank screenshot")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(png)
        return out
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
