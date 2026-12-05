"""Batch download pattern expansion and web page link grabbing."""

from __future__ import annotations

import re
from typing import Dict, List, Set
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .categories import detect_category, infer_filename_from_headers_or_url

URL_REGEX = re.compile(r"https?://[^\s<>'\"\)）]+", re.IGNORECASE)
RANGE_PATTERN = re.compile(r"\[(\d+)-(\d+)(?::(\d+))?\]|\[([a-zA-Z])-([a-zA-Z])\]")


def expand_wildcard_pattern(pattern: str, max_items: int = 500) -> List[str]:
    """Expand IDM-style wildcard URL patterns.

    Examples:
        https://example.com/file_[01-05].zip -> file_01.zip .. file_05.zip
        https://example.com/part_[1-10:2].rar -> part_1, part_3, ...
        https://example.com/vol_[a-c].pdf -> vol_a, vol_b, vol_c
    """
    pattern = pattern.strip()
    if not pattern:
        return []

    matches = list(RANGE_PATTERN.finditer(pattern))
    if not matches:
        return [pattern]

    # Expand recursively across all wildcard brackets
    results = [pattern]
    for match in matches:
        token = match.group(0)
        expanded_values: List[str] = []
        if match.group(1) is not None and match.group(2) is not None:
            start_str, end_str = match.group(1), match.group(2)
            step = int(match.group(3) or 1)
            if step <= 0:
                step = 1
            start_i, end_i = int(start_str), int(end_str)
            width = len(start_str) if start_str.startswith("0") else 0
            rng = range(start_i, end_i + 1, step) if start_i <= end_i else range(start_i, end_i - 1, -step)
            for num in rng:
                expanded_values.append(str(num).zfill(width) if width else str(num))
                if len(expanded_values) >= max_items:
                    break
        elif match.group(4) is not None and match.group(5) is not None:
            c1, c2 = ord(match.group(4)), ord(match.group(5))
            step = 1 if c1 <= c2 else -1
            for code in range(c1, c2 + step, step):
                expanded_values.append(chr(code))
                if len(expanded_values) >= max_items:
                    break

        next_results: List[str] = []
        for item in results:
            for val in expanded_values:
                next_results.append(item.replace(token, val, 1))
                if len(next_results) >= max_items:
                    break
            if len(next_results) >= max_items:
                break
        results = next_results

    return results


def extract_urls_from_text(text: str) -> List[str]:
    """Extract unique HTTP(S) URLs from raw text or newline-separated patterns."""
    seen: Set[str] = set()
    urls: List[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        for m in URL_REGEX.findall(line):
            cleaned = m.rstrip(".,;!?")
            candidates = expand_wildcard_pattern(cleaned) if RANGE_PATTERN.search(cleaned) else [cleaned]
            for item in candidates:
                if item not in seen:
                    seen.add(item)
                    urls.append(item)
    return urls


async def grab_links_from_webpage(
    page_url: str,
    user_agent: str = "",
    proxy: str = "",
    extensions_filter: List[str] | None = None,
) -> List[Dict[str, str]]:
    """Fetch a webpage and extract downloadable links, media, and images (IDM Site Grabber)."""
    headers = {"User-Agent": user_agent or "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    client_kwargs = {
        "follow_redirects": True,
        "timeout": 20.0,
        "verify": False,
    }
    if proxy:
        client_kwargs["proxy"] = proxy
        client_kwargs["trust_env"] = False
    try:
        client = httpx.AsyncClient(**client_kwargs)
    except ImportError:
        client_kwargs.pop("proxy", None)
        client_kwargs["trust_env"] = False
        client = httpx.AsyncClient(**client_kwargs)

    async with client:
        resp = await client.get(page_url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    soup = BeautifulSoup(html, "html.parser")
    seen: Set[str] = set()
    items: List[Dict[str, str]] = []
    ext_set = {e.lower().lstrip(".") for e in (extensions_filter or []) if e.strip()}

    def _add(raw_url: str, label: str, tag_type: str) -> None:
        if not raw_url or raw_url.startswith(("javascript:", "mailto:", "data:", "#")):
            return
        full_url = urljoin(page_url, raw_url.strip())
        parsed = urlparse(full_url)
        if parsed.scheme not in ("http", "https"):
            return
        if full_url in seen:
            return
        filename = infer_filename_from_headers_or_url(full_url)
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext_set and ext not in ext_set:
            return
        seen.add(full_url)
        items.append(
            {
                "url": full_url,
                "filename": filename,
                "label": (label or "").strip()[:120] or filename,
                "category": detect_category(filename=filename, url=full_url),
                "source_tag": tag_type,
            }
        )

    for a in soup.find_all("a", href=True):
        _add(a["href"], a.get_text(" ", strip=True), "link")
    for tag_name in ("video", "audio", "source"):
        for t in soup.find_all(tag_name):
            if t.get("src"):
                _add(t["src"], t.get("title") or tag_name, tag_name)
    for img in soup.find_all("img", src=True):
        _add(img["src"], img.get("alt") or "image", "image")

    return items
