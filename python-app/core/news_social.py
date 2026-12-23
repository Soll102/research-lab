"""Local source shortcuts only; never fetch, scrape or authenticate to social sites."""
from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from .config import APP_DISPLAY_NAME

SETTINGS_KEY = "news_social_sources"
MAX_SOURCES = 12
PLATFORMS = ("X", "Reddit")
DEFAULT_SOURCES = {
    "X": ("OpenAI", "AnthropicAI", "GoogleDeepMind", "huggingface"),
    "Reddit": ("MachineLearning", "LocalLLaMA", "learnmachinelearning"),
}
PLATFORM_NOTICES = {
    "X": f"Open selected profiles to read current posts on X. This is a list of links, not a live feed. {APP_DISPLAY_NAME} does not use an X account or API.",
    "Reddit": f"Open a community's latest posts on Reddit. Reddit discontinued RSS. {APP_DISPLAY_NAME} does not import Reddit posts or use a Reddit account.",
}
PLATFORM_DOCS = {
    "X": "https://docs.x.com/x-api/getting-started/pricing",
    "Reddit": "https://www.reddit.com/r/modnews/comments/1xuj8jp/mod_monthly_your_november_2026_newsletter_is_here/",
}
_HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")
_SUBREDDIT = re.compile(r"[A-Za-z0-9_]{2,21}")
_X_RESERVED = {"home", "explore", "notifications", "messages", "settings", "search", "compose",
               "i", "login", "logout", "signup", "intent", "tos", "privacy", "share", "about"}
_REDDIT_RESERVED = {"all", "popular", "random", "randnsfw", "mod", "friends"}


@dataclass(frozen=True)
class SourceLink:
    platform: str
    name: str
    label: str
    url: str


def source_link(platform: str, raw: str) -> SourceLink:
    if platform not in PLATFORMS or not isinstance(raw, str):
        raise ValueError("Choose X or Reddit.")
    value = raw.strip()
    if not value or len(value) > 160 or not value.isascii():
        raise ValueError("Enter a profile or community name.")
    if "://" in value:
        hosts = {"x.com", "www.x.com"} if platform == "X" else {"reddit.com", "www.reddit.com"}
        parts = urlsplit(value)
        if (parts.scheme != "https" or parts.netloc.lower() not in hosts
                or parts.query or parts.fragment):
            raise ValueError("Use an official HTTPS profile or community URL, without extra parameters.")
        path = parts.path.strip("/").split("/")
        if platform == "X" and len(path) == 1:
            value = path[0]
        elif platform == "Reddit" and len(path) in (2, 3) and path[0].lower() == "r" and (
                len(path) == 2 or path[2].lower() == "new"):
            value = path[1]
        else:
            raise ValueError("Enter a profile or community, not an individual post.")
    elif platform == "X":
        value = value.removeprefix("@")
    elif value.lower().startswith("r/"):
        value = value[2:]
    elif value.lower().startswith("/r/"):
        value = value[3:]
    if platform == "X":
        if not _HANDLE.fullmatch(value) or value.lower() in _X_RESERVED:
            raise ValueError("Enter an X handle, for example @OpenAI.")
        return SourceLink(platform, value, "@" + value, "https://x.com/" + value)
    if not _SUBREDDIT.fullmatch(value) or value.lower() in _REDDIT_RESERVED:
        raise ValueError("Enter a subreddit, for example r/MachineLearning.")
    return SourceLink(platform, value, "r/" + value, "https://www.reddit.com/r/" + value + "/new/")


def local_sources(saved) -> dict[str, list[str]]:
    """Load only known platforms, canonical names, bounded rows, no arbitrary URLs."""
    saved = saved if isinstance(saved, dict) else {}
    clean = {}
    for platform in PLATFORMS:
        values = saved.get(platform)
        if not isinstance(values, (list, tuple)):
            values = DEFAULT_SOURCES[platform]
        names, seen = [], set()
        for raw in values[:MAX_SOURCES * 2]:
            try:
                link = source_link(platform, raw)
            except ValueError:
                continue
            key = link.name.casefold()
            if key not in seen:
                names.append(link.name)
                seen.add(key)
                if len(names) == MAX_SOURCES:
                    break
        clean[platform] = names
    return clean
