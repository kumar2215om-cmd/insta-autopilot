"""Scheduled Instagram posts: a photo, a carousel (2-10 photos) or a Reel, published at a set time, with an optional Auto DM
on the new post (comment a keyword → get the link in DMs) from the moment it goes live.

Publishing needs the instagram_business_content_publish permission. Until Meta approves it for the app, only people with a
role on the Meta app can grant it, so the page is shown to SCHEDULE_ACCOUNTS (usernames, comma separated, or "all") and
posting permission is asked separately (the "Allow posting" button), never on the normal login.

How a post goes out (Instagram API with Instagram Login):
- photo:    POST me/media {image_url, caption} → container → me/media_publish
- carousel: one container per photo (is_carousel_item) → POST me/media {media_type=CAROUSEL, children} → publish
- Reel:     POST me/media {media_type=REELS, upload_type=resumable} → the video's bytes go to rupload.facebook.com in
            pieces (the video is stored in pieces anyway: Vercel functions take 4.5 MB at a time) → wait for
            status_code FINISHED → publish
Photos are public through /f/<id>/<name> (unguessable id), which Instagram downloads from.

Timing: each post sits in DUE (a sorted set by time). Upstash QStash (QSTASH_TOKEN) calls /hooks/publish at the exact
minute; without it, due posts go out with the next webhook / dashboard visit / daily cron. A step that has to wait
(Reel processing) puts the post back in DUE a little later. While a step runs, the post is leased for LEASE seconds so a
crash is retried instead of lost.

Post: s:post:<id> = {id, acc, kind, caption, at, photos: [{id, url}], video, auto_dm, status, error, container,
children, sent, checks, media_id, permalink, created, published_at}. s:posts:<acc> = sorted set of ids by time.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import time

import requests

import engine
import files
import store
import videos

DUE = "s:posts:due"
KINDS = ("photo", "carousel", "reel")
CAPTION_MAX = 2200
HASHTAGS_MAX = 30
MAX_PHOTOS = 10
REEL_MAX_MB = 300
LEASE = 300           # seconds a running step holds a post before another runner may retry it
STEP_BUDGET = 40      # seconds of uploading per step (functions stop at 60)
CHECK_EVERY = 20      # seconds between "is the Reel ready?" checks
MAX_CHECKS = 90       # 30 minutes of processing, then give up
MAX_TRIES = 3         # Instagram/network hiccups before a post is marked failed
MAX_AHEAD = 75 * 86400
SCOPE = "instagram_business_content_publish"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"
STATUSES = ("scheduled", "publishing", "published", "failed")


class PostError(Exception):
    """A problem to show the person as it is."""


def _env(name, default=""):
    return os.environ.get(name, default).strip()


def available(acc):
    """Whether this account sees Schedule posts (SCHEDULE_ACCOUNTS: usernames/ids, or "all")."""
    allow = {a.strip().lstrip("@").lower() for a in _env("SCHEDULE_ACCOUNTS").split(",") if a.strip()}
    return bool(acc) and acc.get("platform") != "facebook" and ("all" in allow or str(acc.get("id")) in allow or (acc.get("username") or "").lower() in allow)


def can_publish(acc):
    return bool(acc.get("can_publish"))


# ---------- storage ----------

def _key(pid):
    return f"s:post:{pid}"


def _index(acc_id):
    return f"s:posts:{acc_id}"


def get(acc_id, pid):
    p = store.get_json(_key(pid)) if pid and re.fullmatch(r"[\w-]{6,24}", pid) else None
    return p if p and p.get("acc") == acc_id else None


def save(p):
    store.set_json(_key(p["id"]), p)


def all_posts(acc_id):
    ids = store.redis("ZRANGEBYSCORE", _index(acc_id), "-inf", "+inf") or []
    posts = [store.get_json(_key(i)) for i in ids]
    return [p for p in posts if p]


def view(p):
    """What the page sees."""
    out = {k: p.get(k) for k in ("id", "kind", "caption", "at", "status", "error", "media_id", "permalink", "created",
                                 "published_at", "auto_dm")}
    out["photos"] = [ph["url"] for ph in p.get("photos") or []]
    v = videos.get(p.get("video")) if p.get("video") else None
    out["video"] = {"id": v["id"], "name": v["name"], "size": v["size"]} if v else None
    out["progress"] = _progress(p)
    return out


def _progress(p):
    if p.get("status") != "publishing":
        return ""
    if p.get("kind") == "reel" and p.get("container"):
        v = videos.get(p.get("video")) or {}
        parts = v.get("parts") or 1
        if p.get("sent", 0) < parts:
            return f"Uploading to Instagram {int(100 * p.get('sent', 0) / parts)}%"
        return "Instagram is processing the Reel"
    return "Posting…"


# ---------- creating and editing ----------

# Every Auto DM rule field (save_rule checks each one again when the post goes live)
RULE_FIELDS = ("keywords", "comment_reply", "opening_dm", "opening_dm_b", "button_text", "require_follow", "follow_dm",
               "followed_button_text", "dm", "dm_button_text", "dm_button_url", "dm_buttons_more", "replies_on", "exclude", "menu",
               "track_links", "once_per_person", "delay_min", "tags", "ask_email", "email_dm", "email_required", "ask_phone",
               "phone_dm", "phone_required", "followup_on", "followup_hours", "followup_dm", "followup_button", "followup_url",
               "comments", "label", "starts_at", "ends_at")


def _clean_auto_dm(d):
    """The Auto DM to set up on the post once it's live (same fields as an Auto DM rule), or None."""
    if not isinstance(d, dict) or not d.get("on"):
        return None
    out = {"on": True}
    for k in RULE_FIELDS:
        v = d.get(k)
        if isinstance(v, str):
            out[k] = v.strip()[:1000]
        elif isinstance(v, bool) or isinstance(v, int):
            out[k] = v
        elif isinstance(v, list):
            out[k] = v[:20]
    out["keywords"] = [str(k).strip()[:40] for k in out.get("keywords") or [] if str(k).strip()][:20]
    if not out.get("dm"):
        raise PostError("Auto DM: write the DM (your message and link), or turn Auto DM off.")
    url = out.get("dm_button_url", "")
    if url and not re.match(r"https?://", url):
        out["dm_button_url"] = "https://" + url
    if len(json.dumps(out)) > 20000:
        raise PostError("Auto DM is too long.")
    return out


def _photo(acc, ref):
    """A photo the person uploaded to this account: {id, url}."""
    m = re.fullmatch(r"/f/([\w-]+)/([\w.-]+)", str(ref or ""))
    f = store.get_json(f"s:file:{m.group(1)}") if m else None
    if not f or f.get("acc") != acc["id"] or f["name"] != m.group(2):
        raise PostError("A photo is missing. Upload it again.")
    if f["name"].rsplit(".", 1)[-1].lower() not in ("jpg", "jpeg"):
        raise PostError("Instagram takes JPEG photos. Upload the photo again.")
    return {"id": f["id"], "url": files.link(f)}


def build(acc, data, old=None):
    """A post from what the page sent (new, or an edit of old). Raises PostError."""
    kind = data.get("kind")
    if kind not in KINDS:
        raise PostError("Pick photo, carousel or Reel.")
    caption = str(data.get("caption", "")).replace("\r\n", "\n").strip()
    if len(caption) > CAPTION_MAX:
        raise PostError(f"Caption is {len(caption)} characters. Instagram allows {CAPTION_MAX}.")
    if len(re.findall(r"(?<!\w)#\w", caption)) > HASHTAGS_MAX:
        raise PostError(f"Instagram allows up to {HASHTAGS_MAX} hashtags.")
    photos, video = [], ""
    if kind == "reel":
        v = videos.get(data.get("video"))
        if not v or v.get("acc") != acc["id"] or not v.get("done"):
            raise PostError("Upload the Reel video first.")
        if v.get("type") not in ("video/mp4", "video/quicktime"):
            raise PostError("Instagram takes MP4 or MOV videos for Reels.")
        video = v["id"]
    else:
        photos = [_photo(acc, r) for r in (data.get("photos") or [])[:MAX_PHOTOS + 1]]
        if kind == "photo" and len(photos) != 1:
            raise PostError("Add one photo." if not photos else "A photo post has one photo. Pick Carousel for more.")
        if kind == "carousel" and not 2 <= len(photos) <= MAX_PHOTOS:
            raise PostError(f"A carousel needs 2 to {MAX_PHOTOS} photos.")
    try:
        at = int(data.get("at") or 0)
    except (TypeError, ValueError):
        at = 0
    now = int(time.time())
    if data.get("now"):
        at = now
    if at < now - 60:
        raise PostError("That time has passed. Pick a time in the future.")
    if at > now + MAX_AHEAD:
        raise PostError("Schedule up to 75 days ahead.")
    p = dict(old or {"id": secrets.token_urlsafe(9), "acc": acc["id"], "created": now})
    p.update(kind=kind, caption=caption, at=at, photos=photos, video=video, auto_dm=_clean_auto_dm(data.get("auto_dm")),
             status="scheduled", error="")
    for k in ("container", "children", "sent", "checks", "tries"):
        p.pop(k, None)
    return p


def put(acc, p):
    """Saves a scheduled post and books its time."""
    save(p)
    store.redis("ZADD", _index(acc["id"]), p["at"], p["id"])
    _due(p, p["at"])


def remove(acc, p):
    store.redis("ZREM", _index(acc["id"]), p["id"])
    store.redis("ZREM", DUE, _member(p))
    store.redis("DEL", _key(p["id"]))
    if p.get("video") and p.get("status") != "publishing":
        v = videos.get(p["video"])
        if v and v.get("acc") == acc["id"]:
            videos.delete(v)


def _member(p):
    return f"{p['acc']}|{p['id']}"


def _due(p, at):
    store.redis("ZADD", DUE, int(at), _member(p))
    wake(p, at)


# ---------- timing (QStash) ----------

def _secret():
    return (_env("SECRET_KEY") or "replyinbox").encode()


def hook_sig(pid):
    return hmac.new(_secret(), f"publish|{pid}".encode(), hashlib.sha256).hexdigest()[:32]


def hook_ok(pid, sig):
    return bool(sig) and hmac.compare_digest(str(sig), hook_sig(pid))


_base = [""]


def set_base(url):
    """The public address QStash calls (set from requests; PUBLIC_URL wins)."""
    _base[0] = (_env("PUBLIC_URL") or url or "").rstrip("/")


def wake(p, at):
    """Asks QStash to call /hooks/publish/<id> at `at` (no-op without QSTASH_TOKEN)."""
    token, base = _env("QSTASH_TOKEN"), _base[0]
    if not token or not base.startswith("https://"):
        return False
    dest = f"{base}/hooks/publish/{p['id']}?sig={hook_sig(p['id'])}"
    try:
        r = requests.post(f"{_env('QSTASH_URL', 'https://qstash.upstash.io').rstrip('/')}/v2/publish/{dest}", timeout=10,
                          headers={"Authorization": f"Bearer {token}", "Upstash-Not-Before": str(int(at)),
                                   "Upstash-Retries": "2", "Content-Type": "application/json"}, data="{}")
        return r.ok
    except requests.RequestException:
        return False


# ---------- publishing ----------

def _lease(p):
    """True for exactly one runner: moves the post's due time LEASE ahead (crash → retried then)."""
    m = _member(p)
    if not store.claim(f"s:postlock:{p['id']}", LEASE - 10):
        return False
    store.redis("ZADD", DUE, int(time.time()) + LEASE, m)
    return True


def _unlock(p):
    store.redis("DEL", f"s:postlock:{p['id']}")


def run_due(load_account, on_published, limit=5):
    """Publishes (or moves forward) posts whose time has come. Returns how many were handled."""
    n = 0
    for m in store.redis("ZRANGEBYSCORE", DUE, "-inf", int(time.time()), "LIMIT", 0, limit) or []:
        acc_id, _, pid = m.partition("|")
        acc, p = load_account(acc_id), store.get_json(_key(pid))
        if not acc or not p or p.get("status") in ("published", "failed"):
            store.redis("ZREM", DUE, m)
            continue
        run(acc, p, on_published)
        n += 1
    return n


def run_one(acc, pid, on_published):
    p = get(acc["id"], pid)
    if not p or p.get("status") in ("published", "failed") or p.get("at", 0) > time.time():
        return p
    return run(acc, p, on_published)


def run(acc, p, on_published):
    """One step for a post; leaves it in DUE when there's more to do."""
    if not _lease(p):
        return p
    try:
        wait = _step(acc, p, on_published)
    except PostError as e:
        wait = _fail(p, str(e))
    except Exception as e:  # Instagram or network trouble: try again a few times
        p["tries"] = p.get("tries", 0) + 1
        msg = _readable(e)
        if p["tries"] >= MAX_TRIES or _final(e):
            wait = _fail(p, msg)
        else:
            p["error"] = msg
            save(p)
            wait = 60 * p["tries"]
    finally:
        _unlock(p)
    if wait is None:
        store.redis("ZREM", DUE, _member(p))
    else:
        _due(p, int(time.time()) + wait)
    return p


def _fail(p, msg):
    p.update(status="failed", error=msg)
    save(p)
    store.log_activity(p["acc"], p.get("media_id", ""), "", "", "schedule", "error", f"Scheduled post didn't go out: {msg}")
    return None


def _final(e):
    """Errors that won't fix themselves by trying again (bad media, no permission, logged out)."""
    t = str(e).replace(" ", "")
    return any(s in t for s in ('"code":190', '"code":10,', '"code":200,', '"code":100,', '"code":9004', '"code":2207'))


def _readable(e):
    t = str(e)
    try:
        err = json.loads(t.split(": ", 1)[1]).get("error", {})
        msg = err.get("error_user_msg") or err.get("message") or t
    except (IndexError, ValueError, AttributeError):
        msg = t
    if '"code":190' in t.replace(" ", ""):
        return "Instagram logged you out. Log in with Instagram again, then tap Retry."
    if "permission" in msg.lower() or '"code":10,' in t.replace(" ", ""):  # keep Instagram's words: they say which permission or role is missing
        return f"Instagram didn't allow posting. Instagram said: {msg}"[:300]
    return f"Instagram said: {msg}"[:300]


def _step(acc, p, on_published):
    if acc.get("demo"):
        raise PostError("The demo account can't post to Instagram.")
    if not can_publish(acc):
        raise PostError("ReplyInbox isn't allowed to post yet. Tap Allow posting, then Retry.")
    ig = engine.Instagram(acc)
    if p["status"] == "scheduled":
        p["status"] = "publishing"
        save(p)
    if not p.get("container"):
        _create(ig, p)
    if p["kind"] == "reel":
        v = videos.get(p["video"])
        if not v:
            raise PostError("The Reel video was deleted. Upload it again.")
        if p.get("sent", 0) < v["parts"]:
            _upload(acc, p, v)
            if p["sent"] < v["parts"]:
                return 1
    st = ig.get(p["container"], fields="status_code,status")
    code = st.get("status_code", "FINISHED")
    if code in ("ERROR", "EXPIRED"):
        raise PostError(f"Instagram couldn't use this {'video' if p['kind'] == 'reel' else 'photo'}: "
                        f"{st.get('status') or code}. Check the format (Reels: MP4, 9:16, 3s-15min).")
    if code == "IN_PROGRESS":
        p["checks"] = p.get("checks", 0) + 1
        save(p)
        if p["checks"] > MAX_CHECKS:
            raise PostError("Instagram took too long to process it. Tap Retry.")
        return CHECK_EVERY
    if code != "PUBLISHED" and not p.get("media_id"):
        p["media_id"] = str(ig.post("me/media_publish", form={"creation_id": p["container"]})["id"])
        save(p)  # saved right away: a crash after this must not post twice
    try:
        p["permalink"] = ig.get(p["media_id"], fields="permalink").get("permalink", "")
    except Exception:
        p["permalink"] = ""
    p.update(status="published", error="", published_at=int(time.time()))
    save(p)
    store.log_activity(p["acc"], p["media_id"], "", "", "schedule", "ok", "Scheduled post is live on Instagram")
    if p.get("auto_dm"):
        try:
            on_published(acc, p)
        except Exception as e:
            p["error"] = f"Posted, but the Auto DM couldn't be set up: {e}"[:300]
            save(p)
    if p.get("video"):  # Instagram has its own copy now
        v = videos.get(p["video"])
        if v:
            videos.delete(v)
    return None


def _create(ig, p):
    base = _base[0] or _env("PUBLIC_URL").rstrip("/")
    if p["kind"] == "photo":
        c = ig.post("me/media", form={"image_url": base + p["photos"][0]["url"], "caption": p["caption"]})
    elif p["kind"] == "carousel":
        kids = p.get("children") or []
        for ph in p["photos"][len(kids):]:
            kids.append(str(ig.post("me/media", form={"image_url": base + ph["url"], "is_carousel_item": True})["id"]))
            p["children"] = kids
            save(p)
        c = ig.post("me/media", form={"media_type": "CAROUSEL", "children": ",".join(kids), "caption": p["caption"]})
    else:
        c = ig.post("me/media", form={"media_type": "REELS", "upload_type": "resumable", "caption": p["caption"],
                                  "share_to_feed": True})
        p["sent"] = 0
    p["container"] = str(c["id"])
    save(p)


def _upload(acc, p, v):
    """Sends the Reel's stored pieces to Instagram, in order, until STEP_BUDGET is used."""
    start = time.monotonic()
    while p["sent"] < v["parts"] and time.monotonic() - start < STEP_BUDGET:
        n = p["sent"]
        url = v["chunks"][str(n)]
        hdr = {"authorization": f"Bearer {files._token()}"} if ".private.blob." in url else {}
        r = requests.get(url, headers=hdr, timeout=30)
        if not r.ok:
            raise RuntimeError(f"{r.status_code}: couldn't read the stored video")
        r = requests.post(f"{RUPLOAD}/{engine.API_VERSION}/{p['container']}", data=r.content, timeout=60,
                          headers={"Authorization": f"OAuth {acc['token']}", "offset": str(n * videos.CHUNK),
                                   "file_size": str(v["size"])})
        if not r.ok:
            raise RuntimeError(f"{r.status_code}: {r.text}")
        p["sent"] = n + 1
        save(p)


def retry(acc, p):
    """A failed post, back in the queue now (keeps a published container if it got that far)."""
    p.update(status="scheduled", error="", tries=0, checks=0)
    if p["kind"] == "reel" and p.get("container") and p.get("sent", 0) == 0:
        p.pop("container", None)
    if p.get("at", 0) < time.time():
        p["at"] = int(time.time())
    put(acc, p)
    return p


def rule_for(p):
    """The Auto DM rule (same shape the Auto DM editor sends) for a post that just went live."""
    rule = {k: v for k, v in p["auto_dm"].items() if k in RULE_FIELDS}
    return {**rule, "enabled": True, "label": rule.get("label") or (p.get("caption") or "Scheduled post").split("\n")[0][:80]}
