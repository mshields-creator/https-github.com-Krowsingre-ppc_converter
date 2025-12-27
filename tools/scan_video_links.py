from __future__ import annotations

from pathlib import Path
import re
import zipfile
import tempfile
import html
from urllib.parse import unquote, urlparse, parse_qs


# -----------------------------
# URL extraction
# -----------------------------

# Normal URLs
URL_RE = re.compile(r"https?://[^\s\"'<>()]+", re.IGNORECASE)

# Encoded URLs often found inside XML/HTML/JSON
ENC_URL_RE = re.compile(r"https%3a%2f%2f[0-9a-zA-Z%._\-]+", re.IGNORECASE)

TEXT_EXTS = {".html", ".htm", ".xhtml", ".xml", ".txt", ".css", ".js", ".json"}


# -----------------------------
# Redirect wrappers
# -----------------------------

REDIRECT_HOSTS = (
    "safelinks.protection.outlook.com",
    "nam01.safelinks.protection.outlook.com",
    "nam02.safelinks.protection.outlook.com",
    "eur01.safelinks.protection.outlook.com",
    "eur02.safelinks.protection.outlook.com",
    "apc01.safelinks.protection.outlook.com",
    "apc02.safelinks.protection.outlook.com",
)


def _normalize_candidate(s: str) -> str:
    s = html.unescape(s).strip()
    s = s.rstrip(").,;]}>\"'")
    return s


def _multi_unquote(s: str, rounds: int = 3) -> str:
    out = s
    for _ in range(rounds):
        dec = unquote(out)
        if dec == out:
            break
        out = dec
    return out


def _unwrap_redirect(url: str) -> str:
    """
    If url looks like a known redirector (Safe Links etc), attempt to extract the true target.
    Returns the best guess "real" URL. If no unwrap applies, returns original.
    """
    try:
        pu = urlparse(url)
    except Exception:
        return url

    host = (pu.netloc or "").lower()

    # Outlook Safe Links: ?url=<encoded_target>
    if host in REDIRECT_HOSTS:
        qs = parse_qs(pu.query)
        if "url" in qs and qs["url"]:
            target = qs["url"][0]
            target = _multi_unquote(target, rounds=6)
            target = _normalize_candidate(target)
            if target.lower().startswith(("http://", "https://")):
                return target

    # Generic wrappers often used by LMS / web apps:
    qs = parse_qs(pu.query)
    for key in ("redirect", "redirectUrl", "redirect_uri", "target", "targetUrl", "url", "u", "dest", "destination"):
        if key in qs and qs[key]:
            cand = _multi_unquote(qs[key][0], rounds=6)
            cand = _normalize_candidate(cand)
            if cand.lower().startswith(("http://", "https://")):
                return cand

    return url


# -----------------------------
# Video platform classification
# -----------------------------

# Patterns are evaluated against: (host + path) lowercased.
VIDEO_PLATFORMS: dict[str, tuple[str, ...]] = {
    # Mainstream
    "YouTube": (
        "youtube.com/watch",
        "youtube.com/shorts/",
        "youtube.com/live/",
        "youtube.com/embed/",
        "youtube.com/playlist",
        "youtu.be/",
        "youtube-nocookie.com/",
    ),
    "Vimeo": (
        "vimeo.com/",
        "player.vimeo.com/",
    ),
    "Dailymotion": (
        "dailymotion.com/video",
        "dai.ly/",
    ),
    "Twitch": (
        "twitch.tv/videos/",
        "twitch.tv/",
        "player.twitch.tv/",
        "clips.twitch.tv/",
    ),
    "TikTok": (
        "tiktok.com/@",
        "tiktok.com/t/",
        "vm.tiktok.com/",
        "vt.tiktok.com/",
    ),
    "Instagram": (
        "instagram.com/reel/",
        "instagram.com/p/",
        "instagram.com/tv/",
        "instagr.am/",
    ),
    "Facebook": (
        "facebook.com/watch",
        "facebook.com/video",
        "fb.watch/",
    ),
    "X (Twitter)": (
        "twitter.com/i/status/",
        "twitter.com/",
        "x.com/i/status/",
        "x.com/",
        "t.co/",  # can be video, keep as "maybe" redirect target too
    ),
    "Rumble": (
        "rumble.com/",
    ),

    # Education / enterprise video hosts
    "Panopto": (
        "panopto.com/",
        "/panopto/",
        "panoptopublish.com/",
    ),
    "Kaltura": (
        "kaltura.com/",
        "cdnapisec.kaltura.com/",
        "kaltura-player/",
        "/kaltura/",
    ),
    "Brightcove": (
        "brightcove.com/",
        "players.brightcove.net/",
        "bcove.video/",
    ),
    "Wistia": (
        "wistia.com/medias/",
        "wistia.net/",
        "fast.wistia.net/",
    ),
    "Vidyard": (
        "vidyard.com/",
        "share.vidyard.com/",
        "play.vidyard.com/",
    ),
    "Loom": (
        "loom.com/share/",
        "loom.com/embed/",
    ),
    "JW Player": (
        "jwplayer.com/",
        "content.jwplatform.com/",
    ),
    "SproutVideo": (
        "sproutvideo.com/",
        "videos.sproutvideo.com/",
    ),

    # Video meeting recordings that often show up in courses
    "Zoom": (
        "zoom.us/rec/",
        "zoom.us/recording/",
        "zoom.us/j/",
        "zoom.us/",
    ),
    "Microsoft Stream / OneDrive / SharePoint": (
        "microsoftstream.com",
        "stream.aspx",
        "/stream.aspx",
        "sharepoint.com",
        "my.sharepoint.com",
        "-my.sharepoint.com",
        "1drv.ms",
        "onedrive.live.com",
        "storage.live.com",
    ),
    "Google Drive / Google Video": (
        "drive.google.com/file/d/",
        "drive.google.com/open",
        "drive.google.com/uc",
        "docs.google.com/file/d/",
        "googleusercontent.com/videoplayback",
    ),
}

# Some hosts are generic CDNs, but strongly indicate embedded video
VIDEO_HINT_PATH_RE = re.compile(
    r"(\.mp4(\?|$)|\.m4v(\?|$)|\.mov(\?|$)|\.webm(\?|$)|\.m3u8(\?|$)|/embed/|/player/)",
    re.IGNORECASE,
)


def classify_video_platform(url: str) -> str | None:
    """
    Returns platform name if it matches a known platform or looks like direct video content.
    """
    try:
        pu = urlparse(url)
    except Exception:
        return None

    host = (pu.netloc or "").lower()
    path = (pu.path or "").lower()
    combo = host + path

    for name, patterns in VIDEO_PLATFORMS.items():
        for pat in patterns:
            if pat.lower() in combo:
                return name

    # direct video-ish URLs (mp4, m3u8, embeds) even if unknown host
    if VIDEO_HINT_PATH_RE.search(url):
        return "Direct/Embedded Video"

    return None


# -----------------------------
# Main scan
# -----------------------------

def scan_imscc_for_video_links(imscc_path: Path) -> list[tuple[str, str, str, str]]:
    """
    Returns list of (relative_file_path, platform, found_url, resolved_url)
    - found_url: raw as found (normalized)
    - resolved_url: unwrapped/decoded URL (may equal found_url)
    """
    hits: list[tuple[str, str, str, str]] = []

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        with zipfile.ZipFile(imscc_path, "r") as z:
            z.extractall(td)

        for p in td.rglob("*"):
            if not p.is_file():
                continue
            if p.suffix.lower() not in TEXT_EXTS:
                continue

            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue

            rel = p.relative_to(td).as_posix()

            # Pass A: normal URLs
            for m in URL_RE.finditer(text):
                raw = _normalize_candidate(m.group(0))
                resolved = _unwrap_redirect(raw)
                resolved = _normalize_candidate(_multi_unquote(resolved, rounds=4))

                platform = classify_video_platform(resolved) or classify_video_platform(raw)
                if platform:
                    hits.append((rel, platform, raw, resolved))

            # Pass B: encoded URLs like https%3A%2F%2F...
            for m in ENC_URL_RE.finditer(text):
                raw_enc = _normalize_candidate(m.group(0))
                dec = _normalize_candidate(_multi_unquote(raw_enc, rounds=6))
                resolved = _unwrap_redirect(dec)
                resolved = _normalize_candidate(_multi_unquote(resolved, rounds=4))

                platform = classify_video_platform(resolved) or classify_video_platform(dec)
                if platform:
                    # found_url is the decoded version so it is readable
                    hits.append((rel, platform, dec, resolved))

    # Deduplicate while preserving order
    seen: set[tuple[str, str, str, str]] = set()
    uniq: list[tuple[str, str, str, str]] = []
    for item in hits:
        if item in seen:
            continue
        seen.add(item)
        uniq.append(item)
    return uniq


def _print_results(results: list[tuple[str, str, str, str]], limit: int = 400) -> None:
    print(f"Found {len(results)} video-related link(s)\n")
    for rel, platform, found, resolved in results[:limit]:
        print(f"{rel}\n  platform: {platform}\n  found:    {found}\n  resolved: {resolved}\n")
    if len(results) > limit:
        print(f"...and {len(results) - limit} more")


if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 2:
        imscc = Path(sys.argv[1]).expanduser().resolve()
    else:
        # fallback if you run without args
        imscc = Path(r"/mnt/data/BIBLW101.imscc")

    results = scan_imscc_for_video_links(imscc)
    _print_results(results)
