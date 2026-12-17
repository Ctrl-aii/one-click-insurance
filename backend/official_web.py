import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


SEARCH_URL = "https://searchgo.ru/api/v1/search/"
OFFICIAL_HOSTS = {
    "aeroflot.ru", "pobeda.aero", "s7.ru", "uralairlines.ru", "utair.ru",
    "flysmartavia.com", "nordwindairlines.ru", "azimuth.ru", "rossiya-airlines.com",
    "alfastrah.ru", "euro-ins.ru", "erv.ru", "cbr.ru",
}
MAX_INDEX_AGE_DAYS = 180


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0
        self.title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer", "header"):
            self.hidden += 1
        if tag == "title":
            self.title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer", "header") and self.hidden:
            self.hidden -= 1
        if tag == "title":
            self.title = False

    def handle_data(self, data):
        value = " ".join(data.split())
        if value and not self.hidden:
            self.parts.append(value)


def official_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    return host.endswith(".gov.ru") or host in OFFICIAL_HOSTS or any(host.endswith("." + domain) for domain in OFFICIAL_HOSTS)


def allowed_url(url, search_service=False):
    try:
        p = urlparse(url)
        return bool(p.scheme == "https" and p.hostname and not p.username and not p.password
                    and p.port in (None, 443) and (p.hostname == "searchgo.ru" if search_service else official_host(p.hostname)))
    except (TypeError, ValueError):
        return False


class ApprovedRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl, search_service=urlparse(req.full_url).hostname == "searchgo.ru"):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


open_allowed = build_opener(ApprovedRedirects()).open


def fetch_page(url: str) -> str:
    if not allowed_url(url):
        return ""
    request = Request(url, headers={"User-Agent": "ThanksTravelStudy/1.0", "Accept": "text/html"})
    try:
        with open_allowed(request, timeout=7) as response:
            if not official_host(urlparse(response.geturl()).hostname or ""):
                return ""
            content_type = response.headers.get_content_type()
            if content_type not in ("text/html", "application/xhtml+xml"):
                return ""
            raw = response.read(500_000)
            parser = PageText()
            parser.feed(raw.decode("utf-8", errors="replace"))
            return " ".join(parser.parts)[:5000]
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return ""


def search_official(query: str, limit: int = 3) -> list[dict[str, str]]:
    safe_query = re.sub(r"[\r\n\x00-\x1f]", " ", query).strip()[:180]
    if len(safe_query) < 3:
        return []
    request = Request(SEARCH_URL + "?" + urlencode({"q": safe_query, "page": 1}), headers={"Accept": "application/json", "User-Agent": "ThanksTravelStudy/1.0"})
    try:
        with open_allowed(request, timeout=7) as response:
            payload = json.loads(response.read(512_000))
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return []
    today = datetime.now(timezone.utc)
    accepted = []
    for row in payload.get("data", []):
        url = row.get("url", "")
        if not allowed_url(url):
            continue
        host = urlparse(url).hostname
        indexed = row.get("indexed_at", "")
        try:
            indexed_date = datetime.fromisoformat(indexed.replace("Z", "+00:00"))
            if (today - indexed_date.astimezone(timezone.utc)).days > MAX_INDEX_AGE_DAYS:
                continue
        except (TypeError, ValueError):
            continue
        body = fetch_page(url)
        snippet = " ".join((row.get("description", ""), body)).strip()
        if not snippet:
            continue
        accepted.append({
            "rule_id": "WEB-OFFICIAL",
            "text": f"Официальный источник, страница проверена {today.date().isoformat()}, индекс обновлён {indexed_date.date().isoformat()}: {row.get('title', host)}. {snippet}",
            "source_document": url,
            "source_version": indexed_date.date().isoformat(),
        })
        if len(accepted) >= limit:
            break
    return accepted
