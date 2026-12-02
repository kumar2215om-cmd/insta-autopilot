"""Keyword rank tracking for replyinbox.in, from Google Search Console (the owner's /owner/seo page).

Setup (once, by the owner): a Google Cloud service account with the Search Console API enabled, added as a user
(Restricted is enough) on the replyinbox.in property in Search Console; its JSON key goes in the env var
GSC_SERVICE_ACCOUNT (the JSON itself, or base64 of it). GSC_SITE picks the property ("https://replyinbox.in/" or
"sc-domain:replyinbox.in"); left empty, the first property the service account can see that mentions replyinbox is used.

The daily cron saves a snapshot (last 7 days of Search Console data, which lags ~2 days): every query with its clicks,
impressions and average position, and the same per page. The page compares the latest snapshot with the one a week
earlier and shows the target keywords each SEO page was written for.
"""
import base64
import datetime as dt
import json
import os
import time
import urllib.parse

import requests

import store

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
API = "https://www.googleapis.com/webmasters/v3"
KEEP = 90  # snapshots kept (one a day)
# Search terms the site is written to rank for (besides each new page's own targets in seo_compete.TARGETS)
CORE = {
    "/": ["replyinbox", "instagram auto dm", "instagram dm automation", "instagram comment to dm"],
    "/pricing": ["instagram dm automation pricing", "instagram auto dm price"],
    "/vs/manychat": ["manychat alternative", "manychat alternative india"],
    "/guides/manychat-alternatives": ["manychat alternatives", "cheaper alternative to manychat"],
    "/guides/free-instagram-auto-dm": ["free instagram auto dm", "instagram auto dm free"],
    "/guides/manychat-pricing-india": ["manychat pricing india", "manychat price in rupees"],
    "/guides/how-to-auto-dm-instagram-comments": ["auto dm instagram comments", "how to auto dm on instagram"],
    "/features/follow-to-unlock": ["instagram follow to unlock", "follow to get link instagram"],
    "/features/ai-dm-agent": ["instagram ai dm", "instagram ai chatbot"],
    "/guides/instagram-story-auto-reply": ["instagram story auto reply"],
    "/guides/instagram-auto-dm-kaise-lagaye": ["instagram auto dm kaise lagaye", "instagram par auto dm kaise kare"],
    "/vs/linkdm": ["linkdm vs", "linkdm"],
    "/vs/superprofile": ["superprofile autodm alternative", "superprofile auto dm"],
    "/vs/replykaro": ["replykaro alternative", "replykaro"],
}


def targets():
    import seo_compete
    return {**CORE, **seo_compete.TARGETS}


def _creds():
    raw = (os.environ.get("GSC_SERVICE_ACCOUNT") or "").strip()
    if not raw:
        return None
    if not raw.startswith("{"):
        try:
            raw = base64.b64decode(raw).decode()
        except Exception:
            return None
    try:
        info = json.loads(raw)
    except ValueError:
        return None
    return info if info.get("client_email") and info.get("private_key") else None


def configured():
    return _creds() is not None


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


_token = {"value": "", "until": 0}


def _access_token():
    """A Google OAuth token for the service account (signed JWT, RS256), cached until it's about to expire."""
    if _token["value"] and _token["until"] > time.time() + 60:
        return _token["value"]
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    info = _creds()
    now = int(time.time())
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": info["client_email"], "scope": SCOPE, "aud": info.get("token_uri") or "https://oauth2.googleapis.com/token",
                              "iat": now, "exp": now + 3600}).encode())
    key = serialization.load_pem_private_key(info["private_key"].encode(), password=None)
    sig = _b64(key.sign(f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256()))
    r = requests.post(info.get("token_uri") or "https://oauth2.googleapis.com/token", timeout=15,
                      data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": f"{head}.{claims}.{sig}"})
    r.raise_for_status()
    body = r.json()
    _token.update(value=body["access_token"], until=now + int(body.get("expires_in", 3600)))
    return _token["value"]


def _get(path):
    r = requests.get(API + path, headers={"Authorization": f"Bearer {_access_token()}"}, timeout=20)
    r.raise_for_status()
    return r.json()


def site():
    """The Search Console property to read."""
    if os.environ.get("GSC_SITE"):
        return os.environ["GSC_SITE"].strip()
    entries = _get("/sites").get("siteEntry", [])
    mine = [e["siteUrl"] for e in entries if "replyinbox" in e.get("siteUrl", "")] or [e["siteUrl"] for e in entries]
    if not mine:
        raise RuntimeError("The service account can't see any Search Console property yet: add its email as a user in Search Console.")
    return sorted(mine, key=lambda s: not s.startswith("sc-domain:"))[0]  # a domain property covers www and http too


def _query(prop, start, end, dimension, limit):
    url = f"{API}/sites/{urllib.parse.quote(prop, safe='')}/searchAnalytics/query"
    r = requests.post(url, headers={"Authorization": f"Bearer {_access_token()}"}, timeout=30,
                      json={"startDate": start, "endDate": end, "dimensions": [dimension], "rowLimit": limit, "dataState": "final"})
    r.raise_for_status()
    return [[row["keys"][0], int(row.get("clicks", 0)), int(row.get("impressions", 0)), round(row.get("position", 0), 1)]
            for row in r.json().get("rows", [])]


def snapshot(today=None):
    """Saves the last 7 days of Search Console data (ending 2 days ago) as today's snapshot."""
    if not configured():
        return None
    today = today or dt.date.today()
    end = today - dt.timedelta(days=2)
    start = end - dt.timedelta(days=6)
    prop = site()
    snap = {"at": int(time.time()), "site": prop, "start": start.isoformat(), "end": end.isoformat(),
            "queries": _query(prop, start.isoformat(), end.isoformat(), "query", 1000),
            "pages": _query(prop, start.isoformat(), end.isoformat(), "page", 300)}
    day = today.isoformat()
    store.set_json(f"s:seo:snap:{day}", snap)
    store.redis("EXPIRE", f"s:seo:snap:{day}", (KEEP + 5) * 86400)
    store.redis("LREM", "s:seo:snaps", 0, day)
    store.redis("LPUSH", "s:seo:snaps", day)
    store.redis("LTRIM", "s:seo:snaps", 0, KEEP - 1)
    return snap


def _days():
    return store.redis("LRANGE", "s:seo:snaps", 0, KEEP - 1) or []


def _match(rows, keyword):
    """The query row for a target keyword: an exact match, else the query with most impressions that contains it."""
    k = keyword.lower().strip()
    exact = [r for r in rows if r[0].lower() == k]
    if exact:
        return exact[0], True
    near = [r for r in rows if k in r[0].lower()]
    return (max(near, key=lambda r: r[2]), False) if near else (None, False)


def report():
    """What /owner/seo shows: totals, tracked keywords, top queries and pages, each with the change since a week earlier."""
    days = _days()
    out = {"configured": configured(), "days": days, "snap": None}
    if not days:
        return out
    latest = store.get_json(f"s:seo:snap:{days[0]}")
    if not latest:
        return out
    prev = None
    for d in days[1:]:
        if (dt.date.fromisoformat(days[0]) - dt.date.fromisoformat(d)).days >= 7:
            prev = store.get_json(f"s:seo:snap:{d}")
            break
    before = {r[0]: r for r in (prev or {}).get("queries", [])}
    before_pages = {r[0]: r for r in (prev or {}).get("pages", [])}

    def change(old, pos):  # positive = moved up
        return round(old[3] - pos, 1) if old else None

    def row(r, old_map):
        old = old_map.get(r[0])
        return {"key": r[0], "clicks": r[1], "impressions": r[2], "position": r[3], "change": change(old, r[3]), "new": prev is not None and not old}

    queries = latest.get("queries", [])
    tracked = []
    for page, words in targets().items():
        for w in words:
            hit, exact = _match(queries, w)
            old, _ = _match((prev or {}).get("queries", []), w)
            tracked.append({"keyword": w, "page": page, "query": hit[0] if hit else "", "exact": exact,
                            "position": hit[3] if hit else None, "impressions": hit[2] if hit else 0, "clicks": hit[1] if hit else 0,
                            "change": change(old, hit[3]) if hit else None})
    tracked.sort(key=lambda t: (t["position"] is None, t["position"] or 0))
    rows = [row(r, before) for r in queries]
    out.update(snap={"start": latest["start"], "end": latest["end"], "site": latest["site"], "at": latest["at"]},
               prev={"start": prev["start"], "end": prev["end"]} if prev else None,
               totals={"clicks": sum(r[1] for r in queries), "impressions": sum(r[2] for r in queries), "queries": len(queries),
                       "top10": sum(1 for r in queries if r[3] <= 10), "top3": sum(1 for r in queries if r[3] <= 3)},
               tracked=tracked,
               top=sorted(rows, key=lambda r: -r["impressions"])[:100],
               almost=[r for r in sorted(rows, key=lambda r: -r["impressions"]) if 8 <= r["position"] <= 20][:30],
               movers=sorted([r for r in rows if r["change"]], key=lambda r: -abs(r["change"]))[:20],
               pages=[row(p, before_pages) for p in sorted(latest.get("pages", []), key=lambda p: -p[1])[:50]])
    return out
