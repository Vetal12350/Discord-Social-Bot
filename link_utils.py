"""Parse only supported social-media links and make Discord-friendly links."""
from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

URL_RE = re.compile(r"https?://[^\s<>\[\]{}]+", re.IGNORECASE)
TRAILING_PUNCTUATION = ".,!?;:'\"»”)]}"
# Accept only known X/Twitter embed frontends. Every accepted alias is normalized
# to x.com before metadata lookup or yt-dlp, so no requests go to user-supplied hosts.
X_HOSTS = {
    "x.com", "www.x.com", "mobile.x.com",
    "twitter.com", "www.twitter.com", "mobile.twitter.com",
    "fixupx.com", "www.fixupx.com",
    "fxtwitter.com", "www.fxtwitter.com",
    "fixvx.com", "www.fixvx.com", "vxtwitter.com", "www.vxtwitter.com",
    "twittpr.com", "www.twittpr.com",
    "pxtwitter.com", "www.pxtwitter.com",  # Legacy FixTweet domain.
}
# FxEmbed also provides text/gallery/direct-media/instant-view subdomains.
# Their post URLs have the same ID layout; normalize them to the same post.
X_HOSTS.update(
    f"{prefix}.{domain}"
    for domain in ("fxtwitter.com", "fixupx.com")
    for prefix in ("g", "t", "i", "d", "dl", "m", "o")
)
TIKTOK_HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}
TELEGRAM_HOSTS = {"t.me", "telegram.me", "www.telegram.me"}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
REDDIT_HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com", "m.reddit.com",
                "np.reddit.com", "redd.it"}
# A post: /r/<sub>/comments/<id>[/<slug>[/<comment>]] or /comments/<id>; redd.it/<id>.
# Share links (/r/<sub>/s/<code>) need www.reddit.com, which blocks the VPS, so they are not matched.
REDDIT_PATH = re.compile(r"(?:/r/[A-Za-z0-9_]{2,21})?/comments/([a-z0-9]{5,10})(?:/[^/]{1,300}(?:/[a-z0-9]{5,10})?)?/?")
# Public channel posts only: /c/ (private), joinchat and +invite never match.
TELEGRAM_PATH = re.compile(r"/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})/([0-9]{1,12})/?")
SHORTS_PATH = re.compile(r"/shorts/([A-Za-z0-9_-]{11})/?")


def extract_urls(message: str, limit: int = 3) -> list[str]:
    """Find up to limit validated source URLs, without repeats."""
    results: list[str] = []
    if limit <= 0:
        return results
    for match in URL_RE.finditer(message):
        url = match.group(0).rstrip(TRAILING_PUNCTUATION)
        if is_supported_url(url):
            url = canonical_url(url)
        if is_supported_url(url) and url not in results:
            results.append(url)
            if len(results) >= limit:
                break
    return results


def is_supported_url(url: str) -> bool:
    if len(url) > 2048 or re.search(r'[\s\\\x00-\x1f\x7f]', url):
        return False
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        if p.scheme != "https" or p.username or p.password or p.port:
            return False
        if host in X_HOSTS:
            return bool(re.fullmatch(r"/(?:[A-Za-z0-9_]{1,50}|i/web)/status/[0-9]{1,20}(?:/(?:video|photo)/[1-9])?/?", p.path, re.IGNORECASE))
        if host in TIKTOK_HOSTS:
            if host in {"vm.tiktok.com", "vt.tiktok.com"}:
                return bool(re.fullmatch(r"/[A-Za-z0-9_-]+/?", p.path))
            return bool(re.fullmatch(r"/@[A-Za-z0-9_.-]{1,100}/(?:video|photo)/[0-9]{1,20}/?", p.path, re.IGNORECASE)
                        or re.fullmatch(r"/t/[A-Za-z0-9_-]+/?", p.path))
        if host in TELEGRAM_HOSTS:
            match = TELEGRAM_PATH.fullmatch(p.path)
            return bool(match) and match.group(1).lower() not in {"joinchat", "addstickers", "share", "proxy"}
        if host in YOUTUBE_HOSTS:
            return bool(SHORTS_PATH.fullmatch(p.path))
        if host == "redd.it":
            return bool(re.fullmatch(r"/[a-z0-9]{5,10}/?", p.path))
        if host in REDDIT_HOSTS:
            return bool(REDDIT_PATH.fullmatch(p.path))
        return False
    except ValueError:
        return False


def reddit_id(parsed) -> str:
    if parsed.hostname.lower() == "redd.it":
        return parsed.path.strip("/")
    return REDDIT_PATH.fullmatch(parsed.path).group(1)


def canonical_url(url: str) -> str:
    """Drop tracking and collapse X aliases/media suffixes for deduplication."""
    if not is_supported_url(url):
        raise ValueError('Unsupported social link')
    p = urlsplit(url)
    if p.hostname.lower() in X_HOSTS:
        post_id = re.search(r'/status/([0-9]+)', p.path, re.I).group(1)
        return f'https://x.com/i/status/{post_id}'
    if p.hostname.lower() in TELEGRAM_HOSTS:
        return 'https://t.me/%s/%s' % TELEGRAM_PATH.fullmatch(p.path).groups()
    if p.hostname.lower() in YOUTUBE_HOSTS:
        return 'https://www.youtube.com/shorts/' + SHORTS_PATH.fullmatch(p.path).group(1)
    if p.hostname.lower() in REDDIT_HOSTS:
        return 'https://www.reddit.com/comments/' + reddit_id(p)
    return urlunsplit(('https', p.hostname.lower(), p.path.rstrip('/'), '', ''))


def source_log_key(url: str) -> str:
    """Public post identity only; never echo a host, handle, query or CDN URL."""
    if not is_supported_url(url):
        return 'unsupported'
    parsed = urlsplit(url)
    if parsed.hostname.lower() in X_HOSTS:
        return 'x:' + re.search(r'/status/([0-9]+)', parsed.path, re.I).group(1)
    if parsed.hostname.lower() in TELEGRAM_HOSTS:
        return 'telegram:' + TELEGRAM_PATH.fullmatch(parsed.path).group(2)
    if parsed.hostname.lower() in YOUTUBE_HOSTS:
        return 'youtube:' + SHORTS_PATH.fullmatch(parsed.path).group(1)
    if parsed.hostname.lower() in REDDIT_HOSTS:
        return 'reddit:' + reddit_id(parsed)
    match = re.search(r'/(?:video|photo)/([0-9]+)', parsed.path, re.I)
    if match:
        return 'tiktok:' + match.group(1)
    return 'tiktok-short:' + parsed.path.rstrip('/').rsplit('/', 1)[-1]


def to_embed_url(url: str) -> str:
    """Switch a validated social URL to a public embed proxy; discard tracking params."""
    if not is_supported_url(url):
        raise ValueError("Unsupported or malformed social link")
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if host in TELEGRAM_HOSTS or host in YOUTUBE_HOSTS or host in REDDIT_HOSTS:
        return canonical_url(url)  # Discord shows these natively: post card / YouTube player.
    if host in X_HOSTS:
        proxy = "fixupx.com"
    elif host == "vm.tiktok.com":
        proxy = "vm.tnktok.com"
    elif host == "vt.tiktok.com":
        proxy = "vt.tnktok.com"
    else:
        proxy = "tnktok.com"
    return urlunsplit(("https", proxy, p.path, "", ""))
