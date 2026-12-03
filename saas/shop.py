"""Digital products: creators sell files (PDFs, packs) and get paid straight to their bank, like SuperProfile.

Default since Dec 2026 (Route needs a registered company): the creator connects their OWN Razorpay account on Payments
(Key ID + Key Secret, secret stored encrypted). Orders are created on their account, Checkout uses their key, the payment is
checked with their secret, and the money settles to their bank from Razorpay. No fee or transfer. A buyer who closes the page
after paying is caught by reconcile_own() (no webhook comes from the creator's account). Route below stays for old setups.

Money flow (Razorpay Route): the buyer pays ReplyInbox's Razorpay account; each order carries a transfer of the
creator's share to the creator's Route "linked account", which Razorpay settles to the creator's bank. ReplyInbox keeps
its plan fee (plans.platform_fee). Route must be enabled on the Razorpay account (Dashboard → Route).

1. Payouts (once per login): onboard() creates the linked account (v2 Accounts API, type "route"), a stakeholder,
   the Route product configuration and its settlement bank details. Razorpay checks them (activation_status).
   Only the last 4 digits of the bank account are stored here.
2. Products (per Instagram account): title, price, description, optional cover image, and a private file (uploaded
   through files.py with paid=True, so /f/<id>/<name> never serves it).
3. Buying: /<username>/p/<id> → create_order() (amount from the product, never from the browser) → Razorpay Checkout →
   verify_checkout() or the webhook → fulfil() once: a download link /d/<token> (30 days, 20 downloads), an email to the
   buyer, the sale in the creator's Sales.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import time

import requests

import plans
import store
import users

API = "https://api.razorpay.com"
MAX_PRODUCTS = 50
DL_DAYS, DL_MAX = 30, 20
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


class ShopError(Exception):
    """A problem to show the person as it is."""


def _env(name, default=""):
    return os.environ.get(name, default).strip().strip("\"'").strip()


def ready():
    return bool(_env("RAZORPAY_KEY_ID") and _env("RAZORPAY_KEY_SECRET"))


def _rzp(method, path, body=None, auth=None):
    """auth: (key_id, secret) of a creator's own Razorpay account; ReplyInbox's own keys when None."""
    try:
        r = requests.request(method, API + path, json=body, timeout=25, auth=auth or (_env("RAZORPAY_KEY_ID"), _env("RAZORPAY_KEY_SECRET")))
    except requests.RequestException:
        raise ShopError("Razorpay didn't answer. Try again in a minute.")
    data = r.json() if r.content else {}
    if not r.ok:
        err = (data.get("error") or {}) if isinstance(data, dict) else {}
        desc = err.get("description") or f"HTTP {r.status_code}"
        print(f"Razorpay {method} {path} refused: {r.status_code} {err.get('code', '')} {desc}")
        if "route" in desc.lower() and ("not enabled" in desc.lower() or "not activated" in desc.lower()):
            raise ShopError("Payouts aren't switched on for ReplyInbox yet. Please try again in a few days.")
        raise ShopError(f"Razorpay: {desc}")
    return data


# ---------- payouts: the creator's Route linked account ----------

def payout(user):
    return (user or {}).get("payout") or {}


def can_sell(user):
    """Buyers can pay: the creator connected their own Razorpay keys, or (older way) has an active Route account."""
    return bool(own_keys(user)) or (ready() and payout(user).get("status") == "activated")


# ---------- the creator's own Razorpay account (keys pasted on Payments) ----------
# Razorpay Route needs a registered company, so most creators sell through their own Razorpay account instead: they paste
# its API Key ID and Key Secret, orders are created on their account and the money settles to their bank directly.
# ReplyInbox takes no cut of these sales (plans pay for it). The secret is stored encrypted (AES-GCM, key from
# KEYS_SECRET, else SECRET_KEY) and never sent back to the browser.
KEY_ID_RE = re.compile(r"^rzp_(live|test)_[A-Za-z0-9]{8,32}$")


def _aes():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    base = _env("KEYS_SECRET") or _env("SECRET_KEY")
    if not base:
        raise ShopError("Saving keys isn't set up on the server yet.")
    return AESGCM(hashlib.sha256(f"replyinbox-rzp|{base}".encode()).digest())


def _enc(text):
    import base64
    nonce = secrets.token_bytes(12)
    return base64.urlsafe_b64encode(nonce + _aes().encrypt(nonce, text.encode(), b"rzp")).decode()


def _dec(blob):
    import base64
    raw = base64.urlsafe_b64decode(blob.encode())
    return _aes().decrypt(raw[:12], raw[12:], b"rzp").decode()


def own_keys(user):
    """(key_id, secret) of the creator's own Razorpay account, or None."""
    k = (user or {}).get("rzp") or {}
    if not k.get("key_id") or not k.get("secret"):
        return None
    try:
        return k["key_id"], _dec(k["secret"])
    except Exception:
        return None  # the server's secret changed: the creator connects again


def keys_view(user):
    """What the Payments page shows (never the secret)."""
    k = (user or {}).get("rzp") or {}
    if not k.get("key_id"):
        return {"connected": False}
    return {"connected": bool(own_keys(user)), "key_id": k["key_id"][:13] + "…" + k["key_id"][-4:], "test": "_test_" in k["key_id"],
            "at": k.get("at"), "broken": not own_keys(user)}


def connect_keys(user, key_id, secret):
    key_id, secret = str(key_id or "").strip(), str(secret or "").strip()
    if not KEY_ID_RE.match(key_id):
        raise ShopError("The Key ID starts with rzp_live_ (or rzp_test_ to try it out). Copy it from Razorpay → Account & Settings → API Keys.")
    if not re.fullmatch(r"[A-Za-z0-9]{16,64}", secret):
        raise ShopError("That doesn't look like a Key Secret. It's shown once when you generate the key in Razorpay.")
    try:
        r = requests.get(API + "/v1/orders", params={"count": 1}, auth=(key_id, secret), timeout=20)
    except requests.RequestException:
        raise ShopError("Razorpay didn't answer. Try again in a minute.")
    if r.status_code == 401:
        raise ShopError("Razorpay says these keys are wrong. Check that the Key ID and Key Secret are from the same key.")
    if not r.ok:
        raise ShopError(f"Razorpay couldn't check the keys (HTTP {r.status_code}). Try again in a minute.")
    user["rzp"] = {"key_id": key_id, "secret": _enc(secret), "at": int(time.time())}
    users.save(user)
    return keys_view(user)


def disconnect_keys(user):
    user.pop("rzp", None)
    users.save(user)
    return keys_view(user)


def start_payment(owner, body, transfer=None):
    """Creates the Razorpay order: on the creator's own account when connected (no transfer, no fee), else on ours with
    the Route transfer. Returns (order, key_id for Checkout, own)."""
    own = own_keys(owner)
    if own:
        return _rzp("POST", "/v1/orders", body, auth=own), own[0], True
    if transfer:
        body = {**body, "transfers": [transfer]}
    return _rzp("POST", "/v1/orders", body), _env("RAZORPAY_KEY_ID"), False


def _order_auth(o):
    """The keys an order was made with: the creator's own, or ours (None)."""
    if not o.get("own"):
        return None
    keys = own_keys(users.get(o.get("owner")))
    if not keys:
        raise ShopError("We couldn't confirm the payment. If money was taken, the access link reaches your email within minutes.")
    return keys


def _capture_if_needed(o, payment_id):
    """Payments on a creator's account set to manual capture are only authorised: capture them so they aren't refunded."""
    try:
        auth = _order_auth(o)
        p = _rzp("GET", f"/v1/payments/{payment_id}", auth=auth)
        if p.get("order_id") != o["id"]:
            raise ShopError("That payment belongs to another order.")
        if p.get("status") == "authorized":
            _rzp("POST", f"/v1/payments/{payment_id}/capture", {"amount": p["amount"], "currency": p.get("currency", "INR")}, auth=auth)
        return p
    except ShopError:
        raise
    except Exception as e:
        print(f"capture check for {o['id']} failed: {e}")
        return {}


PENDING = "s:ownpending"  # own-account orders waiting for payment: {order_id: created}


def reconcile_own(limit=10, now=None):
    """Delivers own-account orders that were paid but whose buyer closed the page before we heard back (there's no webhook
    from the creator's Razorpay account). Checks each order for up to 2 days. Returns how many were delivered."""
    now = now or time.time()
    done = 0
    for oid in (store.redis("ZRANGEBYSCORE", PENDING, 0, int(now), "LIMIT", 0, limit) or []):
        o = store.get_json(f"s:shoporder:{oid}")
        if not o or o.get("status") == "paid" or o.get("created", 0) < now - 2 * 86400:
            store.redis("ZREM", PENDING, oid)
            continue
        try:
            items = (_rzp("GET", f"/v1/orders/{oid}/payments", auth=_order_auth(o)) or {}).get("items") or []
            paid = next((p for p in items if p.get("status") in ("captured", "authorized")), None)
            if paid:
                _capture_if_needed(o, paid["id"])
                fulfil(oid, paid["id"], paid.get("amount"))
                store.redis("ZREM", PENDING, oid)
                done += 1
            else:  # look again later, a bit less often as the order ages
                store.redis("ZADD", PENDING, int(min(now + 120 + (now - o.get("created", now)) // 4, now + 3 * 3600)), oid)
        except Exception as e:
            print(f"reconcile {oid} failed: {e}")
            store.redis("ZADD", PENDING, int(now + 600), oid)
    return done


def onboard(user, data):
    """Creates (or finishes) the creator's linked account with their bank details. Returns the payout record."""
    if not ready():
        raise ShopError("Payments aren't switched on yet.")
    d = {k: str(data.get(k, "")).strip() for k in ("name", "email", "phone", "pan", "account_number", "ifsc", "street",
                                                   "city", "state", "pincode")}
    d["pan"], d["ifsc"] = d["pan"].upper(), d["ifsc"].upper()
    d["phone"] = re.sub(r"\D", "", d["phone"])[-10:]
    d["account_number"] = re.sub(r"\s", "", d["account_number"])
    if len(d["name"]) < 3:
        raise ShopError("Enter the account holder's full name (as on the bank account).")
    if not EMAIL_RE.match(d["email"]):
        raise ShopError("Enter a valid email.")
    if len(d["phone"]) != 10:
        raise ShopError("Enter a 10-digit mobile number.")
    if not PAN_RE.match(d["pan"]):
        raise ShopError("Enter a valid PAN (like ABCDE1234F).")
    if not re.fullmatch(r"\d{9,18}", d["account_number"]):
        raise ShopError("Enter a valid bank account number.")
    if not IFSC_RE.match(d["ifsc"]):
        raise ShopError("Enter a valid IFSC code (like HDFC0001234).")
    if not (d["street"] and d["city"] and d["state"] and re.fullmatch(r"\d{6}", d["pincode"])):
        raise ShopError("Enter your full address with a 6-digit PIN code.")
    p = payout(user)
    if not p.get("account_id"):
        acc = _rzp("POST", "/v2/accounts", {
            "email": d["email"], "phone": d["phone"], "type": "route", "reference_id": user["id"][:20],
            "legal_business_name": d["name"], "business_type": "individual", "contact_name": d["name"],
            "profile": {"category": "education", "subcategory": "elearning", "addresses": {"registered": {
                "street1": d["street"][:100], "street2": d["city"][:100], "city": d["city"], "state": d["state"],
                "postal_code": d["pincode"], "country": "IN"}}},
            "legal_info": {"pan": d["pan"]}})
        p = {"account_id": acc["id"]}
        _rzp("POST", f"/v2/accounts/{acc['id']}/stakeholders", {"name": d["name"], "email": d["email"]})
    if not p.get("product_id"):
        prod = _rzp("POST", f"/v2/accounts/{p['account_id']}/products", {"product_name": "route", "tnc_accepted": True})
        p["product_id"] = prod["id"]
    conf = _rzp("PATCH", f"/v2/accounts/{p['account_id']}/products/{p['product_id']}", {
        "settlements": {"account_number": d["account_number"], "ifsc_code": d["ifsc"], "beneficiary_name": d["name"]},
        "tnc_accepted": True})
    p.update(name=d["name"], email=d["email"], bank=f"•••• {d['account_number'][-4:]}", ifsc=d["ifsc"],
             status=conf.get("activation_status") or "under_review", requirements=_reqs(conf), at=int(time.time()))
    user["payout"] = p
    users.save(user)
    return p


def _reqs(conf):
    return [str(r.get("reason_code") or r.get("field_reference") or r)[:80] for r in (conf.get("requirements") or [])][:5]


def refresh(user):
    """Asks Razorpay for the latest activation status (when it isn't activated yet)."""
    p = payout(user)
    if not p.get("product_id") or p.get("status") == "activated" or not ready():
        return p
    try:
        conf = _rzp("GET", f"/v2/accounts/{p['account_id']}/products/{p['product_id']}")
    except ShopError:
        return p
    p.update(status=conf.get("activation_status") or p.get("status"), requirements=_reqs(conf))
    user["payout"] = p
    users.save(user)
    return p


# ---------- products ----------

def _key(acc_id):
    return store.account_key(acc_id, "shop")


def products(acc_id):
    return store.get_json(_key(acc_id), [])


def count_view(acc_id, pid):
    """One visit to a product page (the creator's own visits and bots aren't counted)."""
    store.redis("HINCRBY", store.account_key(acc_id, "prodviews"), pid, 1)


def views(acc_id):
    return store.hash_all(store.account_key(acc_id, "prodviews")) or {}


def add_missing_slugs(acc_id):
    """Gives older products (made before link names) a readable link once; their old id link keeps working."""
    items = products(acc_id)
    if all(p.get("slug") for p in items):
        return items
    for p in items:
        if not p.get("slug"):
            p["slug"] = _free_slug(items, slugify(p["title"]), p["id"])
    store.set_json(_key(acc_id), items)
    return items


def get(acc_id, pid):
    """A product by its id or its link name (slug). Old id links keep working after a slug is set."""
    items = products(acc_id)
    return next((p for p in items if p["id"] == pid), None) or next((p for p in items if pid and p.get("slug") == pid), None)


SLUG_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,58}[a-z0-9])?")


def slugify(v):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", str(v or "").lower())).strip("-")[:60].strip("-")


def _free_slug(items, want, pid):
    """A link name no other product of this account uses (as slug or id); adds -2, -3… when taken."""
    taken = {x.get("slug") for x in items if x["id"] != pid} | {x["id"] for x in items if x["id"] != pid}
    base = want if SLUG_RE.fullmatch(want or "") and not re.fullmatch(r"[0-9a-f]{10}", want) else ""
    if not base:
        return ""
    slug, n = base, 1
    while slug in taken:
        n += 1
        slug = f"{base[:55]}-{n}"
    return slug


TYPES = ("file", "locked", "event", "booking")


def duplicate(acc, pid):
    """A hidden copy of a product (same file, price and settings; no sales) to edit and switch on."""
    items = products(acc["id"])
    p = next((x for x in items if x["id"] == pid), None)
    if not p:
        raise ShopError("Product not found.")
    if len(items) >= MAX_PRODUCTS:
        raise ShopError(f"You can have up to {MAX_PRODUCTS} products.")
    copy = {**p, "id": secrets.token_hex(5), "title": (p["title"] + " (copy)")[:100], "created": int(time.time()),
            "sales": 0, "revenue": 0, "enabled": False}
    copy["slug"] = _free_slug(items, slugify(copy["title"]), copy["id"])
    items.insert(items.index(p) + 1, copy)
    store.set_json(_key(acc["id"]), items)
    return copy
IST = 19800  # India Standard Time, UTC+5:30: creators set times in IST
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _https(v):
    v = str(v or "").strip()
    return v if v.startswith("https://") else ""


def _img(v):
    """A cover image: an https link or one uploaded here (/f/<id>/<name>)."""
    v = str(v or "").strip()
    return v if re.fullmatch(r"https://[^\s<>\"'`()\\]+", v) or re.fullmatch(r"/f/[\w-]{6,20}/[\w.-]{1,100}", v) else ""


def _int(v, lo, hi, default):
    try:
        n = int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _hhmm(v):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(v or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m and int(m.group(1)) < 24 and int(m.group(2)) < 60 else None


def parse_local(v):
    """'2026-12-05T19:30' in IST → epoch seconds, or None."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})", str(v or "").strip())
    if not m:
        return None
    import calendar
    y, mo, d, h, mi = map(int, m.groups())
    try:
        return calendar.timegm((y, mo, d, h, mi, 0)) - IST
    except (ValueError, OverflowError):
        return None


def when_text(ts, minutes=0):
    t = time.gmtime(ts + IST)
    s = time.strftime("%a %d %b %Y, %I:%M %p", t).replace(" 0", " ")
    return s + (f" ({minutes} min)" if minutes else "") + " IST"


def _s(v, n):
    return str(v or "").strip()[:n]


def _coupon_code(v):
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())[:20]


def _page_extras(d, cur, price):
    """The sales-page and checkout settings every product type has (discount, FAQs, about, coupons, tracking...)."""
    cur = cur or {}
    mrp = _int(d.get("mrp"), 0, 1000000, 0)
    old = {x["code"]: x for x in cur.get("coupons") or []}
    coupons = []
    for cp in (d.get("coupons") or [])[:30]:
        code = _coupon_code((cp or {}).get("code"))
        if code and code not in {c["code"] for c in coupons}:
            coupons.append({"code": code, "kind": "flat" if cp.get("kind") == "flat" else "pct", "value": _int(cp.get("value"), 1, 100000, 10),
                            "max": _int(cp.get("max"), 0, 100000, 0), "used": (old.get(code) or {}).get("used", 0), "on": cp.get("on", True) is not False})
    return {"mrp": mrp if mrp > price else 0, "link": _https(d.get("link")), "button": _s(d.get("button"), 25),
            "benefits": [_s(b, 160) for b in (d.get("benefits") or [])[:12] if _s(b, 160)],
            "faqs": [{"q": _s(f.get("q"), 200), "a": _s(f.get("a"), 1500)} for f in (d.get("faqs") or [])[:12]
                     if isinstance(f, dict) and _s(f.get("q"), 200)],
            "about": _s(d.get("about"), 1500), "show_about": d.get("show_about", True) is not False,
            "ask_phone": bool(d.get("ask_phone")), "stock": _int(d.get("stock"), 0, 100000, 0),
            "pixel": re.sub(r"\D", "", str(d.get("pixel", "")))[:20], "theme": "dark" if d.get("theme") == "dark" else "light",
            "terms": d.get("terms", True) is not False, "coupons": coupons}


def _fx():
    import courses
    return courses.fx()


def intl_price(p):
    """The US$ price for buyers outside India (0 when it's off)."""
    it = p.get("intl") or {}
    return it.get("usd", 0) if it.get("enabled") and p.get("price_mode") != "pwyw" else 0


def bump_target(acc_id, p):
    """The bump offer's product ({id, title, price}) if it still exists and can be sold at checkout, else None."""
    b = p.get("bump") or {}
    if not b.get("enabled") or not b.get("id") or b["id"] == p.get("id"):
        return None
    t = get(acc_id, b["id"])
    return {"id": t["id"], "title": t["title"]} if t and t.get("type", "file") in ("file", "locked") and t.get("enabled", True) else None


def quote(acc_id, prod, amount=None, coupon="", currency="INR", bump=False):
    """What a buyer pays, in whole rupees (or US$): {currency, base, item, coupon, gst, bump, total}.
    base: the fixed price, or their own amount (at least the minimum) when the customer decides; item: after the coupon;
    gst: added on top for Indian buyers when switched on; bump: the ticked add-on (rupee orders only)."""
    usd = currency == "USD" and intl_price(prod) > 0
    if usd:
        base = intl_price(prod)
    elif prod.get("price_mode") == "pwyw":
        base = _int(amount, 0, 1000000, -1)
        if base < prod["price"]:
            raise ShopError(f"Enter an amount of at least ₹{prod['price']:,}.")
    else:
        base = prod["price"]
    code, used = _coupon_code(coupon), None
    item = base
    if code:
        cp = next((x for x in prod.get("coupons") or [] if x["code"] == code and x.get("on", True)), None)
        if not cp or (cp.get("max") and cp.get("used", 0) >= cp["max"]):
            raise ShopError("That coupon isn't valid.")
        # flat coupons are in rupees; on a dollar price they take off the same value in dollars
        off = round(base * cp["value"] / 100) if cp["kind"] == "pct" else (round(cp["value"] / _fx()) if usd else cp["value"])
        item, used = max(1, base - off), cp["code"]
    g = prod.get("gst") or {}
    gst = round(item * g.get("pct", 18) / 100) if g.get("enabled") and not usd else 0
    b = prod.get("bump") or {}
    extra = b.get("price", 0) if bump and not usd and bump_target(acc_id, prod) else 0
    return {"currency": "USD" if usd else "INR", "base": base, "item": item, "coupon": used, "gst": gst, "bump": extra,
            "total": item + gst + extra}


GSTIN_RE = r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]"


def _sell_extras(acc, d, p):
    """Customer-decides price, US$ price, GST on top and a bump offer (the last three on Creator and up, like courses)."""
    import plans
    simple = p["type"] in ("file", "locked")
    mode = "pwyw" if d.get("price_mode") == "pwyw" and simple else "fixed"
    if not plans.has(acc, "sell_extras"):
        d = {**d, "intl": {}, "gst": {}, "bump": {}}
    it = d.get("intl") or {}
    intl = {"enabled": bool(it.get("enabled")) and simple and mode == "fixed", "usd": _int(it.get("usd"), 0, 5000, 0)}
    if intl["enabled"] and intl["usd"] < 1:
        raise ShopError("Other currencies: enter a US$ price of at least $1.")
    g = d.get("gst") or {}
    gstin = re.sub(r"[^0-9A-Z]", "", str(g.get("gstin", "")).upper())[:15]
    if gstin and not re.fullmatch(GSTIN_RE, gstin):
        raise ShopError("That GSTIN doesn't look right (15 characters, like 07ABCDE1234F1Z5).")
    gst = {"enabled": bool(g.get("enabled")), "pct": _int(g.get("pct"), 1, 28, 18), "gstin": gstin, "name": _s(g.get("name"), 100)}
    b = d.get("bump") or {}
    bump = {"enabled": bool(b.get("enabled")), "id": _s(b.get("id"), 20), "price": _int(b.get("price"), 0, 100000, 0),
            "title": _s(b.get("title"), 100), "desc": _s(b.get("desc"), 300)}
    if bump["enabled"]:
        target = bump_target(acc["id"], {"id": p["id"], "bump": bump})
        if not target:
            raise ShopError("Bump offer: pick one of your other file or locked-content products.")
        if bump["price"] < 1:
            raise ShopError("Bump offer: enter its price (₹1 or more).")
        bump["title"] = bump["title"] or target["title"]
    return {"price_mode": mode, "intl": intl, "gst": gst, "bump": bump}


def stock_left(p):
    """Copies left when the creator limits sales (files and locked content), else None."""
    return None if not p.get("stock") else max(0, p["stock"] - int(p.get("sales") or 0))


def save_product(acc, data):
    items = products(acc["id"])
    pid = str(data.get("id") or "")
    cur = next((p for p in items if p["id"] == pid), None)
    kind = data.get("type") if data.get("type") in TYPES else (cur or {}).get("type", "file")
    title = str(data.get("title", "")).strip()[:100]
    try:
        price = int(float(str(data.get("price", "")).replace("₹", "").replace(",", "").strip()))
    except ValueError:
        price = 0
    if not title:
        raise ShopError("Give the product a title.")
    if not 10 <= price <= 100000:
        raise ShopError("Price must be between ₹10 and ₹1,00,000.")
    p = {**(cur or {"id": secrets.token_hex(5), "created": int(time.time()), "sales": 0, "revenue": 0}),
         "type": kind, "title": title, "price": price, "desc": str(data.get("desc", "")).strip()[:2000],
         "cover": _img(data.get("cover")), "enabled": data.get("enabled", True) is not False,
         "file_id": str(data.get("file_id") or (cur or {}).get("file_id") or ""),
         "file_name": str(data.get("file_name") or (cur or {}).get("file_name") or "")[:100]}
    if data.get("remove_file"):
        p["file_id"] = p["file_name"] = ""
    if "slug" in data and str(data.get("slug") or "").strip():
        want = slugify(data["slug"])
        if not SLUG_RE.fullmatch(want) or re.fullmatch(r"[0-9a-f]{10}", want):
            raise ShopError("Link name: use letters, numbers and dashes, like ai-viral-prompts.")
        p["slug"] = _free_slug(items, want, p["id"])
        if p["slug"] != want:
            raise ShopError(f"Another product already uses the link name \"{want}\". Try {p['slug']}.")
    elif not p.get("slug"):
        p["slug"] = _free_slug(items, slugify(title), p["id"])
    p.update(_page_extras(data, cur, price))
    p.update(_sell_extras(acc, data, p))
    if kind == "file" and not p["file_id"] and not p["link"]:
        raise ShopError("Upload the file buyers get, or add a link to it.")
    if kind == "locked":
        p["content"] = str(data.get("content", "")).strip()[:5000]
        if not p["content"] and not p["file_id"]:
            raise ShopError("Add the content buyers unlock (text or links), or a file.")
    if kind == "event":
        start = parse_local(data.get("start"))
        if not start:
            raise ShopError("Pick the event date and time.")
        if not cur and start < time.time():
            raise ShopError("The event date is in the past.")
        p.update(start=start, minutes=_int(data.get("minutes"), 10, 600, 60), capacity=_int(data.get("capacity"), 0, 100000, 0),
                 join_url=_https(data.get("join_url")))
    if kind == "booking":
        frm, to = _hhmm(data.get("from")), _hhmm(data.get("to"))
        days = sorted({int(d) for d in data.get("days") or [] if str(d).isdigit() and int(d) < 7})
        minutes = _int(data.get("minutes"), 10, 240, 30)
        if frm is None or to is None or to - frm < minutes:
            raise ShopError("Set your hours (e.g. 18:00 to 21:00), long enough for one session.")
        if not days:
            raise ShopError("Pick at least one day of the week.")
        p.update(minutes=minutes, days=days, frm=frm, to=to, ahead=_int(data.get("ahead"), 1, 60, 14),
                 notice=_int(data.get("notice"), 0, 72, 3), join_url=_https(data.get("join_url")))
    if not cur and len(items) >= MAX_PRODUCTS:
        raise ShopError(f"You can have up to {MAX_PRODUCTS} products.")
    items = [p if x["id"] == p["id"] else x for x in items] if cur else [p] + items
    store.set_json(_key(acc["id"]), items)
    return p


# ---------- events and bookings ----------

def seats_left(p):
    return None if not p.get("capacity") else max(0, p["capacity"] - int(p.get("sales") or 0))


def _booked_key(acc_id, pid):
    return store.account_key(acc_id, f"booked:{pid}")


def slots(acc_id, p, now=None):
    """Free start times (epoch) for a booking product, in the next `ahead` days."""
    now = now or time.time()
    booked = set(store.redis("SMEMBERS", _booked_key(acc_id, p["id"])) or [])
    out = []
    day0 = int((now + IST) // 86400) * 86400 - IST  # today 00:00 IST
    for d in range(p.get("ahead", 14) + 1):
        base = day0 + d * 86400
        if time.gmtime(base + IST).tm_wday not in p.get("days", []):
            continue
        t = p["frm"]
        while t + p["minutes"] <= p["to"]:
            ts = base + t * 60
            if ts >= now + p.get("notice", 3) * 3600 and str(ts) not in booked and not store.redis("GET", f"s:slothold:{p['id']}:{ts}"):
                out.append(ts)
            t += p["minutes"]
    return out[:400]


def delete_product(acc, pid):
    items = products(acc["id"])
    store.set_json(_key(acc["id"]), [p for p in items if p["id"] != pid])
    return len(items) != len(products(acc["id"]))


# ---------- buying ----------

def split(acc, price):
    """₹ the creator gets and our cut, for a sale of `price` ₹ on this account's plan."""
    f = plans.platform_fee(acc, price)
    return {"creator": max(0, f["creator_gets"]), "fee": f["total_fee"]}


def create_order(acc, prod, buyer):
    owner = users.owner_of(acc)
    if not owner or not can_sell(owner):
        raise ShopError("This product can't be bought right now. Please try again later.")
    import salescap
    if not salescap.open_for_sale(acc):
        raise ShopError("This product isn't on sale right now. Please check back soon.")
    if not prod.get("enabled", True):
        raise ShopError("This product isn't for sale right now.")
    email = str(buyer.get("email", "")).strip().lower()[:200]
    if not EMAIL_RE.match(email):
        raise ShopError("Enter your email: your access link is sent there.")
    name = str(buyer.get("name", "")).strip()[:80]
    phone = re.sub(r"\D", "", str(buyer.get("phone", "")))[-10:]
    if prod.get("ask_phone") and len(phone) != 10:
        raise ShopError("Enter your 10-digit mobile number.")
    if stock_left(prod) == 0:
        raise ShopError("Sold out.")
    kind, slot = prod.get("type", "file"), None
    if kind == "event":
        if prod["start"] + prod.get("minutes", 60) * 60 < time.time():
            raise ShopError("This event is over.")
        if seats_left(prod) == 0:
            raise ShopError("Sold out.")
    if kind == "booking":
        if not name:
            raise ShopError("Enter your name for the booking.")
        try:
            slot = int(buyer.get("slot"))
        except (TypeError, ValueError):
            slot = 0
        if slot not in slots(acc["id"], prod):
            raise ShopError("That time was just taken. Pick another slot.")
    q = quote(acc["id"], prod, buyer.get("amount"), buyer.get("coupon"), buyer.get("currency") or "INR", bool(buyer.get("bump")))
    usd = q["currency"] == "USD"
    inr = round(q["total"] * _fx()) if usd else q["total"]  # what the sale is worth in rupees
    own = bool(own_keys(owner))
    s = {"creator": inr, "fee": 0} if own else split(acc, inr)  # own account: the whole amount is the creator's
    receipt = "rs_" + secrets.token_hex(6)
    body = {"amount": q["total"] * 100, "currency": q["currency"], "receipt": receipt,
            "notes": {"kind": "shop", "account": acc["id"], "product": prod["id"], "via": "ReplyInbox"}}
    transfer = None
    if not usd and not own:  # Route transfers are in rupees: dollar payments are transferred once captured (transfer_payment)
        transfer = {"account": payout(owner)["account_id"], "amount": int(round(s["creator"] * 100)), "currency": "INR",
                    "notes": {"product": prod["title"][:60], "buyer": email[:60]}, "linked_account_notes": ["product"], "on_hold": 0}
    order, key_id, own = start_payment(owner, body, transfer)
    rec = {"id": order["id"], "own": own, "owner": owner["id"], "acc": acc["id"], "product": prod["id"], "title": prod["title"], "price": inr - q["bump"],
           "creator_gets": s["creator"], "fee": s["fee"], "email": email, "name": name, "phone": phone, "coupon": q["coupon"], "type": kind,
           "status": "created", "created": int(time.time()), "currency": q["currency"], "amount_minor": q["total"] * 100, "quote": q}
    if q["bump"]:
        rec["bump"] = {**bump_target(acc["id"], prod), "price": q["bump"]}
    if kind == "event":
        rec.update(when=prod["start"], minutes=prod.get("minutes", 60))
    if slot:
        rec.update(when=slot, minutes=prod["minutes"])
        store.redis("SET", f"s:slothold:{prod['id']}:{slot}", order["id"], "EX", 900)  # held 15 min while they pay
    store.set_json(f"s:shoporder:{order['id']}", rec)
    track_cart(acc["id"], order["id"])
    if own:
        store.redis("ZADD", PENDING, int(time.time()) + 120, order["id"])
    return {"key": key_id, "order_id": order["id"], "amount": q["total"] * 100, "currency": q["currency"],
            "name": prod["title"], "email": email, "phone": phone}


def transfer_payment(o, payment_id):
    """Sends the creator's share of a dollar payment (Route transfers are in rupees, so they happen after capture)."""
    key = f"s:shoporder:{o['id']}"
    if o.get("own"):  # paid into the creator's own Razorpay account: nothing to transfer
        return o
    try:
        acc = store.load_account(o["acc"]) or {"id": o["acc"]}
        owner = users.owner_of(acc)
        p = _rzp("GET", f"/v1/payments/{payment_id}")
        inr = p.get("base_amount") if p.get("base_currency", "INR") == "INR" and p.get("base_amount") else o["price"] * 100
        f = plans.platform_fee(acc, inr / 100, gateway_fee=(p.get("fee") or 0) / 100 if p.get("fee") else None)
        amount = int(round(max(0, f["creator_gets"]) * 100))
        _rzp("POST", f"/v1/payments/{payment_id}/transfers", {"transfers": [{
            "account": payout(owner)["account_id"], "amount": amount, "currency": "INR",
            "notes": {"course": o["title"][:60], "buyer": o["email"][:60]}, "on_hold": 0}]})
        o.update(transfer="done", price=int(inr // 100), creator_gets=f["creator_gets"], fee=f["total_fee"])
    except Exception as e:
        print(f"transfer for {o['id']} failed: {e}")
        o["transfer"] = "pending"
    store.set_json(key, o)
    return o


def track_cart(acc_id, order_id):
    """Every checkout is remembered for Leads → Abandoned carts (leads.py)."""
    key = store.account_key(acc_id, "carts")
    store.redis("LPUSH", key, order_id)
    store.redis("LTRIM", key, 0, 499)


SETTLED = "completed"


def transfer_status(o):
    """Where the creator's share of a paid order is: completed (in their bank), processing, on_hold or failed.
    Asks Razorpay at most every 30 minutes per order; a completed answer is kept on the order."""
    if o.get("own") and o.get("payment_id"):
        return "own"  # in the creator's own Razorpay account; Razorpay settles it to their bank
    if o.get("payout_status") == SETTLED or not o.get("payment_id") or str(o.get("id", "")).startswith("free_"):
        return o.get("payout_status") or (SETTLED if o.get("payment_id") else "")
    cache = f"s:trcache:{o['id']}"
    hit = store.redis("GET", cache)
    if hit:
        return hit
    status = "processing"
    try:
        items = (_rzp("GET", f"/v1/payments/{o['payment_id']}/transfers") or {}).get("items") or []
        t = items[0] if items else {}
        if t.get("status") in ("failed", "reversed"):
            status = "failed"
        elif t.get("settlement_status") == "settled" or t.get("recipient_settlement_id"):
            status = SETTLED
        elif t.get("on_hold") or t.get("settlement_status") == "on_hold":
            status = "on_hold"
    except ShopError:
        pass
    if status == SETTLED:
        o["payout_status"] = SETTLED
        store.set_json(f"s:shoporder:{o['id']}", o)
    store.redis("SET", cache, status, "EX", 1800)
    return status


def _sign(message, secret):
    return hmac.new(secret.encode(), message.encode() if isinstance(message, str) else message, hashlib.sha256).hexdigest()


def is_shop_order(order_id):
    return bool(order_id and store.get_json(f"s:shoporder:{order_id}"))


def verify_checkout(order_id, payment_id, signature):
    o = store.get_json(f"s:shoporder:{order_id}") or {}
    auth = _order_auth(o)  # the order's own keys sign its payments
    expected = _sign(f"{order_id}|{payment_id}", auth[1] if auth else _env("RAZORPAY_KEY_SECRET"))
    if not signature or not hmac.compare_digest(expected, str(signature)):
        raise ShopError("We couldn't confirm the payment. If money was taken, the download link reaches your email within minutes.")
    if o.get("own") and o.get("status") != "paid":
        _capture_if_needed(o, payment_id)
    o = fulfil(order_id, payment_id)
    if o.get("own"):
        store.redis("ZREM", PENDING, order_id)
    return o


def fulfil(order_id, payment_id, paid_amount=None):
    """Delivers a paid order once: download token, buyer email, the creator's sale. Returns the order."""
    key = f"s:shoporder:{order_id}"
    if not store.redis("SET", f"s:shoplock:{order_id}", "1", "NX", "EX", 60):
        time.sleep(0.5)
    o = store.get_json(key)
    if not o:
        raise ShopError("Unknown order.")
    if o["status"] == "paid":
        if o.get("transfer") == "pending":  # a dollar payment whose transfer failed before capture: try again
            transfer_payment(o, payment_id or o.get("payment_id", ""))
        return o
    if paid_amount is not None and int(paid_amount) != o.get("amount_minor", o["price"] * 100):
        raise ShopError("The amount paid doesn't match the price.")
    if o.get("type") == "course":  # a course purchase (see courses.py)
        import courses
        o.update(status="paid", payment_id=payment_id, paid_at=int(time.time()))
        store.set_json(key, o)
        if o.get("currency") == "USD":
            transfer_payment(o, payment_id)
        courses.enroll(o)
        sales = store.account_key(o["acc"], "shopsales")
        store.redis("LPUSH", sales, json.dumps({**{k: o[k] for k in ("id", "title", "creator_gets", "email", "paid_at")},
                                                "price": o.get("course_price", o["price"]), "name": o.get("name", ""), "type": "course",
                                                "phone": o.get("phone", ""), "currency": o.get("currency", "INR")}))
        store.redis("LTRIM", sales, 0, 499)
        b = o.get("bump")
        if b:  # the bump offer ticked at checkout
            try:
                if b["kind"] == "course":
                    courses.enroll({**o, "id": o["id"] + "_b", "course": b["id"], "price": b["price"], "course_price": b["price"],
                                    "coupon": None, "bump": None})
                else:
                    store.set_json(f"s:shoporder:{o['id']}_b", {
                        "id": o["id"] + "_b", "acc": o["acc"], "product": b["id"], "title": b["title"], "price": b["price"],
                        "creator_gets": split(store.load_account(o["acc"]) or {"id": o["acc"]}, b["price"])["creator"], "fee": 0,
                        "email": o["email"], "name": o.get("name", ""), "type": (get(o["acc"], b["id"]) or {}).get("type", "file"),
                        "status": "created", "created": int(time.time())})
                    fulfil(o["id"] + "_b", payment_id)
            except Exception as e:
                print(f"bump delivery failed for {o['id']}: {e}")
        return o
    token = secrets.token_urlsafe(16)
    prod = get(o["acc"], o["product"]) or {}
    until = time.time() + DL_DAYS * 86400
    if o.get("when"):  # events and bookings: the page stays open until a week after it happened
        until = max(until, o["when"] + 7 * 86400)
    store.set_json(f"s:dl:{token}", {"order": order_id, "acc": o["acc"], "product": o["product"], "n": 0, "title": o["title"],
                                     "type": o.get("type", "file"), "file_id": prod.get("file_id", ""), "link": prod.get("link", ""), "content": prod.get("content", ""),
                                     "when": o.get("when"), "minutes": o.get("minutes"), "join_url": prod.get("join_url", ""),
                                     "name": o.get("name", ""), "until": int(until)})
    if o.get("type") == "booking" and o.get("when"):
        store.redis("SADD", _booked_key(o["acc"], o["product"]), str(o["when"]))
    if o.get("when"):
        up = store.get_json("s:shopupcoming", [])
        up = [x for x in up if x["when"] > time.time() - 86400] + [{"order": order_id, "when": o["when"]}]
        store.set_json("s:shopupcoming", up[-2000:])
    o.update(status="paid", payment_id=payment_id, paid_at=int(time.time()), token=token)
    store.set_json(key, o)
    items = products(o["acc"])
    for p in items:
        if p["id"] == o["product"]:
            p["sales"] = int(p.get("sales") or 0) + 1
            p["revenue"] = int(p.get("revenue") or 0) + o["price"]
            for cp in p.get("coupons") or []:
                if o.get("coupon") and cp["code"] == o["coupon"]:
                    cp["used"] = int(cp.get("used") or 0) + 1
    store.set_json(_key(o["acc"]), items)
    sales = store.account_key(o["acc"], "shopsales")
    store.redis("LPUSH", sales, json.dumps({**{k: o[k] for k in ("id", "title", "price", "creator_gets", "email", "paid_at")},
                                            "name": o.get("name", ""), "type": o.get("type", "file"), "when": o.get("when"),
                                            "phone": o.get("phone", ""), "coupon": o.get("coupon"), "currency": o.get("currency", "INR"),
                                            "bump_of": o.get("bump_of")}))
    store.redis("LTRIM", sales, 0, 499)
    store.count(o["acc"], "sales")
    store.count(o["acc"], "revenue", o["price"])
    if not order_id.endswith("_b"):  # a bump add-on isn't a sale of its own for the monthly limit
        import salescap
        salescap.record(o["acc"])
    store.log_activity(o["acc"], "", "", o["title"], "sale", "ok", f"₹{o['price']} · digital product")
    acc = store.load_account(o["acc"]) or {}
    try:
        import push
        if (acc.get("notify") or {}).get("sale", True):
            push.notify(acc, f"New sale 💰 ₹{o['price']:,}", o["title"], "/app/products")
    except Exception:
        pass
    if o.get("currency") == "USD":
        transfer_payment(o, payment_id)
    send_download_email(o, acc)
    b = o.get("bump")
    if b:  # the add-on ticked at checkout: its own download link and email (already paid in the main transfer)
        try:
            store.set_json(f"s:shoporder:{o['id']}_b", {
                "id": o["id"] + "_b", "acc": o["acc"], "product": b["id"], "title": b["title"], "price": b["price"], "creator_gets": 0, "fee": 0,
                "email": o["email"], "name": o.get("name", ""), "phone": o.get("phone", ""), "type": (get(o["acc"], b["id"]) or {}).get("type", "file"),
                "status": "created", "created": int(time.time()), "bump_of": o["id"]})
            fulfil(o["id"] + "_b", payment_id)
        except Exception as e:
            print(f"bump delivery failed for {o['id']}: {e}")
    if o.get("type") == "booking":
        owner = users.owner_of(acc)
        if owner and owner.get("email"):
            _mail(owner["email"], f"New booking: {o.get('name') or o['email']} · {when_text(o['when'])}",
                  f"<p><b>{_esc(o.get('name') or '')}</b> ({_esc(o['email'])}) booked <b>{_esc(o['title'])}</b> for "
                  f"<b>{when_text(o['when'], o.get('minutes') or 0)}</b> and paid ₹{o['price']:,}.</p>"
                  f"<p>Reply to this email to reach them, or write to {_esc(o['email'])}.</p>", reply_to=o["email"])
    return o


def sales(acc_id, n=100):
    return [json.loads(x) for x in store.redis("LRANGE", store.account_key(acc_id, "shopsales"), 0, n - 1) or []]


# ---------- delivery ----------

def download(token):
    """The download record for a valid token, or None."""
    d = store.get_json(f"s:dl:{token}") if token and re.fullmatch(r"[A-Za-z0-9_-]{10,40}", token) else None
    if not d or d["until"] < time.time():
        return None
    return d


def count_download(token):
    d = download(token)
    if not d or d["n"] >= DL_MAX:
        return False
    d["n"] += 1
    store.set_json(f"s:dl:{token}", d)
    return True


def _site():
    return (_env("SITE_URL") or _env("PUBLIC_URL") or "https://replyinbox.in").rstrip("/")


def _mail(to, subject, html, reply_to=None):
    key = _env("RESEND_API_KEY")
    if not key:
        print(f"[dev] email to {to}: {subject}")
        return False
    brand = _env("BRAND_NAME", "ReplyInbox")
    rt = reply_to or _env("SUPPORT_EMAIL") or _env("CONTACT_EMAIL")
    body = (f"<div style=\"font-family:system-ui,sans-serif;max-width:480px;margin:auto;padding:24px;color:#111318\">{html}"
            f"<p style=\"color:#5E6068;font-size:12px;margin-top:22px\">Sent by {brand} on behalf of the creator.</p></div>")
    try:
        requests.post("https://api.resend.com/emails", timeout=15, headers={"Authorization": f"Bearer {key}"},
                      json={"from": _env("MAIL_FROM", f"{brand} <no-reply@replyinbox.in>"), "to": [to], "subject": subject,
                            "html": body, **({"reply_to": rt} if rt else {})})
        return True
    except requests.RequestException:
        return False


def _button(link, label):
    return (f"<p><a href=\"{link}\" style=\"display:inline-block;background:#2E3BFF;color:#fff;text-decoration:none;font-weight:800;"
            f"border-radius:999px;padding:12px 22px\">{label}</a></p>")


def send_download_email(o, acc):
    link = f"{_site()}/d/{o['token']}"
    by = f"@{acc.get('username')}" if acc.get("username") else "the creator"
    kind = o.get("type", "file")
    if kind in ("event", "booking"):
        what = "Your booking is confirmed ✅" if kind == "booking" else "You're in! 🎟"
        html = (f"<h2 style=\"margin:0 0 8px\">{what}</h2><p><b>{_esc(o['title'])}</b> with {by}</p>"
                f"<p style=\"font-size:18px;font-weight:800\">{when_text(o['when'], o.get('minutes') or 0)}</p>"
                + _button(link, "See details and join link") +
                f"<p style=\"color:#5E6068;font-size:13px\">We'll remind you on the day. Paid ₹{o['price']:,} · order {o['id']}.</p>")
        _mail(o["email"], f"{'Booked' if kind == 'booking' else 'Your ticket'}: {o['title']} · {when_text(o['when'])}", html,
              reply_to=None)
        return
    label = "Open your content" if kind == "locked" else "Download"
    html = (f"<h2 style=\"margin:0 0 8px\">{'Unlocked' if kind == 'locked' else 'Your download is ready'} 🎉</h2>"
            f"<p>Thanks for buying <b>{_esc(o['title'])}</b> from {by}.</p>" + _button(link, label) +
            f"<p style=\"color:#5E6068;font-size:13px\">The link works for {DL_DAYS} days. Paid ₹{o['price']:,} · order {o['id']}.</p>")
    _mail(o["email"], f"{'Unlocked' if kind == 'locked' else 'Your download'}: {o['title']}", html)


def send_reminders(now=None):
    """Events and bookings starting in the next 24 hours get one reminder email (run daily by the cron)."""
    now = now or time.time()
    up, keep, sent = store.get_json("s:shopupcoming", []), [], 0
    for x in up:
        if x["when"] < now:
            continue
        if x["when"] > now + 86400:
            keep.append(x)
            continue
        o = store.get_json(f"s:shoporder:{x['order']}")
        if o and o.get("status") == "paid" and not o.get("reminded"):
            link = f"{_site()}/d/{o['token']}"
            _mail(o["email"], f"Today: {o['title']} · {when_text(o['when'])}",
                  f"<h2 style=\"margin:0 0 8px\">Reminder ⏰</h2><p><b>{_esc(o['title'])}</b> is coming up:</p>"
                  f"<p style=\"font-size:18px;font-weight:800\">{when_text(o['when'], o.get('minutes') or 0)}</p>" + _button(link, "Join details"))
            o["reminded"] = int(now)
            store.set_json(f"s:shoporder:{x['order']}", o)
            sent += 1
    store.set_json("s:shopupcoming", keep)
    return sent


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
