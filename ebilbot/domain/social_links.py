"""Recognise public short-video URLs and rebuild them without tracking data."""

from __future__ import annotations

import re
from dataclasses import dataclass

SOCIAL_REPLY_PREFIX = "🎬 Видео: "


@dataclass(frozen=True)
class SocialLink:
    source: str
    embed: str
    short_tiktok: bool = False


def parse_link(url: str) -> SocialLink | None:
    # Match the entire authority, not just a hostname suffix. No ports or userinfo.
    parts = re.fullmatch(r"(?i:https?)://([A-Za-z0-9.]+)(/[^?#\s]+?)/?(?:[?#]\S*)?", url)
    if not parts:
        return None
    host, path = parts[1].lower(), parts[2]
    if host in {"www.tiktok.com", "tiktok.com", "m.tiktok.com"}:
        if re.fullmatch(r"/(?:@[A-Za-z0-9_.-]{1,24}|share)/video/[0-9]{1,20}", path):
            return SocialLink(f"https://www.tiktok.com{path}", f"https://vxtiktok.com{path}")
        if re.fullmatch(r"/t/[A-Za-z0-9]{5,20}", path):
            return SocialLink(f"https://www.tiktok.com{path}/", f"https://vxtiktok.com{path}/", True)
    if host in {"vm.tiktok.com", "vt.tiktok.com"} and re.fullmatch(r"/[A-Za-z0-9]{5,20}", path):
        return SocialLink(f"https://{host}{path}/", f"https://{host[:2]}.vxtiktok.com{path}/", True)
    if host in {"instagram.com", "www.instagram.com", "m.instagram.com"}:
        reel = re.fullmatch(r"/reels?/([A-Za-z0-9_-]{5,20})", path)
        if reel:
            return SocialLink(f"https://www.instagram.com/reel/{reel[1]}/", f"https://ddinstagram.com/reel/{reel[1]}/")
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        short = re.fullmatch(r"/shorts/([A-Za-z0-9_-]{11})", path)
        if short:
            return SocialLink(f"https://www.youtube.com{path}", f"https://www.youtube.com/watch?v={short[1]}")
    return None


def first_social_link(content: str) -> SocialLink | None:
    """One reply per message. Respect code, spoilers and Discord's <no embed> syntax."""
    visible = re.sub(r"```.*?```|`[^`]*`|\|\|.*?\|\|", " ", content, flags=re.DOTALL)
    for match in re.finditer(r'(?:^|[\s(«“"])(https?://[^\s<>]+)', visible, re.IGNORECASE):
        link = parse_link(match[1].rstrip('.,!?;:)]}»”"…'))
        if link:
            return link
    return None
