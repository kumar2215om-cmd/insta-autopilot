"""Storage for the multi-account app: Upstash Redis (REST) in production, an in-memory stand-in locally.

Every key starts with "s:" so this app can share an Upstash database with the single-account app.
Per-account keys are "s:t:<ig_user_id>:...".
"""
import contextlib
import json
import os
import re
import threading
import time

import requests

import plans

REDIS_URL = os.environ.get("UPSTASH_REDIS_REST_URL") or os.environ.get("KV_REST_API_URL")
REDIS_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN") or os.environ.get("KV_REST_API_TOKEN")


class MemoryRedis:
    """The handful of Redis commands this app uses, for local runs and tests (lost on restart)."""

    def __init__(self):
        self.data, self.expiry, self.lock = {}, {}, threading.RLock()

    def _alive(self, k):
        if k in self.expiry and self.expiry[k] < time.time():
            self.data.pop(k, None)
            self.expiry.pop(k, None)
        return k in self.data

    def __call__(self, cmd, *a):
        cmd = cmd.upper()
        with self.lock:
            if cmd == "GET":
                return self.data[a[0]] if self._alive(a[0]) else None
            if cmd == "SET":
                k, v, opts = a[0], str(a[1]), [str(o).upper() for o in a[2:]]
                if "NX" in opts and self._alive(k):
                    return None
                keep = "KEEPTTL" in opts and self._alive(k)
                self.data[k] = v
                if not keep:
                    self.expiry.pop(k, None)
                if "EX" in opts:
                    self.expiry[k] = time.time() + int(a[2 + opts.index("EX") + 1])
                return "OK"
            if cmd == "INCR":
                n = int(self.data[a[0]]) + 1 if self._alive(a[0]) else 1
                self.data[a[0]] = str(n)
                return n
            if cmd == "DEL":
                return sum(self.data.pop(k, None) is not None for k in a)
            if cmd == "LPUSH":
                lst = self.data.setdefault(a[0], [])
                for v in a[1:]:
                    lst.insert(0, str(v))
                return len(lst)
            if cmd == "LTRIM":
                lst = self.data.get(a[0], [])
                stop = len(lst) if int(a[2]) == -1 else int(a[2]) + 1
                self.data[a[0]] = lst[int(a[1]):stop]
                return "OK"
            if cmd == "LREM":  # count 0 only: removes every copy
                lst = self.data.get(a[0], [])
                keep = [x for x in lst if x != str(a[2])]
                self.data[a[0]] = keep
                return len(lst) - len(keep)
            if cmd == "LRANGE":
                lst = self.data.get(a[0], [])
                stop = len(lst) if int(a[2]) == -1 else int(a[2]) + 1
                return lst[int(a[1]):stop]
            if cmd == "HINCRBY":
                h = self.data.setdefault(a[0], {})
                h[a[1]] = str(int(h.get(a[1], 0)) + int(a[2]))
                return int(h[a[1]])
            if cmd == "HSET":
                h = self.data.setdefault(a[0], {})
                added = 0
                for i in range(1, len(a), 2):
                    added += a[i] not in h
                    h[str(a[i])] = str(a[i + 1])
                return added
            if cmd == "HGET":
                return self.data.get(a[0], {}).get(str(a[1]))
            if cmd == "HDEL":
                h = self.data.get(a[0], {})
                return sum(1 for f in a[1:] if h.pop(str(f), None) is not None)
            if cmd == "EXPIRE":
                if a[0] in self.data:
                    self.expiry[a[0]] = time.time() + int(a[1])
                    return 1
                return 0
            if cmd == "HLEN":
                return len(self.data.get(a[0], {}))
            if cmd == "HGETALL":
                h = self.data.get(a[0], {})
                return [x for kv in h.items() for x in kv]
            if cmd == "SADD":
                s = self.data.setdefault(a[0], set())
                before = len(s)
                s.update(str(v) for v in a[1:])
                return len(s) - before
            if cmd == "SREM":
                s = self.data.get(a[0], set())
                return sum(1 for v in a[1:] if str(v) in s and not s.discard(str(v)))
            if cmd == "SMEMBERS":
                return sorted(self.data.get(a[0], set()))
            if cmd == "SCARD":
                return len(self.data.get(a[0], set()))
            if cmd == "ZADD":
                z = self.data.setdefault(a[0], {})
                added = 0
                for i in range(1, len(a), 2):
                    added += str(a[i + 1]) not in z
                    z[str(a[i + 1])] = float(a[i])
                return added
            if cmd == "ZRANGEBYSCORE":
                z = self.data.get(a[0], {})
                lo = float("-inf") if str(a[1]) == "-inf" else float(a[1])
                hi = float("inf") if str(a[2]) == "+inf" else float(a[2])
                rows = [m for m, sc in sorted(z.items(), key=lambda kv: kv[1]) if lo <= sc <= hi]
                if len(a) >= 6 and str(a[3]).upper() == "LIMIT":
                    rows = rows[int(a[4]):int(a[4]) + int(a[5])]
                return rows
            if cmd == "ZREM":
                z = self.data.get(a[0], {})
                return sum(1 for m in a[1:] if z.pop(str(m), None) is not None)
        raise ValueError(f"MemoryRedis: unsupported command {cmd}")


_memory = MemoryRedis()


_http = threading.local()  # one keep-alive HTTPS connection to Redis per thread, instead of a new TLS handshake per command

# Within one web request the account and login records are read several times (auth, plan, role, the page itself).
# They're remembered for the rest of that request; any command that writes the key forgets it again.
_REQUEST_CACHED = re.compile(r"s:t:\d+(:(rules|token_dead|rate_limited))?|s:u:[0-9a-f]+")
_READ_ONLY = {"GET", "HGET", "HGETALL", "HMGET", "LRANGE", "LLEN", "SMEMBERS", "SISMEMBER", "SCARD", "EXISTS", "TTL", "MGET",
              "ZRANGE", "ZREVRANGE", "ZSCORE", "ZCARD", "SCAN", "KEYS", "TYPE"}


def _request_cache():
    try:
        from flask import g, has_request_context
    except ImportError:  # pragma: no cover
        return None
    if not has_request_context():
        return None
    if "_redis_cache" not in g:
        g._redis_cache = {}
    return g._redis_cache


def _send(command):
    if not REDIS_URL:
        return _memory(*command)
    session = getattr(_http, "session", None)
    if session is None:
        session = _http.session = requests.Session()
    r = session.post(REDIS_URL, headers={"Authorization": f"Bearer {REDIS_TOKEN}"}, json=[str(c) for c in command], timeout=10)
    r.raise_for_status()
    return r.json()["result"]


def pipeline(commands):
    """Several read commands in one round trip (Upstash's /pipeline endpoint). Returns their results in order."""
    commands = [[str(c) for c in cmd] for cmd in commands]
    if not commands:
        return []
    if not REDIS_URL:
        return [_memory(*cmd) for cmd in commands]
    session = getattr(_http, "session", None)
    if session is None:
        session = _http.session = requests.Session()
    r = session.post(REDIS_URL.rstrip("/") + "/pipeline", headers={"Authorization": f"Bearer {REDIS_TOKEN}"}, json=commands, timeout=10)
    r.raise_for_status()
    out = []
    for item in r.json():
        if item.get("error"):
            raise RuntimeError(item["error"])
        out.append(item.get("result"))
    return out


def _hash(flat):
    flat = flat or []
    return {flat[i]: int(flat[i + 1]) for i in range(0, len(flat), 2)}


_batch = threading.local()


@contextlib.contextmanager
def batch(size=200):
    """Collects writes and sends them in a few pipelined requests (e.g. building the demo account: ~950 writes would
    otherwise be ~950 round trips). A read flushes what's pending first, so it always sees the writes before it.
    Writes inside a batch return None, so only use it for code that doesn't need a write's reply."""
    _batch.cmds, _batch.size = [], size
    try:
        yield
    finally:
        _flush_batch()
        _batch.cmds = None


def _flush_batch():
    cmds = getattr(_batch, "cmds", None)
    while cmds:
        chunk, cmds[:] = cmds[:_batch.size], cmds[_batch.size:]
        pipeline(chunk)


def redis(*command):
    if getattr(_batch, "cmds", None) is not None:
        if str(command[0]).upper() not in _READ_ONLY:
            _batch.cmds.append(command)
            return None
        _flush_batch()
    cache = _request_cache()
    if cache is None:
        return _send(command)
    name = str(command[0]).upper()
    if name == "GET" and len(command) == 2 and _REQUEST_CACHED.fullmatch(str(command[1])):
        key = str(command[1])
        if key not in cache:
            cache[key] = _send(command)
        return cache[key]
    if name not in _READ_ONLY:
        for arg in command[1:]:  # a write (SET, DEL, …) to a remembered key: read it fresh next time
            cache.pop(str(arg), None)
    return _send(command)


def prefetch(keys):
    """Reads many account/login records in one round trip and remembers them for the rest of the web request
    (pages that list every account, like /owner, would otherwise make hundreds of calls one after another)."""
    cache = _request_cache()
    keys = [k for k in dict.fromkeys(keys) if _REQUEST_CACHED.fullmatch(k) and (cache is None or k not in cache)]
    if cache is None or not keys:
        return
    for i in range(0, len(keys), 200):
        chunk = keys[i:i + 200]
        for k, v in zip(chunk, pipeline([("GET", k) for k in chunk])):
            cache[k] = v


def counts_many(ig_ids):
    """counts() for several accounts in one round trip."""
    ig_ids = list(ig_ids)
    return dict(zip(ig_ids, (_hash(v) for v in pipeline([("HGETALL", account_key(i, "counts")) for i in ig_ids]))))


def get_json(key, default=None):
    raw = redis("GET", key)
    return json.loads(raw) if raw else default


def set_json(key, value):
    redis("SET", key, json.dumps(value, ensure_ascii=False))


def claim(key, seconds=30 * 86400):
    """True the first time a key is claimed, so each comment/button tap is handled once."""
    return redis("SET", key, 1, "NX", "EX", seconds) == "OK"


def hash_all(key):
    flat = redis("HGETALL", key) or []
    return {flat[i]: int(flat[i + 1]) for i in range(0, len(flat), 2)}


# ---------- scheduled follow-up DMs ----------

FOLLOWUPS = "s:followups"


def schedule(due_at, item):
    redis("ZADD", FOLLOWUPS, int(due_at), json.dumps(item, sort_keys=True))


def take_due(limit=25):
    """Due items, each returned to exactly one caller (ZREM decides who got it)."""
    out = []
    for raw in redis("ZRANGEBYSCORE", FOLLOWUPS, "-inf", int(time.time()), "LIMIT", 0, limit) or []:
        if int(redis("ZREM", FOLLOWUPS, raw) or 0):
            out.append(json.loads(raw))
    return out


# ---------- per-automation numbers (Auto DM list) ----------

_expiry_set = {}  # key -> day an EXPIRE was last sent from this server (a TTL of weeks needs refreshing once a day, not per hit)


def expire_daily(key, seconds):
    today = day_str()
    if _expiry_set.get(key) != today:
        redis("EXPIRE", key, seconds)
        if len(_expiry_set) > 5000:
            _expiry_set.clear()
        _expiry_set[key] = today


def rule_count(ig_id, key, field, n=1):
    redis("HINCRBY", account_key(ig_id, f"rs:{key}"), field, n)
    # per day ("2026-11-12|runs") and per hour of the day in India ("21|runs") for the automation's insights
    daily, hourly = account_key(ig_id, f"rsd:{key}"), account_key(ig_id, f"rsh:{key}")
    redis("HINCRBY", daily, f"{day_str()}|{field}", n)
    expire_daily(daily, 120 * 86400)
    redis("HINCRBY", hourly, f"{time.gmtime(time.time() + 19800).tm_hour}|{field}", n)


def rule_daily(ig_id, key, n=30):
    """[(date, {field: count})] for the last n days, oldest first; days older than 90 are dropped."""
    flat = hash_all(account_key(ig_id, f"rsd:{key}"))
    old = [f for f in flat if f.split("|")[0] < day_str(90)]
    if old:
        redis("HDEL", account_key(ig_id, f"rsd:{key}"), *old)
    out = []
    for i in range(n - 1, -1, -1):
        d = day_str(i)
        out.append((d, {f.split("|", 1)[1]: v for f, v in flat.items() if f.startswith(d + "|")}))
    return out


def rule_hours(ig_id, key, field="runs"):
    flat = hash_all(account_key(ig_id, f"rsh:{key}"))
    return [flat.get(f"{h}|{field}", 0) for h in range(24)]


def move_rule_stats(ig_id, old, new):
    """Numbers follow an automation that moved (e.g. a next-post automation landing on the new reel)."""
    for p in ("rs", "rsd", "rsh"):
        for f, n in hash_all(account_key(ig_id, f"{p}:{old}")).items():
            redis("HINCRBY", account_key(ig_id, f"{p}:{new}"), f, n)
        redis("DEL", account_key(ig_id, f"{p}:{old}"))


def rule_stats(ig_id, keys):
    keys = list(keys)
    flats = pipeline([("HGETALL", account_key(ig_id, f"rs:{k}")) for k in keys])
    return {k: _hash(f) for k, f in zip(keys, flats)}


# ---------- plans ----------

def is_pro(acc):
    """Any paid plan (set by hand until billing exists), or free Pro months earned through referrals. See plans.py."""
    return bool(acc) and plans.is_paid(acc)


def grant_pro_days(acc, days):
    acc["pro_until"] = int(max(time.time(), acc.get("pro_until", 0)) + days * 86400)


# ---------- accounts ----------

def account_key(ig_id, part=""):
    return f"s:t:{ig_id}" + (f":{part}" if part else "")


def load_account(ig_id):
    return get_json(account_key(ig_id)) if ig_id else None


def save_account(acc):
    set_json(account_key(acc["id"]), acc)
    redis("SADD", "s:accounts", acc["id"])
    if acc.get("username"):  # public link page lookup: replyinbox.in/<username>
        redis("SET", f"s:user:{acc['username'].lower()}", acc["id"])


def owner_settings(acc, name):
    """Settings the owner changes on a page (AI replies, agents), kept under their own key as well, so an older copy of the
    account saved by a webhook running at the same moment can't switch them back. Falls back to the account's own copy."""
    if acc and acc.get("id"):
        v = get_json(account_key(acc["id"], f"cfg:{name}"))
        if v is not None:
            return v
    return (acc or {}).get(name) or {}


def save_owner_settings(acc, name, value):
    acc[name] = value
    set_json(account_key(acc["id"], f"cfg:{name}"), value)
    save_account(acc)


def account_by_username(username):
    return load_account(redis("GET", f"s:user:{username.lower()}"))


def account_ids():
    return redis("SMEMBERS", "s:accounts") or []


def delete_account(ig_id):
    """Removes an account and everything stored for it (used by Disconnect and Meta's deletion callback)."""
    parts = ["", "rules", "activity", "counts", "rate_limited", "token_dead", "stats", "report", "autos", "medias",
             "page", "contacts", "clicks", "retry", "giveaways", "recent", "broadcasts", "push", "notes", "drafts", "youtube", "ytvideos", "pic_ok", "files", "cfg:ai", "cfg:agents"]
    medias = redis("SMEMBERS", account_key(ig_id, "medias")) or []
    acc = load_account(ig_id) or {}
    if acc.get("mcp_key_hash"):
        redis("DEL", f"s:mcpkey:{acc['mcp_key_hash']}")
    if acc.get("username") and redis("GET", f"s:user:{acc['username'].lower()}") == ig_id:
        redis("DEL", f"s:user:{acc['username'].lower()}")
    redis("DEL", *[account_key(ig_id, f"day:{day_str(i)}") for i in range(41)])
    abs_ = [account_key(ig_id, f"{p}:{k}") for k in load_rules(ig_id).get("reels", {}) for p in ("ab", "rs", "rsd", "rsh")]
    if abs_:
        redis("DEL", *abs_)
    threads = redis("HGETALL", account_key(ig_id, "threads")) or []
    chats = [account_key(ig_id, f"chat:{u}") for u in threads[::2]]
    redis("DEL", *[account_key(ig_id, p) for p in parts + ["threads"]], *chats,
          *[account_key(ig_id, f"m:{m}") for m in medias])
    redis("SREM", "s:accounts", ig_id)


def load_rules(ig_id):
    return get_json(account_key(ig_id, "rules"), {"reels": {}})


def save_rules(ig_id, rules):
    set_json(account_key(ig_id, "rules"), rules)


BLOCKED_BY_SETTINGS = {1545133}  # Instagram refused: the person's message settings don't allow this DM


def readable_error(detail):
    """Meta's errors arrive as raw JSON with escaped (often non-English) text: say what happened in plain words."""
    text = str(detail or "")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return text
    try:
        err = json.loads(m.group(0)).get("error") or {}
    except ValueError:
        return text
    code, sub = err.get("code"), err.get("error_subcode")
    if sub in BLOCKED_BY_SETTINGS:
        return (f"Instagram didn't deliver this DM because of this person's message settings (for example, they only take DMs "
                f"from people they follow). No app can send it; nothing to fix on your side. (code {code}/{sub})")
    if code == 10 or sub == 2018278:
        return f"Instagram allows a DM only within 7 days of their comment or message. (code {code}/{sub})"
    words = err.get("error_user_msg") or err.get("message") or ""
    prefix = text[:m.start()].strip().rstrip(":").strip()
    return f"{prefix + ': ' if prefix else ''}{words} (code {code}{'/' + str(sub) if sub else ''})".strip()


def log_activity(ig_id, media_id, username, comment, action, status, detail=""):
    if status == "error":
        detail = readable_error(detail)
    key = account_key(ig_id, "activity")
    redis("LPUSH", key, json.dumps({
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "media_id": media_id,
        "username": username, "comment": comment[:300], "action": action, "status": status,
        "detail": str(detail)[:500]}, ensure_ascii=False))
    redis("LTRIM", key, 0, ACTIVITY_KEEP - 1)


ACTIVITY_KEEP = 500


def recent_activity(ig_id, n=100):
    return [json.loads(x) for x in redis("LRANGE", account_key(ig_id, "activity"), 0, n - 1) or []]


def day_str(offset_days=0):
    """Today's date in India (most creators are there), or offset_days earlier."""
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 19800 - offset_days * 86400))


def count(ig_id, field, n=1):
    redis("HINCRBY", account_key(ig_id, "counts"), field, n)
    if ":" not in field:  # per-day numbers for the weekly summary (monthly counters already carry their month)
        key = account_key(ig_id, f"day:{day_str()}")
        redis("HINCRBY", key, field, n)
        expire_daily(key, 40 * 86400)


def days(ig_id, n=14):
    """[(date, {field: count})] for the last n days, oldest first."""
    dates = [day_str(i) for i in range(n - 1, -1, -1)]
    flats = pipeline([("HGETALL", account_key(ig_id, f"day:{d}")) for d in dates])  # one round trip, not n
    return [(d, _hash(f)) for d, f in zip(dates, flats)]


def counts(ig_id):
    return hash_all(account_key(ig_id, "counts"))


# ---------- per-reel numbers and auto-setup log ----------

def media_count(ig_id, media_id, field, n=1):
    if not media_id or not str(media_id).isdigit():
        return
    redis("HINCRBY", account_key(ig_id, f"m:{media_id}"), field, n)
    redis("SADD", account_key(ig_id, "medias"), media_id)


def media_counts(ig_id, media_id):
    return hash_all(account_key(ig_id, f"m:{media_id}"))


def log_auto(ig_id, event):
    key = account_key(ig_id, "autos")
    redis("LPUSH", key, json.dumps(event, ensure_ascii=False))
    redis("LTRIM", key, 0, 19)


def recent_autos(ig_id):
    return [json.loads(x) for x in redis("LRANGE", account_key(ig_id, "autos"), 0, 19) or []]


# ---------- link-in-bio page ----------

def load_page(ig_id):
    return get_json(account_key(ig_id, "page"))


def save_page(ig_id, page):
    set_json(account_key(ig_id, "page"), page)


def count_click(ig_id, item_id):
    redis("HINCRBY", account_key(ig_id, "clicks"), item_id, 1)


def clicks(ig_id):
    return hash_all(account_key(ig_id, "clicks"))


# ---------- contacts: everyone who commented, DMed or tapped a button ----------

MAX_CONTACTS = 5000


def contact_key(username, igsid=""):
    return (username or "").lower() or f"id:{igsid}"


def save_contact(ig_id, contact):
    key = account_key(ig_id, "contacts")
    redis("HSET", key, contact_key(contact.get("username"), contact.get("igsid", "")), json.dumps(contact, ensure_ascii=False))


def get_contact(ig_id, username="", igsid=""):
    raw = redis("HGET", account_key(ig_id, "contacts"), contact_key(username, igsid))
    return json.loads(raw) if raw else None


def clean_tags(tags):
    out = []
    for t in tags or []:
        t = " ".join(str(t).strip().lower().split())[:24]
        if t and t not in out:
            out.append(t)
    return out[:20]


def touch_contact(ig_id, username="", igsid="", keyword="", followed=None, source="", email="", phone="", tags=()):
    """Adds or updates one person who interacted with an automation."""
    if not username and not igsid:
        return
    key = account_key(ig_id, "contacts")
    field = contact_key(username, igsid)
    raw = redis("HGET", key, field)
    now = int(time.time())
    if raw:
        c = json.loads(raw)
    else:
        if int(redis("HLEN", key) or 0) >= MAX_CONTACTS if REDIS_URL else False:
            return
        c = {"username": username, "igsid": igsid, "first_at": now, "interactions": 0, "email": "", "followed": False}
    c["last_at"] = now
    c["interactions"] = c.get("interactions", 0) + 1
    if username:
        c["username"] = username
    if igsid:
        c["igsid"] = igsid
    if keyword:
        c["keyword"] = keyword
    if source:
        c["source"] = source
    if followed:
        c["followed"] = True
    if email:
        c["email"] = email
    if phone:
        c["phone"] = phone
    if tags:
        c["tags"] = clean_tags(list(c.get("tags") or []) + list(tags))
    redis("HSET", key, field, json.dumps(c, ensure_ascii=False))


def set_contact_tags(ig_id, key, tags):
    raw = redis("HGET", account_key(ig_id, "contacts"), key)
    if not raw:
        return None
    c = json.loads(raw)
    c["tags"] = clean_tags(tags)
    redis("HSET", account_key(ig_id, "contacts"), key, json.dumps(c, ensure_ascii=False))
    return c


def contacts(ig_id):
    flat = redis("HGETALL", account_key(ig_id, "contacts")) or []
    rows = [json.loads(flat[i + 1]) for i in range(0, len(flat), 2)]
    return sorted(rows, key=lambda c: -c.get("last_at", 0))
