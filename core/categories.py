"""IDM-style file categorization and helper utilities."""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import Dict, List, Tuple
from urllib.parse import parse_qsl, unquote, urlparse

CATEGORY_META: List[Tuple[str, str, str]] = [
    ("Compressed", "压缩文件", "zip rar 7z tar gz bz2 xz zst iso dmg cab"),
    ("Documents", "文档资料", "pdf doc docx xls xlsx ppt pptx txt md csv epub mobi rtf odt ods odp json xml html"),
    ("Music", "音乐音频", "mp3 wav flac aac ogg m4a wma opus ape mid oga aiff"),
    ("Video", "视频流媒体", "mp4 mkv avi mov wmv flv webm m4v ts m3u8 mpd mpg mpeg 3gp 3g2"),
    ("Programs", "程序安装包", "exe msi apk ipa deb rpm appimage bat cmd sh ps1 py js dll jar crx xpi"),
    ("Images", "图片素材", "png jpg jpeg gif webp bmp svg ico tif tiff psd ai heic heif avif"),
    ("General", "常规", ""),
]

CATEGORY_LABELS: Dict[str, str] = {key: label for key, label, _ in CATEGORY_META}

EXT_TO_CATEGORY: Dict[str, str] = {}
for _cat, _label, _exts in CATEGORY_META:
    for _ext in _exts.split():
        EXT_TO_CATEGORY[_ext.lower()] = _cat


MIME_TO_EXT: Dict[str, str] = {
    "video/mp4": ".mp4",
    "application/mp4": ".mp4",
    "video/x-m4v": ".m4v",
    "video/x-flv": ".flv",
    "video/flv": ".flv",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
    "video/quicktime": ".mov",
    "video/x-msvideo": ".avi",
    "video/x-ms-wmv": ".wmv",
    "video/mp2t": ".ts",
    "video/mpeg": ".mpg",
    "video/3gpp": ".3gp",
    "video/3gpp2": ".3g2",
    "application/vnd.apple.mpegurl": ".m3u8",
    "application/x-mpegurl": ".m3u8",
    "application/mpegurl": ".m3u8",
    "audio/mpegurl": ".m3u8",
    "audio/x-mpegurl": ".m3u8",
    "application/dash+xml": ".mpd",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "application/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "audio/wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-wav": ".wav",
    "audio/vnd.wave": ".wav",
    "audio/opus": ".opus",
    "audio/midi": ".mid",
    "audio/aiff": ".aiff",
    "audio/x-aiff": ".aiff",
    "audio/x-ms-wma": ".wma",
    "audio/webm": ".webm",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
    "image/x-icon": ".ico",
    "image/vnd.microsoft.icon": ".ico",
    "image/svg+xml": ".svg",
    "image/vnd.adobe.photoshop": ".psd",
    "application/pdf": ".pdf",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.oasis.opendocument.text": ".odt",
    "application/vnd.oasis.opendocument.spreadsheet": ".ods",
    "application/vnd.oasis.opendocument.presentation": ".odp",
    "application/epub+zip": ".epub",
    "application/x-mobipocket-ebook": ".mobi",
    "application/rtf": ".rtf",
    "text/rtf": ".rtf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "text/html": ".html",
    "application/json": ".json",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/vnd.rar": ".rar",
    "application/x-rar-compressed": ".rar",
    "application/x-7z-compressed": ".7z",
    "application/gzip": ".gz",
    "application/x-gzip": ".gz",
    "application/x-tar": ".tar",
    "application/x-bzip2": ".bz2",
    "application/x-xz": ".xz",
    "application/zstd": ".zst",
    "application/x-iso9660-image": ".iso",
    "application/x-apple-diskimage": ".dmg",
    "application/vnd.ms-cab-compressed": ".cab",
    "application/x-msdownload": ".exe",
    "application/vnd.microsoft.portable-executable": ".exe",
    "application/x-msi": ".msi",
    "application/vnd.android.package-archive": ".apk",
    "application/vnd.debian.binary-package": ".deb",
    "application/x-deb": ".deb",
    "application/x-rpm": ".rpm",
    "application/java-archive": ".jar",
    "application/x-chrome-extension": ".crx",
    "application/x-xpinstall": ".xpi",
    "application/javascript": ".js",
    "text/javascript": ".js",
}

_KNOWN_EXTENSIONS = {f".{ext}" for ext in EXT_TO_CATEGORY} | set(MIME_TO_EXT.values())
_GENERIC_STEMS = {"", "media", "video", "audio", "stream", "playback", "index", "playlist", "file", "download"}
_QUERY_KEYS = ("mime_type", "mimetype", "mime", "format", "ext", "extension", "file_type", "filetype",
               "type", "vformat", "video_format", "audio_format", "content_type", "response-content-type")


def infer_extension_from_mime(content_type: str) -> str:
    mime = content_type.split(";", 1)[0].strip().lower()
    if not mime or mime == "application/octet-stream":
        return ""
    return MIME_TO_EXT.get(mime) or mimetypes.guess_extension(mime, strict=False) or ""


def _known_extension(extension: str) -> str:
    ext = extension.lower()
    if ext in {"", ".bin"}:
        return ""
    if ext in _KNOWN_EXTENSIONS or mimetypes.guess_type(f"file{ext}", strict=False)[0]:
        return ext
    return ""


def infer_extension_from_url_query(url: str) -> str:
    """Extract an explicit format or MIME hint from a download URL."""
    params = {key.lower(): value for key, value in parse_qsl(urlparse(url).query)}
    for key in _QUERY_KEYS:
        value = params.get(key, "").strip().lower()
        if not value:
            continue
        ext = _known_extension("." + value.lstrip("."))
        if ext:
            return ext
        if "/" in value:
            ext = infer_extension_from_mime(value)
        else:
            mime = value.replace("_", "/", 1)
            ext = MIME_TO_EXT.get(mime, "")
        if ext:
            return ext
    return ""


def detect_extension_from_magic_bytes(data: bytes) -> str:
    """Identify a format from the beginning of a file."""
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return {
            b"M4A ": ".m4a", b"qt  ": ".mov", b"avif": ".avif", b"avis": ".avif",
            b"heic": ".heic", b"heix": ".heic", b"3gp4": ".3gp", b"3gp5": ".3gp",
        }.get(data[8:12], ".mp4")
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm" if b"webm" in data[:64].lower() else ".mkv"
    if data.lstrip().startswith(b"#EXTM3U"):
        return ".m3u8"
    if len(data) >= 376 and data[0] == data[188] == 0x47:
        return ".ts"
    if data.startswith(b"RIFF") and len(data) >= 12:
        return {b"WAVE": ".wav", b"AVI ": ".avi", b"WEBP": ".webp"}.get(data[8:12], "")
    for prefix, ext in (
        (b"FLV", ".flv"), (b"ID3", ".mp3"), (b"OggS", ".ogg"), (b"fLaC", ".flac"),
        (b"PK\x03\x04", ".zip"), (b"PK\x05\x06", ".zip"), (b"%PDF-", ".pdf"),
        (b"Rar!", ".rar"), (b"7z\xbc\xaf\x27\x1c", ".7z"), (b"\x1f\x8b", ".gz"),
        (b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"),
        (b"GIF87a", ".gif"), (b"GIF89a", ".gif"), (b"MZ", ".exe"),
    ):
        if data.startswith(prefix):
            return ext
    if len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0:
        return ".mp3"
    return ""


def is_generic_filename(name: str) -> bool:
    """Identify placeholder names, numeric CDN IDs, and opaque hash identifiers."""
    raw = name.strip().lower()
    stem = Path(raw).stem if "." in raw else raw
    return (
        raw in _GENERIC_STEMS
        or stem in _GENERIC_STEMS
        or raw == "download.bin"
        or stem.endswith("_download")
        or bool(re.fullmatch(r"\d[\d_-]{5,}", stem))
        or bool(re.fullmatch(r"[a-f0-9]{16,}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", stem))
        or bool(re.fullmatch(r"v\d{4}[a-z0-9]{12,}", stem))
    )


def detect_category(filename: str = "", content_type: str = "", url: str = "") -> str:
    """Detect IDM category from filename extension, URL, or MIME type."""
    candidates = [filename]
    if url:
        parsed = urlparse(url)
        candidates.append(Path(unquote(parsed.path)).name)

    for name in candidates:
        if not name:
            continue
        ext = Path(name).suffix.lower().lstrip(".")
        if ext in EXT_TO_CATEGORY:
            return EXT_TO_CATEGORY[ext]

    ct = (content_type or "").split(";")[0].strip().lower()
    for ext in (infer_extension_from_url_query(url), infer_extension_from_mime(ct)):
        if ext.lstrip(".") in EXT_TO_CATEGORY:
            return EXT_TO_CATEGORY[ext.lstrip(".")]
    if ct:
        if ct.startswith("video/") or "mpegurl" in ct or "dash+xml" in ct:
            return "Video"
        if ct.startswith("audio/"):
            return "Music"
        if ct.startswith("image/"):
            return "Images"
        if ct in {
            "application/zip",
            "application/x-rar-compressed",
            "application/x-7z-compressed",
            "application/gzip",
            "application/x-tar",
        }:
            return "Compressed"
        if ct in {
            "application/x-msdownload",
            "application/x-msi",
            "application/vnd.android.package-archive",
            "application/octet-stream",
        }:
            return "Programs" if ct != "application/octet-stream" else "General"
        if ct.startswith("text/") or "pdf" in ct or "document" in ct or "sheet" in ct or "json" in ct:
            return "Documents"

    return "General"


def sanitize_filename(name: str, fallback: str = "download.bin") -> str:
    """Remove illegal Windows filename characters and normalize length."""
    if not name:
        return fallback
    name = unquote(name).strip().strip('"').strip("'")
    name = name.replace("\\", "_").replace("/", "_")
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        return fallback
    if len(name) > 180:
        stem = Path(name).stem[:150]
        suffix = Path(name).suffix[:20]
        name = f"{stem}{suffix}"
    return name


def _disposition_filename(cd: str) -> str:
    if cd:
        # RFC 5987 filename*=UTF-8''...
        m_ext = re.search(r"filename\*\s*=\s*UTF-8'[^']*'([^;]+)", cd, re.IGNORECASE)
        if m_ext:
            return sanitize_filename(m_ext.group(1), fallback="")
        m_std = re.search(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;]+)', cd, re.IGNORECASE)
        if m_std:
            raw = m_std.group(1) or m_std.group(2)
            # Handle Latin-1 encoded UTF-8 header quirks
            try:
                raw_decoded = raw.encode("latin-1").decode("utf-8")
            except UnicodeError:
                raw_decoded = raw
            return sanitize_filename(raw_decoded, fallback="")
    return ""


def ensure_filename_extension(
    filename: str,
    url: str = "",
    content_type: str = "",
    headers: Dict[str, str] | None = None,
    page_title: str = "",
    magic_bytes: bytes = b"",
) -> str:
    """Use download metadata to supply a missing or generic file extension."""
    name = sanitize_filename(filename)
    suffix = Path(name).suffix
    stem = Path(name).stem
    headers_lower = {key.lower(): value for key, value in (headers or {}).items()}
    ext = (
        _known_extension(suffix)
        or _known_extension(Path(_disposition_filename(headers_lower.get("content-disposition", ""))).suffix)
        or _known_extension(Path(unquote(urlparse(url).path)).suffix)
        or infer_extension_from_url_query(url)
        or infer_extension_from_mime(content_type)
        or infer_extension_from_mime(headers_lower.get("content-type", ""))
        or detect_extension_from_magic_bytes(magic_bytes)
    )
    title = sanitize_filename(page_title, fallback="")
    if title and (is_generic_filename(name) or is_generic_filename(stem)):
        title_ext = Path(title).suffix
        if ext and (ext == title_ext.lower() or _known_extension(title_ext)):
            title = Path(title).stem
        title_suffix = ext or (suffix if suffix.lower() == ".bin" else "")
        if _known_extension(suffix):
            title_suffix = suffix
        return sanitize_filename(f"{title}{title_suffix}")
    if ext and suffix.lower() in {"", ".bin"}:
        return sanitize_filename(f"{stem}{ext}")
    return name


def infer_filename_from_headers_or_url(
    url: str,
    headers: Dict[str, str] | None = None,
    hint: str = "",
) -> str:
    """Infer a filename from an explicit hint, server headers, or URL."""
    headers_lower = {key.lower(): value for key, value in (headers or {}).items()}
    parsed = urlparse(url)
    host = (parsed.hostname or "file").removeprefix("www.")
    name = (
        hint.strip()
        or _disposition_filename(headers_lower.get("content-disposition", ""))
        or Path(parsed.path).name
        or f"{host}_download"
    )
    name = ensure_filename_extension(name, url, headers=headers_lower)
    if not Path(name).suffix and is_generic_filename(name):
        return sanitize_filename(f"{name}.bin")
    return name


def make_unique_path(directory: str, filename: str) -> Path:
    """Avoid clobbering existing completed files by appending (1), (2), etc."""
    dir_path = Path(directory)
    dir_path.mkdir(parents=True, exist_ok=True)
    candidate = dir_path / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    idx = 1
    while True:
        alt = dir_path / f"{stem} ({idx}){suffix}"
        if not alt.exists():
            return alt
        idx += 1


def format_bytes(num: float | int | None) -> str:
    if num is None or num < 0:
        return "未知"
    val = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.2f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.2f} TB"


def format_speed(bps: float) -> str:
    if bps <= 0:
        return "0 B/s"
    return f"{format_bytes(bps)}/s"


def format_eta(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds > 86400 * 30:
        return "--"
    sec = int(seconds)
    if sec < 60:
        return f"{sec}秒"
    mins, sec = divmod(sec, 60)
    if mins < 60:
        return f"{mins}分{sec:02d}秒"
    hours, mins = divmod(mins, 60)
    return f"{hours}时{mins:02d}分"
