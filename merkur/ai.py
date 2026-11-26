"""Talks to LM Studio's local server on this Mac (http://127.0.0.1:1234), so nothing leaves the computer.

Start it in LM Studio: Developer tab, load a model, Start Server. A vision model (for example Qwen2.5-VL)
can also read receipt photos; a text-only model sorts text and links.
"""
import base64
import html
import json
import os
import re
import urllib.request

LMSTUDIO = os.environ.get("MERKUR_LMSTUDIO_URL", "http://127.0.0.1:1234/v1")
MODEL = os.environ.get("MERKUR_AI_MODEL", "")


OFF_MESSAGE = "LM Studio is not running on this Mac. In LM Studio: Developer tab, load a model, Start Server."


class AIUnavailable(Exception):
    pass


def available(timeout=1):
    """True when LM Studio's server answers. Quick, so pages can hide AI buttons that would only fail."""
    try:
        with urllib.request.urlopen(LMSTUDIO + "/models", timeout=timeout):
            return True
    except OSError:
        return False


def _post(path, payload, timeout):
    req = urllib.request.Request(LMSTUDIO + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except OSError as err:
        raise AIUnavailable(OFF_MESSAGE) from err


def model_name():
    if MODEL:
        return MODEL
    try:
        with urllib.request.urlopen(LMSTUDIO + "/models", timeout=5) as r:
            models = [m["id"] for m in json.loads(r.read()).get("data", []) if "embed" not in m["id"]]
    except OSError as err:
        raise AIUnavailable(OFF_MESSAGE) from err
    if not models:
        raise AIUnavailable("LM Studio is running but no model is loaded.")
    return models[0]


def ask_json(system, user_text, image=None, timeout=180):
    """One chat call that must answer with a JSON object. `image` = (bytes, mime) for vision models."""
    content = user_text
    if image:
        b64 = base64.b64encode(image[0]).decode()
        content = [{"type": "text", "text": user_text},
                   {"type": "image_url", "image_url": {"url": f"data:{image[1]};base64,{b64}"}}]
    payload = {"model": model_name(), "temperature": 0, "max_tokens": 1500,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    out = _post("/chat/completions", payload, timeout)
    text = out["choices"][0]["message"]["content"] or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # reasoning models think out loud first
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("The model did not answer with JSON: " + text[:200])
    return json.loads(m.group(0))


# ---------- product pages ----------

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"


def fetch_page(url, timeout=10):
    """Title, description, price, image link and some text from a web page (only the page you added)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-PT,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(2_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")

    def meta(*names):
        for n in names:
            m = re.search(r'<meta[^>]+(?:property|name|itemprop)=["\']' + re.escape(n) + r'["\'][^>]*content=["\']([^"\']+)', raw, re.I) \
                or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name|itemprop)=["\']' + re.escape(n) + '["\']', raw, re.I)
            if m:
                return html.unescape(m.group(1)).strip()
        return ""

    title = meta("og:title", "twitter:title") or html.unescape(
        (re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S) or [None, ""])[1]).strip()
    price = meta("product:price:amount", "og:price:amount", "price")
    if not price:
        m = re.search(r'"price"\s*:\s*"?([0-9]+(?:[.,][0-9]{1,2})?)', raw)
        price = m.group(1) if m else ""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
    return {"title": title[:200], "description": meta("og:description", "description")[:500], "price": price,
            "image": meta("og:image", "twitter:image"), "site": meta("og:site_name"), "text": text[:3000]}


def fetch_bytes(url, timeout=10, limit=8_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit), r.headers.get_content_type()
