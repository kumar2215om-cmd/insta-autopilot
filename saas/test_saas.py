"""Tests for the multi-account app, with Instagram mocked. Run: python3 -m unittest test_saas (in saas/)."""
import base64
import hashlib
import hmac
import io
import json
import re
import os
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

os.environ.update(IG_APP_ID="123", IG_APP_SECRET="shh", CRON_SECRET="cron", OWNER_PASSWORD="boss",
                  SECRET_KEY="test", FREE_MONTHLY_DMS="3", PLAN_LOCKS="off")
for k in ("UPSTASH_REDIS_REST_URL", "KV_REST_API_URL", "VERCEL"):
    os.environ.pop(k, None)

import ai_agent  # noqa: E402
import app as saas  # noqa: E402
import demo  # noqa: E402
import engine  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
import billing  # noqa: E402
import youtube  # noqa: E402
import funnel  # noqa: E402


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status
        self.ok = status < 400
        self.text = json.dumps(data)
        self.content = self.text.encode()

    def json(self):
        return self.data

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.text)


def test_saas_resp(body, status):
    return Resp(body, status)


class FakeInstagram:
    """Records every call; answers like the Instagram API."""

    def __init__(self):
        self.calls, self.follows, self.fail_dm, self.dead, self.comments = [], True, False, False, []
        self.me = {"id": "asid9", "user_id": "1789", "username": "creator", "name": "C", "profile_picture_url": "", "followers_count": 500}
        self.media = [
            {"id": "777", "caption": "Naya reel! Comment GUIDE and I'll DM you", "timestamp": "2999-01-01T00:00:00+0000",
             "media_product_type": "REELS", "comments_count": 30, "thumbnail_url": "t.jpg"},
            {"id": "555", "caption": "Old reel. Comment OLD", "timestamp": "2020-01-01T00:00:00+0000",
             "media_product_type": "REELS", "comments_count": 50},
        ]

    def get(self, url, params=None, timeout=None, **kw):
        self.calls.append(("GET", url, params))
        if url.endswith("/access_token"):
            return Resp({"access_token": "LONG", "expires_in": 5184000})
        if url.endswith("/me"):
            if getattr(self, "me_full_fails", False) and "followers_count" in (params or {}).get("fields", ""):
                return Resp({"error": {"message": "Unsupported request - method type: get", "type": "IGApiException", "code": 100}}, 400)
            return Resp(self.me)
        if url.endswith("/refresh_access_token"):
            return Resp({"access_token": "NEWER"})
        fields = (params or {}).get("fields", "")
        if url.endswith("/comments"):
            return Resp({"data": self.comments})
        if url.endswith("/me/media"):
            return Resp({"data": self.media})
        if url.endswith("/insights"):
            return Resp({"data": [{"name": "views", "values": [{"value": 2000}]}, {"name": "saved", "values": [{"value": 7}]}]})
        if "caption" in fields:
            mid = url.rsplit("/", 1)[1]
            return Resp(next(m for m in self.media if m["id"] == mid))
        if "is_user_follow_business" in fields:
            return Resp({"username": "fan", "is_user_follow_business": self.follows})
        return Resp({"username": "fan"})

    def post(self, url, params=None, json=None, data=None, timeout=None, **kw):
        self.calls.append(("POST", url, json or data))
        if self.dead and "graph.instagram.com" in url:
            return Resp({"error": {"code": 190, "message": "Session invalidated"}}, 400)
        if url.endswith("/oauth/access_token"):
            return Resp({"access_token": "SHORT", "user_id": 1789, "permissions": []})
        if url.endswith("/media_publish"):
            return Resp({"id": "18000001"})
        if url.endswith("/messages") and self.fail_dm:
            return Resp({"error": {"code": 10, "error_subcode": getattr(self, "fail_sub", 2534001)}}, 400)
        return Resp({"success": True, "id": "x"})

    def messages(self):
        return [c[2] for c in self.calls if c[1].endswith("/messages")]

    def replies(self):
        return [c[2] for c in self.calls if c[1].endswith("/replies")]


def signed(body):
    raw = json.dumps(body).encode()
    return raw, {"X-Hub-Signature-256": "sha256=" + hmac.new(b"shh", raw, hashlib.sha256).hexdigest(),
                 "Content-Type": "application/json"}


class FakeClaude:
    """Stands in for the Anthropic client: returns the queued answers and records each request."""

    def __init__(self):
        self.requests, self.answers = [], []
        self.beta = self
        self.messages = self

    def create(self, **kw):
        self.requests.append(kw)
        answer = self.answers.pop(0) if self.answers else {"reply": "Hi!", "needs_human": False, "reason": "", "suggested_reply": ""}
        if answer == "refusal":
            return mock.Mock(stop_reason="refusal", content=[])
        return mock.Mock(stop_reason="end_turn", content=[mock.Mock(type="text", text=json.dumps(answer))])


class FakeGoogle:
    """Google OAuth + YouTube Data API, enough for the YouTube scheduler."""

    def __init__(self):
        self.calls, self.fail = [], {}
        self.public = set()

    def post(self, url, data=None, **kw):
        self.calls.append(("POST", url, data))
        if url.endswith("/token"):
            if data.get("grant_type") == "authorization_code":
                return Resp({"access_token": "ya29.A", "refresh_token": "1//R", "expires_in": 3599,
                             "scope": youtube.SCOPES})
            return Resp({"access_token": "ya29.B", "expires_in": 3599})
        return Resp({})

    def request(self, method, url, params=None, json=None, **kw):
        self.calls.append((method, url, params, json))
        if url in self.fail:
            return Resp({"error": {"message": "nope", "errors": [{"reason": self.fail[url]}]}}, 403)
        if url.endswith("/channels"):
            return Resp({"items": [{"id": "UC1", "snippet": {"title": "Om Tech", "thumbnails": {"default": {"url": "p.jpg"}}}}]})
        if url.endswith("/videos") and method == "GET":
            return Resp({"items": [{"id": i, "status": {"privacyStatus": "public" if i in self.public else "private"}}
                                   for i in params["id"].split(",")]})
        if method == "DELETE":
            return Resp({}, 204)
        return Resp({"id": (json or {}).get("id", "")})


def dm(text, sender="88", mid=""):
    return {"entry": [{"id": "1789", "messaging": [{"sender": {"id": sender}, "message": {"text": text, "mid": mid or text}}]}]}


def comment(text, cid="c1", media="555", who="fan"):
    return {"entry": [{"id": "1789", "changes": [{"field": "comments", "value": {
        "id": cid, "text": text, "from": {"id": "77", "username": who}, "media": {"id": media}}}]}]}


class SaasTest(unittest.TestCase):
    def setUp(self):
        store._memory.data.clear()
        store._memory.expiry.clear()
        self.ig = FakeInstagram()
        patches = [mock.patch.object(m.requests, n, getattr(self.ig, n if n != "delete" else "post"))
                   for m in (saas, engine) for n in ("get", "post")]
        patches.append(mock.patch.object(saas.requests, "delete", lambda *a, **k: Resp({})))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # webhooks run in a thread locally; in tests (as on Vercel) they finish before the response, so checks don't race
        p = mock.patch.object(saas, "run_task", lambda fn, *args: fn(*args))
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(users, "TRIAL_DAYS", 0)  # most tests check the Free plan; test_creator_trial turns it on
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"FREE_FOOTER": "off"})  # DM texts compared exactly; test_free_footer turns it on
        p.start()
        self.addCleanup(p.stop)
        self.c = saas.app.test_client()
        self.codes = {}
        p = mock.patch.object(users, "deliver", lambda email, code: self.codes.__setitem__(email, code))
        p.start()
        self.addCleanup(p.stop)

    def signin(self, client=None, email="om@example.com"):
        """Signs in to ReplyInbox with an email code; returns where it sends you next."""
        c = client or self.c
        self.assertEqual(c.post("/auth/email/start", json={"email": email}).status_code, 200)
        r = c.post("/auth/email/verify", json={"email": email, "code": self.codes[email]})
        self.assertEqual(r.status_code, 200)
        return r.get_json()["next"]

    def connect_ig(self, client=None):
        c = client or self.c
        r = c.get("/login")
        state = parse_qs(urlparse(r.location).query)["state"][0]
        return c.get(f"/auth/callback?code=abc&state={state}")

    def login(self, client=None, email="om@example.com"):
        c = client or self.c
        with c.session_transaction() as sess:
            signed_in = bool(sess.get("user"))
        if not signed_in:
            self.signin(c, email)
        r = self.connect_ig(c)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.location.endswith("/app"))

    def put_rule(self, key, **rule):
        body = {"enabled": True, "keywords": ["PROMPTS"], "comment_reply": "Check your DM 📩",
                "require_follow": True, "dm": "Here you go https://x.com", **rule}
        return self.c.put(f"/api/rules/{key}", json=body)

    def hook(self, body):
        raw, headers = signed(body)
        return self.c.post("/webhook", data=raw, headers=headers)

    def test_login_saves_account_and_subscribes(self):
        self.assertTrue(self.c.get("/login").location.endswith("/signin"))  # sign in to ReplyInbox first
        self.assertTrue(self.signin().endswith("/connect"))  # then Instagram is required before the dashboard
        self.assertTrue(self.c.get("/app").location.endswith("/connect"))
        r = self.c.get("/login")
        q = parse_qs(urlparse(r.location).query)
        self.assertIn("instagram_business_manage_messages", q["scope"][0])
        self.assertEqual(q["redirect_uri"][0], "http://localhost/auth/callback")
        self.login()
        acc = store.load_account("1789")
        self.assertEqual((acc["username"], acc["token"], acc["asid"]), ("creator", "LONG", "asid9"))
        self.assertTrue(any(c[1].endswith("/me/subscribed_apps") for c in self.ig.calls))
        me = self.c.get("/api/me").get_json()
        self.assertNotIn("token", me["account"])

    def test_login_rejects_bad_state(self):
        self.signin()
        self.c.get("/login")
        r = self.c.get("/auth/callback?code=abc&state=wrong")
        self.assertIn("/connect?error=", r.location)
        self.assertIsNone(store.load_account("1789"))

    def test_connect_when_full_profile_is_refused(self):
        """Instagram answers "Unsupported request" (code 100) to the full profile: the basic fields still connect it."""
        self.signin()
        self.ig.me_full_fails = True
        r = self.connect_ig()
        self.assertNotIn("connect", r.location)
        self.assertEqual(funnel.stats()[0].get("connected"), 1)
        self.assertEqual(funnel.stats()[0]["failed"], 0)

    def test_connect_funnel(self):
        """Each step after Connect is counted for /owner; the first account isn't asked for the password again."""
        self.signin()
        first = parse_qs(urlparse(self.c.get("/login").location).query)
        self.assertNotIn("force_reauth", first)
        self.c.get("/auth/callback?error=access_denied&error_reason=user_denied")
        r = self.c.get("/connect?why=personal&error=x").get_data(as_text=True)
        self.assertIn("Switch to Creator in 30 seconds", r)
        self.assertRegex(r, r'<details class="switch" open>')
        self.c.get("/login")
        self.assertEqual(self.c.get("/auth/callback?code=abc&state=wrong").status_code, 302)
        self.login()
        self.assertIn("force_reauth", parse_qs(urlparse(self.c.get("/login").location).query))  # adding another
        counts, people, fails = funnel.stats()
        self.assertEqual(people["clicked"], 1)  # one login, four taps
        self.assertEqual({k: counts[k] for k in ("clicked", "cancelled", "expired", "connected")},
                         {"clicked": 4, "cancelled": 1, "expired": 1, "connected": 1})
        self.assertEqual(fails[-1]["detail"], "access_denied · user_denied")
        self.assertEqual(fails[-1]["email"], "om@example.com")
        page = self.c.get("/owner", headers={"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}).get_data(as_text=True)
        self.assertIn("Instagram connect", page)
        self.assertIn("user_denied", page)

    def test_owner_page_batches_database_reads(self):
        """/owner reads every account and login in a few batched calls, not one call per record."""
        for i in range(12):
            u = users.create(f"p{i}@x.co")
            if i < 5:
                users.claim(u, {"id": str(5000 + i), "username": f"p{i}", "token": "t", "created": i})
        trips = []
        real = store._send
        with mock.patch.object(store, "_send", lambda c: trips.append(c[0]) or real(c)):
            page = self.c.get("/owner", headers={"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()})
        self.assertEqual(page.status_code, 200)
        self.assertIn("p11@x.co", page.get_data(as_text=True))
        self.assertLess(len(trips), 15, trips)

    def test_connect_finishes_when_instagram_returns_signed_out(self):
        """Phones often come back from Instagram in another browser: sign in again there and the connect finishes,
        but only for the login that started it."""
        self.signin()
        state = parse_qs(urlparse(self.c.get("/login").location).query)["state"][0]
        other = saas.app.test_client()  # the Instagram app's own browser: no ReplyInbox cookie
        r = other.get(f"/auth/callback?code=abc&state={state}")
        self.assertIn("/signin", r.location)
        self.assertIn("One last step", other.get(r.location).get_data(as_text=True))
        self.assertIsNone(store.load_account("1789"))
        nxt = self.signin(other)  # same email: the same login
        self.assertTrue(nxt.endswith("/auth/finish"), nxt)
        r = other.get("/auth/finish")
        self.assertTrue(r.location.endswith("/app"), r.location)
        self.assertEqual(users.owner_of(store.load_account("1789"))["email"], "om@example.com")
        counts, people, _ = funnel.stats()
        self.assertEqual((counts["signed_out"], counts["connected"]), (1, 1))

    def test_connect_state_cannot_attach_to_another_login(self):
        self.signin(email="attacker@example.com")
        state = parse_qs(urlparse(self.c.get("/login").location).query)["state"][0]
        victim = saas.app.test_client()
        victim.get(f"/auth/callback?code=abc&state={state}")
        self.signin(victim, email="victim@example.com")
        r = victim.get("/auth/finish")
        self.assertIn("/connect?error=", r.location)
        self.assertIsNone(store.load_account("1789"))
        # signed in elsewhere as someone else: also refused
        self.signin(email="victim@example.com")
        self.assertIn("/connect?error=", self.c.get(f"/auth/callback?code=abc&state={state}").location)
        # forged or old states are refused too
        body = state.rsplit(".", 1)[0]
        self.assertEqual(saas.state_owner(body + ".0000"), "")
        uid, ts, nonce = body.split(".")
        old = f"{uid}.{int(ts) - 7200}.{nonce}"
        self.assertEqual(saas.state_owner(f"{old}.{saas._state_sig(old)}"), "")
        self.assertEqual(saas.state_owner(state), uid)
        self.assertIsNone(store.load_account("1789"))

    def test_connect_help_and_stuck_email(self):
        """Tapped Connect but never finished: the Connect page shows the login fixes, and one "stuck" email goes out."""
        import onboarding
        self.signin(email="slow@example.com")
        page = self.c.get("/connect").get_data(as_text=True)
        self.assertIn("Quick check before Instagram", page)  # account type first, then the button
        self.assertNotIn('href="/login"', page)
        self.assertIn("Account type and tools", self.c.get("/connect?pre=personal").get_data(as_text=True))
        self.assertIn("Professional dashboard", self.c.get("/connect?pre=unsure").get_data(as_text=True))
        page = self.c.get("/connect?pre=switched").get_data(as_text=True)
        self.assertIn("Keep your Instagram password handy", page)
        self.assertIn('href="/login"', page)
        self.assertNotIn("Stuck at Instagram", page)
        ig = self.c.get("/connect?pre=pro", headers={"User-Agent": "Mozilla/5.0 (iPhone) Instagram 300.0"}).get_data(as_text=True)
        self.assertIn("inside Instagram's browser", ig)
        self.assertIn("Open in Safari", ig)
        import funnel
        self.assertEqual((funnel.people("said_pro") >= {users.by_email("slow@example.com")["id"]}, len(funnel.people("said_personal"))), (True, 1))
        self.c.get("/login")  # off to Instagram, never comes back
        page = self.c.get("/connect").get_data(as_text=True)
        self.assertIn("Stuck at Instagram's login?", page)
        self.assertIn("Try again: Connect Instagram", page)
        user = users.by_email("slow@example.com")
        sent = []
        with mock.patch.object(onboarding, "send", lambda u, k: sent.append((u["email"], k)) or True):
            onboarding.run(now=time.time() + 3600)  # too soon: they may still finish
            self.assertNotIn(("slow@example.com", "stuck"), sent)
            user["onb"] = {"sent": ["welcome"], "at": 0}
            users.save(user)
            onboarding.run(now=time.time() + 4 * 3600)
            self.assertIn(("slow@example.com", "stuck"), sent)
        subject, html_body, text = onboarding.render(user, "stuck")
        self.assertIn("Stuck at Instagram", subject)
        self.assertIn("Accounts Centre", text)
        # recorded once; the day sequence carries on as before
        user = users.get(user["id"])
        user["onb"] = {"sent": ["welcome", "stuck"], "at": 0}
        users.save(user)
        self.assertFalse(onboarding.stuck_due(users.get(user["id"]), set(), now=time.time() + 5 * 3600))
        self.assertEqual(onboarding.due_step(users.get(user["id"]), now=time.time() + 1.5 * 86400), "day1")
        self.assertEqual(onboarding.stats()[0]["stuck"], 1)
        # people who tapped Connect before the time was saved still get it
        old = users.create("old@example.com")
        self.assertTrue(onboarding.stuck_due(old, {old["id"]}))
        self.assertFalse(onboarding.stuck_due(old, set()))

    def test_invite_only(self):
        with mock.patch.object(saas, "SIGNUPS", "invite"), mock.patch.object(saas, "INVITE_CODES", {"BETA"}):
            self.assertEqual(self.c.post("/auth/email/start", json={"email": "a@b.co", "invite": "nope"}).status_code, 403)
            self.assertEqual(self.c.post("/auth/email/start", json={"email": "a@b.co", "invite": "beta"}).status_code, 200)
            self.c.post("/auth/email/verify", json={"email": "a@b.co", "code": self.codes["a@b.co"]})
            self.assertIn("instagram.com/oauth", self.c.get("/login").location)

    def test_user_login_email_code(self):
        self.assertEqual(self.c.post("/auth/email/start", json={"email": "not-an-email"}).status_code, 400)
        self.assertEqual(self.c.post("/auth/email/start", data="email=a@b.co").status_code, 415)  # JSON only (no cross-site forms)
        self.c.post("/auth/email/start", json={"email": "Om@Example.com "})
        code = self.codes["om@example.com"]
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(4):
            self.assertIn("isn't right", self.c.post("/auth/email/verify", json={"email": "om@example.com", "code": wrong}).get_json()["error"])
        self.assertIn("Too many", self.c.post("/auth/email/verify", json={"email": "om@example.com", "code": wrong}).get_json()["error"])
        self.assertIn("expired", self.c.post("/auth/email/verify", json={"email": "om@example.com", "code": code}).get_json()["error"])
        for _ in range(4):
            self.c.post("/auth/email/start", json={"email": "om@example.com"})
        self.assertIn("Too many codes", self.c.post("/auth/email/start", json={"email": "om@example.com"}).get_json()["error"])
        # a code works once; the same email always reaches the same user
        self.assertTrue(self.signin(email="two@example.com").endswith("/connect"))
        uid = users.by_email("two@example.com")["id"]
        self.c.post("/logout")
        self.signin(email="two@example.com")
        with self.c.session_transaction() as sess:
            self.assertEqual(sess["user"], uid)
        self.assertNotIn("two@example.com", [k for k in self.codes if store.redis("GET", f"s:ecode:{k}")])

    def test_user_login_google(self):
        self.assertIn("isn", self.c.get("/auth/google", follow_redirects=True).get_data(as_text=True))  # not set up
        self.signin(email="om@example.com")  # an email user first
        uid = users.by_email("om@example.com")["id"]
        self.c.post("/logout")
        with mock.patch.dict(os.environ, GOOGLE_CLIENT_ID="gid", GOOGLE_CLIENT_SECRET="gs"), \
             mock.patch.object(users, "google_finish", lambda code, uri: {"sub": "g1", "email": "Om@example.com",
                                                                          "email_verified": True, "name": "Om", "picture": "p.jpg"}):
            r = self.c.get("/auth/google")
            q = parse_qs(urlparse(r.location).query)
            self.assertEqual((q["scope"][0], q["redirect_uri"][0]), ("openid email profile", "http://localhost/auth/google/callback"))
            self.assertIn("expired", self.c.get("/auth/google/callback?code=x&state=bad", follow_redirects=True).get_data(as_text=True))
            r = self.c.get("/auth/google")
            r = self.c.get(f"/auth/google/callback?code=x&state={parse_qs(urlparse(r.location).query)['state'][0]}")
            self.assertTrue(r.location.endswith("/connect"))
        user = users.get(uid)  # same email → same user, now linked to Google
        self.assertEqual((user["google"], user["name"]), ("g1", "Om"))
        self.assertIn("om@example.com", self.c.get("/connect").get_data(as_text=True))

    def test_accounts_belong_to_their_user(self):
        self.login()  # om@example.com connects @creator (1789)
        other = saas.app.test_client()
        self.signin(other, "mallory@example.com")
        with other.session_transaction() as sess:
            sess["uid"] = "1789"  # pretends to be on @creator
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertTrue(other.get("/app").location.endswith("/connect"))
        self.assertEqual(other.post("/api/switch", json={"id": "1789"}).status_code, 403)
        r = self.connect_ig(other)  # can't take over an account another login owns
        self.assertIn("another", urlparse(r.location).query.replace("+", " "))
        self.assertEqual(store.load_account("1789")["owner"], users.by_email("om@example.com")["id"])

    def test_plan_limits_and_plan_follows_the_user(self):
        self.login()
        user = users.by_email("om@example.com")
        self.ig.me = {"id": "asid3", "user_id": "3003", "username": "second.page", "name": "S", "profile_picture_url": "", "followers_count": 5}
        with mock.patch.object(users.plans, "LOCKS_ON", True):
            r = self.connect_ig()  # Free plan: 1 account
            self.assertIn("allows 1 Instagram account", urlparse(r.location).query.replace("+", " "))
            self.assertIsNone(store.load_account("3003"))
            self.assertIn("1 of 1 account", self.c.get("/connect").get_data(as_text=True))
            users.set_plan(users.get(user["id"]), "pro")  # Pro: 3 accounts
            self.assertTrue(self.connect_ig().location.endswith("/app"))
        self.assertEqual([plans_of["plan"] for plans_of in users.accounts(users.get(user["id"]))], ["pro", "pro"])
        # the owner page sets the plan on the login: every account follows
        h = {"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}
        self.c.post("/owner/plan", json={"id": "1789", "plan": "creator"}, headers=h)
        self.assertEqual({store.load_account(i)["plan"] for i in ("1789", "3003")}, {"creator"})
        page = self.c.get("/owner", headers=h).get_data(as_text=True)
        self.assertIn("om@example.com", page)
        # one login with two Instagram accounts: one row group, one plan picker, counted once
        self.assertEqual(page.count("<select data-p"), 1)
        self.assertEqual(page.count("<b>om@example.com</b>"), 1)
        self.assertIn("Logins <span class=\"hl\">1</span>", page)
        self.assertIn("2 Instagram accounts", page)
        self.assertIn("Creator 1", page)
        self.assertIn(f"MRR ₹{saas.plans.PLANS['creator']['price']}", page)
        # the owner can remove an account: it leaves the login and its data is gone; the demo never shows up
        self.c.application.test_client().get("/demo")
        self.assertNotIn("demo.creator", self.c.get("/owner", headers=h).get_data(as_text=True))
        self.assertEqual(self.c.post("/owner/remove", json={"id": "3003"}).status_code, 401)
        self.assertEqual(self.c.post("/owner/remove", headers=h, json={"id": "nope"}).status_code, 400)
        self.assertTrue(self.c.post("/owner/remove", headers=h, json={"id": "3003"}).get_json()["ok"])
        self.assertIsNone(store.load_account("3003"))
        self.assertEqual(users.get(user["id"])["accounts"], ["1789"])
        # removing the last account sends you to connect one again
        self.assertEqual(self.c.post("/api/disconnect", json={}).get_json()["next"], "/connect")
        self.assertEqual(users.get(user["id"])["accounts"], [])
        self.assertTrue(self.c.get("/app").location.endswith("/connect"))

    def test_accounts_from_before_logins_are_claimed(self):
        store.save_account({"id": "1789", "username": "creator", "token": "OLD", "plan": "pro", "created": 1})
        self.login()  # signs in, logs in with Instagram as the same account
        acc, user = store.load_account("1789"), users.by_email("om@example.com")
        self.assertEqual((acc["owner"], acc["token"], user["plan"], acc["plan"]), (user["id"], "LONG", "pro", "pro"))

    def test_billing_with_razorpay(self):
        self.login()
        uid = users.by_email("om@example.com")["id"]
        self.assertFalse(self.c.get("/api/billing").get_json()["ready"])
        self.assertIn("launching soon", self.c.get("/").get_data(as_text=True))
        self.assertEqual(self.c.post("/api/billing/order", json={"plan": "creator", "period": "month"}).status_code, 400)
        orders = []

        def rzp(url, auth=None, json=None, timeout=None, **kw):
            orders.append((url, auth, json))
            return Resp({"id": f"order_{len(orders)}", "amount": json["amount"]})
        self.enterContext(mock.patch.dict(os.environ, RAZORPAY_KEY_ID="rzp_test_k", RAZORPAY_KEY_SECRET="sek", RAZORPAY_WEBHOOK_SECRET="wh"))
        self.enterContext(mock.patch.object(billing.requests, "post", rzp))
        self.assertIn("Get Creator", self.c.get("/").get_data(as_text=True))
        self.assertIn("/app/billing", self.c.get("/signin?next=/app/billing").location)  # already signed in → straight to billing
        st = self.c.get("/api/billing").get_json()
        self.assertEqual((st["plan"], st["ready"], st["test"], st["quotes"]["creator"]["year"]["amount"]), ("free", True, True, 1999))
        # the price comes from the server, whatever the browser sends
        o = self.c.post("/api/billing/order", json={"plan": "creator", "period": "month", "amount": 1}).get_json()
        self.assertEqual((o["amount"], o["key"], orders[0][2]["amount"], orders[0][2]["notes"]["user"]), (19900, "rzp_test_k", 19900, uid))
        self.assertEqual(self.c.post("/api/billing/order", json={"plan": "free", "period": "month"}).status_code, 400)
        sign = lambda oid, pid: hmac.new(b"sek", f"{oid}|{pid}".encode(), hashlib.sha256).hexdigest()
        bad = self.c.post("/api/billing/verify", json={"order_id": o["order_id"], "payment_id": "pay_1", "signature": "nope"})
        self.assertEqual(bad.status_code, 400)
        r = self.c.post("/api/billing/verify", json={"order_id": o["order_id"], "payment_id": "pay_1", "signature": sign(o["order_id"], "pay_1")}).get_json()
        self.assertEqual(r["plan"], "creator")
        self.assertAlmostEqual(r["until"], time.time() + 30 * 86400, delta=60)
        self.assertEqual(store.load_account("1789")["plan"], "creator")  # every account under the login follows
        self.assertEqual(self.c.get("/api/me").get_json()["account"]["pro"], True)
        # paying twice for the same order changes nothing
        again = self.c.post("/api/billing/verify", json={"order_id": o["order_id"], "payment_id": "pay_1", "signature": sign(o["order_id"], "pay_1")}).get_json()
        self.assertEqual(again["until"], r["until"])
        self.assertEqual(len(users.get(uid)["payments"]), 1)
        # upgrading to Pro turns ~30 Creator days (₹199) into ~10 Pro days (₹599), on top of the new month
        q = self.c.get("/api/billing").get_json()["quotes"]["pro"]["month"]
        self.assertAlmostEqual(q["credit_days"], 30 * 199 / 599, delta=0.2)
        # the webhook activates too (when the browser closed early); bad signatures are refused
        o2 = self.c.post("/api/billing/order", json={"plan": "pro", "period": "year"}).get_json()
        body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {
            "id": "pay_2", "order_id": o2["order_id"], "status": "captured", "amount": 599900}}}}).encode()
        self.assertEqual(self.c.post("/billing/webhook", data=body, headers={"X-Razorpay-Signature": "x"}).status_code, 400)
        wsig = hmac.new(b"wh", body, hashlib.sha256).hexdigest()
        self.assertEqual(self.c.post("/billing/webhook", data=body, headers={"X-Razorpay-Signature": wsig}).status_code, 200)
        u = users.get(uid)
        self.assertEqual(u["plan"], "pro")
        self.assertGreater(u["plan_until"], time.time() + 365 * 86400)  # a year plus the Creator credit
        rid = u["payments"][0]["id"]
        self.assertIn("₹5,999", self.c.get(f"/app/billing/receipt/{rid}").get_data(as_text=True))
        self.assertEqual(self.c.get("/app/billing/receipt/order_999").status_code, 404)
        h = {"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}
        self.assertIn("pay_2", self.c.get("/owner", headers=h).get_data(as_text=True))
        # a period that ran out falls back to Free, with a banner
        u["plan_until"] = int(time.time()) - 10
        users.save(u)
        users.sync_plan(u)
        self.assertEqual(billing.plans.plan_of(store.load_account("1789")), "free")
        self.assertEqual(self.c.get("/api/me").get_json()["billing"]["kind"], "expired")
        u["plan_until"] = int(time.time()) + 2 * 86400
        users.save(u)
        self.assertEqual(self.c.get("/api/me").get_json()["billing"]["kind"], "soon")
        # team members can't see or pay
        acc = store.load_account("1789")
        acc["team"] = [{"id": "m1", "name": "Ed", "role": "manager", "invited": 1, "joined": 1}]
        store.save_account(acc)
        ed = saas.app.test_client()
        with ed.session_transaction() as sess:
            sess.update(uid="1789", member="m1")
        self.assertEqual(ed.get("/api/billing").status_code, 403)
        self.assertEqual(ed.post("/api/billing/order", json={"plan": "pro", "period": "month"}).status_code, 403)

    def test_reviewer_login_and_billing_without_instagram(self):
        self.assertNotIn("Sign in with a password", self.c.get("/signin").get_data(as_text=True))
        self.assertEqual(self.c.post("/auth/password", json={"email": "r@x.co", "password": "p"}).status_code, 400)
        self.enterContext(mock.patch.dict(os.environ, REVIEW_EMAIL="Review@x.co", REVIEW_PASSWORD="s3cret-pass"))
        self.assertIn("Sign in with a password", self.c.get("/signin").get_data(as_text=True))
        self.assertIn("don't match", self.c.post("/auth/password", json={"email": "review@x.co", "password": "wrong"}).get_json()["error"])
        r = self.c.post("/auth/password", json={"email": "review@x.co", "password": "s3cret-pass"}).get_json()
        self.assertEqual(r["next"], "/app/billing")  # straight to the plans, even without Instagram
        page = self.c.get("/app/billing")
        self.assertEqual(page.status_code, 200)
        self.assertIn("connect your Instagram account", page.get_data(as_text=True))
        self.assertEqual(self.c.get("/api/billing").get_json()["plan"], "free")  # billing API works without an account
        self.assertTrue(self.c.get("/app").location.endswith("/connect"))  # the rest still needs Instagram
        self.assertEqual(self.c.get("/api/me").status_code, 401)
        for _ in range(9):
            self.c.post("/auth/password", json={"email": "x@x.co", "password": "x"})
        self.assertIn("Too many", self.c.post("/auth/password", json={"email": "review@x.co", "password": "s3cret-pass"}).get_json()["error"])

    def test_api_needs_login_and_json(self):
        self.assertEqual(self.c.get("/api/rules").status_code, 401)
        self.login()
        self.assertEqual(self.c.put("/api/rules/555", data="enabled=1").status_code, 415)
        self.assertEqual(self.put_rule("555", dm="").status_code, 400)  # on without a final DM
        self.assertEqual(self.put_rule("../x").status_code, 404)
        self.assertEqual(self.put_rule("abc").status_code, 400)
        self.assertEqual(self.put_rule("555").status_code, 200)

    def test_comment_flow_with_follow_gate(self):
        self.login()
        self.put_rule("555")
        self.assertEqual(self.hook(comment("promts pls")).status_code, 200)  # one typo still matches
        first = self.ig.messages()[0]
        self.assertEqual(first["recipient"], {"comment_id": "c1"})
        self.assertEqual(first["message"]["attachment"]["payload"]["buttons"][0]["payload"], "GET|555|555")
        self.assertEqual(self.ig.replies(), [{"message": "@fan Check your DM 📩"}])
        # the same comment again (Instagram retries webhooks): handled once
        self.hook(comment("promts pls"))
        self.assertEqual(len(self.ig.messages()), 1)

        # tap → not following → follow prompt; follow → "I followed" → link
        self.ig.follows = False
        tap = {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "77"}, "postback": {"payload": "GET|555"}}]}]}
        self.hook(tap)
        prompt = self.ig.messages()[-1]["message"]["attachment"]["payload"]
        self.assertIn("Follow me first", prompt["text"])
        self.assertEqual(prompt["buttons"][0]["url"], "https://www.instagram.com/creator/")
        self.ig.follows = True
        tap["entry"][0]["messaging"][0]["postback"]["payload"] = "FOLLOWED|555"
        self.hook(tap)
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Here you go https://x.com"})
        totals = self.c.get("/api/me").get_json()["totals"]
        self.assertEqual((totals["links_sent"], totals["gate_follows"], totals["comment_replies"]), (1, 1, 1))

    def test_other_reels_and_unknown_accounts_are_ignored(self):
        self.login()
        self.put_rule("555")
        self.hook(comment("PROMPTS", media="999"))  # reel without a rule, no fallback
        body = comment("PROMPTS", cid="c2")
        body["entry"][0]["id"] = "4242"  # not connected
        self.hook(body)
        self.assertEqual(self.ig.messages(), [])

    def test_keyword_rule_answers_dms_and_any_reel(self):
        self.login()
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="")
        self.hook(comment("guide please", media="999"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Here you go https://x.com"})
        self.assertEqual(self.ig.replies(), [])  # empty reply text = no public reply
        dm = {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "88"}, "message": {"text": "GUIDE"}}]}]}
        self.hook(dm)
        self.assertEqual(self.ig.messages()[-1]["recipient"], {"id": "88"})

    def test_bad_signature_rejected(self):
        raw, headers = signed(comment("PROMPTS"))
        headers["X-Hub-Signature-256"] = "sha256=00"
        self.assertEqual(self.c.post("/webhook", data=raw, headers=headers).status_code, 403)

    def test_monthly_limit_and_pause(self):
        self.login()
        self.put_rule("555", require_follow=False)
        for i in range(4):
            self.hook(comment("PROMPTS", cid=f"c{i}"))
        self.assertEqual(len(self.ig.messages()), 3)  # FREE_MONTHLY_DMS=3
        self.assertEqual(len(self.ig.replies()), 4)  # the public reply still goes out
        self.c.post("/api/pause", json={"paused": True})
        self.hook(comment("PROMPTS", cid="c9"))
        self.assertEqual(len(self.ig.replies()), 4)

    def test_creator_trial(self):
        """A Free login gets 7 days of Creator when it connects its first account, once; the dashboard shows the days left."""
        self.enterContext(mock.patch.object(users, "TRIAL_DAYS", 7))
        self.login()
        u = users.by_email("om@example.com")
        self.assertTrue(u["trial_used"])
        self.assertEqual(saas.plans.plan_of(store.load_account("1789")), "creator")
        self.assertEqual(users.current_plan(u), "creator")
        self.assertEqual(self.c.get("/api/me").get_json()["trial_days"], 7)
        # it ends by itself and never starts again
        u["trial_until"] = int(time.time()) - 1
        users.save(u)
        users.sync_plan(u)
        self.assertEqual(saas.plans.plan_of(store.load_account("1789")), "free")
        self.assertFalse(users.start_trial(u))
        self.assertEqual(self.c.get("/api/me").get_json()["trial_days"], 0)
        # a paid login gets no trial
        self.assertFalse(users.start_trial({"plan": "pro"}))

    def test_free_footer(self):
        """Free accounts' link DM ends with "Sent via ReplyInbox"; Creator and up send it clean."""
        self.enterContext(mock.patch.dict(os.environ, {"FREE_FOOTER": "on"}))
        self.login()
        self.put_rule("555", require_follow=False)
        self.hook(comment("PROMPTS", cid="c1"))
        self.assertTrue(self.ig.messages()[-1]["message"]["text"].endswith("⚡ Sent via ReplyInbox · replyinbox.in"))
        self.assertEqual(engine.with_footer({"plan": "creator"}, "Hi"), "Hi")
        self.assertLessEqual(len(engine.with_footer({}, "x" * 700)), 640)  # still fits Instagram's limit

    def test_monthly_sales_limit(self):
        """Free 10 / Creator 50 sales a month: a heads-up at 80%, 3 grace days at 100%, then off sale until upgrade or the 1st."""
        import salescap
        import shop
        self.enterContext(mock.patch.object(saas.plans, "LOCKS_ON", True))
        mails = []
        self.enterContext(mock.patch.object(shop, "_mail", lambda to, subject, html, reply_to=None: mails.append(subject)))
        self.login()
        acc = store.load_account("1789")
        self.assertEqual((salescap.state(acc)["limit"], salescap.state(acc)["status"]), (10, "ok"))
        for _ in range(8):
            salescap.record("1789")
        self.assertEqual(salescap.state(acc)["status"], "warn")
        self.assertEqual(mails, ["8 of 10 sales this month 🎉"])
        salescap.record("1789")
        salescap.record("1789")
        st = salescap.state(acc)
        self.assertEqual((st["used"], st["status"]), (10, "grace"))
        self.assertAlmostEqual(st["grace_until"], time.time() + 3 * 86400, delta=5)
        salescap.record("1789")  # sales in the grace days still count, no second email
        self.assertEqual(len(mails), 2)
        self.assertIn("reached 10 sales", mails[1])
        self.assertTrue(salescap.open_for_sale(acc))
        self.assertEqual(self.c.get("/api/me").get_json()["sales"]["status"], "grace")
        # grace over: closed, and the owner sees why on the product page
        store.redis("SET", salescap._grace_key("1789"), int(time.time()) - 1)
        self.assertFalse(salescap.open_for_sale(acc))
        self.assertEqual(self.c.get("/api/me").get_json()["sales"]["status"], "closed")
        prod = self.c.put("/api/shop/products", json={"title": "Pack", "price": 199, "link": "https://a.co/p"}).get_json()["product"]
        page = self.c.get(f"/creator/p/{prod['id']}").get_data(as_text=True)
        self.assertIn("Not on sale right now", page)
        self.assertIn("this month's 10 sales on the Free plan", page)
        with self.assertRaises(shop.ShopError):
            self.enterContext(mock.patch.object(shop, "ready", lambda: True))
            self.enterContext(mock.patch.object(shop, "can_sell", lambda u: True))
            shop.create_order(acc, prod, {"email": "a@b.co"})
        # upgrading opens it again right away; Pro has no limit
        acc["plan"] = "creator"
        self.assertEqual(salescap.state(acc)["limit"], 50)
        self.assertTrue(salescap.open_for_sale(acc))
        acc["plan"] = "pro"
        self.assertEqual(salescap.state(acc)["status"], "ok")

    def test_ai_switch_survives_stale_account_save(self):
        """Turning AI replies on sticks even if a webhook saves an older copy of the account at the same moment."""
        self.login()
        stale = store.load_account("1789")
        self.enterContext(mock.patch.object(saas.ai_agent, "ready", lambda acc: True))
        self.assertTrue(self.c.put("/api/ai", json={"enabled": True}).get_json()["settings"]["enabled"])
        store.save_account(stale)  # e.g. a DM webhook that loaded the account before the switch
        self.assertTrue(self.c.get("/api/inbox").get_json()["settings"]["enabled"])
        self.assertFalse(self.c.put("/api/ai", json={"enabled": False}).get_json()["settings"]["enabled"])
        self.assertFalse(saas.ai_agent.settings(store.load_account("1789"))["enabled"])

    def test_brand_digest_email(self):
        """Each morning the owner gets yesterday's brand collab requests by email, once."""
        import agents
        import shop
        self.login()
        mails = []
        self.enterContext(mock.patch.object(shop, "_mail", lambda to, subject, html, reply_to=None: mails.append((to, subject, html))))
        acc = store.load_account("1789")
        store.save_owner_settings(acc, "agents", agents.clean({"brand": {"enabled": True}}))
        now = time.time()
        for cid, user, created in (("c1", "lean.with.dev", now - 3600), ("c2", "old.brand", now - 3 * 86400)):
            store.redis("HSET", agents._brands_key("1789"), cid, json.dumps({
                "chat_id": cid, "username": user, "status": "new", "created": int(created), "updated": int(created), "brand": "LeanDev",
                "offer": "Promote our SaaS", "budget": "", "deliverables": "", "fit": "good", "missing": ["budget"]}))
        self.assertEqual(agents.send_brand_digests(now), 1)
        to, subject, html = mails[0]
        self.assertEqual((to, subject), ("om@example.com", "1 new brand collab request for @creator"))
        for t in ("@lean.with.dev", "Promote our SaaS", "Budget not stated yet", "Good fit", "Still unknown: budget", "See all requests"):
            self.assertIn(t, html)
        self.assertNotIn("old.brand", html)
        self.assertEqual(agents.send_brand_digests(now), 0)  # once a day

    def test_brand_collab_outcome_nudge(self):
        """5 days after a brand writes, Home asks "Did the collab happen?"; answers are saved and counted."""
        import agents
        self.login()
        now = time.time()
        for cid, user, created, fit in (("c1", "young.brand", now - 86400, "good"), ("c2", "old.brand", now - 6 * 86400, "good"),
                                        ("c3", "spammy", now - 9 * 86400, "poor")):
            store.redis("HSET", agents._brands_key("1789"), cid, json.dumps({"chat_id": cid, "username": user, "status": "new",
                        "created": int(created), "updated": int(created), "brand": "B", "offer": "x", "fit": fit}))
        n = self.c.get("/api/agents/nudge").get_json()["nudge"]
        self.assertEqual(n["username"], "old.brand")  # not the 1-day-old one, not a poor fit
        self.assertEqual(self.c.put("/api/agents/brands/c2/outcome", json={"outcome": "later"}).status_code, 200)
        self.assertIsNone(self.c.get("/api/agents/nudge").get_json()["nudge"])  # snoozed 3 days
        acc = store.load_account("1789")
        self.assertEqual(agents.nudge(acc, now + 4 * 86400)["chat_id"], "c2")  # back after the snooze
        r = self.c.put("/api/agents/brands/c2/outcome", json={"outcome": "talking"}).get_json()
        self.assertEqual((r["request"]["status"], r["counts"]["talking"]), ("interested", 1))
        self.assertIsNone(agents.nudge(acc, now + 86400))
        self.assertEqual(agents.nudge(acc, now + 8 * 86400)["chat_id"], "c2")  # "still talking" asks again a week later
        r = self.c.put("/api/agents/brands/c2/outcome", json={"outcome": "yes"}).get_json()
        self.assertEqual((r["request"]["status"], r["counts"]), ("done", {"yes": 1, "talking": 0, "no": 0}))
        self.assertIsNone(agents.nudge(acc, now + 30 * 86400 - 86400 * 29 + 86400))  # c1 is only 2 days old then
        self.assertEqual(self.c.put("/api/agents/brands/c2/outcome", json={"outcome": "maybe"}).status_code, 404)
        self.assertEqual(self.c.get("/api/agents").get_json()["outcomes"]["yes"], 1)

    def test_logged_out_account_stops(self):
        self.login()
        self.put_rule("555")
        self.ig.dead = True
        self.hook(comment("PROMPTS"))
        self.hook(comment("PROMPTS", cid="c2"))
        self.assertEqual(sum(1 for c in self.ig.calls if c[1].endswith("/messages")), 1)  # stopped after the 190
        self.ig.dead = False
        self.assertEqual(self.c.get("/api/me").get_json()["blocked"], "logged_out")
        self.login()  # logging in again clears it
        self.assertEqual(self.c.get("/api/me").get_json()["blocked"], "")

    def test_data_deletion_and_disconnect(self):
        self.login()
        payload = base64.urlsafe_b64encode(json.dumps({"user_id": "asid9"}).encode()).decode().rstrip("=")
        sig = base64.urlsafe_b64encode(hmac.new(b"shh", payload.encode(), hashlib.sha256).digest()).decode().rstrip("=")
        self.assertEqual(self.c.post("/meta/data-deletion", data={"signed_request": "bad.sig"}).status_code, 400)
        r = self.c.post("/meta/data-deletion", data={"signed_request": f"{sig}.{payload}"}).get_json()
        self.assertIsNone(store.load_account("1789"))
        self.assertIn("deleted", self.c.get(f"/deletion?code={r['confirmation_code']}").get_data(as_text=True))
        self.login()
        self.c.post("/api/disconnect", json={})
        self.assertIsNone(store.load_account("1789"))
        self.assertEqual(store.account_ids(), [])

    def test_cron_refresh_and_owner(self):
        self.login()
        acc = store.load_account("1789")
        acc["token_at"] = 0
        store.save_account(acc)
        self.assertEqual(self.c.get("/cron/refresh-tokens").status_code, 401)
        r = self.c.get("/cron/refresh-tokens", headers={"Authorization": "Bearer cron"}).get_json()
        self.assertEqual(r["refreshed"], 1)
        self.assertEqual(store.load_account("1789")["token"], "NEWER")
        self.assertEqual(self.c.get("/owner").status_code, 401)
        auth = {"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}
        self.assertIn("@creator", self.c.get("/owner", headers=auth).get_data(as_text=True))

    def test_caption_keyword(self):
        cases = {'Comment "GPT" for full setup': "GPT", "comment karo GUIDE 🔥": "GUIDE", "GPT comment karo": "GPT",
                 "Comment below 👇 PROMPTS": "PROMPTS", "comment below your thoughts": "", "likho AUDIT": "AUDIT",
                 "Comment “Otto” and I will DM": "OTTO", "": ""}
        for caption, want in cases.items():
            self.assertEqual(engine.caption_keyword(caption), want, caption)

    def turn_on_auto(self, **template):
        body = {"enabled": True, "template": {"comment_reply": "Sent 📩", "require_follow": False,
                                              "dm": "Here: https://x.com/free?k={keyword}", **template}}
        return self.c.put("/api/auto-setup", json=body)

    def test_auto_setup_on_first_comment_and_undo(self):
        self.login()
        self.assertEqual(self.c.put("/api/auto-setup", json={"enabled": True, "template": {}}).status_code, 400)
        self.assertEqual(self.turn_on_auto().status_code, 200)
        self.hook(comment("guide please", media="777"))
        rule = self.c.get("/api/rules").get_json()["reels"]["777"]
        self.assertEqual((rule["keywords"], rule["auto"], rule["dm"]), (["GUIDE"], True, "Here: https://x.com/free?k=GUIDE"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Here: https://x.com/free?k=GUIDE"})
        recent = self.c.get("/api/auto-setup").get_json()["recent"]
        self.assertEqual(recent[0]["keyword"], "GUIDE")
        self.c.post("/api/auto-setup/777/undo", json={})
        self.assertNotIn("777", self.c.get("/api/rules").get_json()["reels"])
        self.assertTrue(self.c.get("/api/auto-setup").get_json()["recent"][0]["undone"])
        self.hook(comment("GUIDE", cid="c2", media="777"))  # undone stays undone
        self.assertNotIn("777", self.c.get("/api/rules").get_json()["reels"])

    def test_auto_setup_skips_old_reels_and_works_from_reel_list(self):
        self.login()
        self.turn_on_auto()
        self.hook(comment("OLD", media="555"))  # posted before auto-setup was turned on
        self.assertNotIn("555", self.c.get("/api/rules").get_json()["reels"])
        data = self.c.get("/api/reels?fresh=1").get_json()
        self.assertEqual(data["auto_created"], ["777"])

    def test_report_counts_per_reel(self):
        self.login()
        self.put_rule("777", keywords=["GUIDE"])
        self.hook(comment("GUIDE", media="777"))
        tap = {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "77"}, "postback": {"payload": "FOLLOWED|777|777"}}]}]}
        self.hook(tap)
        reels = {r["id"]: r for r in self.c.get("/api/report").get_json()["reels"]}
        r = reels["777"]
        self.assertEqual((r["views"], r["comments"], r["keyword"], r["dm"], r["link"], r["follow"]), (2000, 30, 1, 1, 1, 1))
        self.assertEqual(r["per_1k"], 0.5)
        self.assertTrue(r["has_rule"])
        self.assertIn("50 comments and no automation", reels["555"]["tips"][0])
        self.assertEqual(self.c.get("/app/report").status_code, 200)

    def test_mcp_server(self):
        self.login()
        self.assertEqual(self.c.post("/mcp", json={}).status_code, 401)
        key = self.c.post("/api/mcp-key", json={}).get_json()["key"]
        H = {"Authorization": f"Bearer {key}"}
        rpc = lambda method, params=None, i=1: self.c.post("/mcp", headers=H, json={
            "jsonrpc": "2.0", "id": i, "method": method, **({"params": params} if params is not None else {})}).get_json()
        call = lambda name, args: rpc("tools/call", {"name": name, "arguments": args})["result"]
        self.assertEqual(rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(self.c.post("/mcp", headers=H, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code, 202)
        names = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
        self.assertIn("save_automation", names)
        self.assertEqual(call("get_account_summary", {})["structuredContent"]["account"], "@creator")
        self.assertEqual(call("list_reels", {})["structuredContent"]["reels"][0]["id"], "777")
        self.assertTrue(call("save_automation", {"target": "777", "keywords": ["GUIDE"]})["isError"])  # no final DM
        saved = call("save_automation", {"target": "777", "keywords": ["GUIDE"], "final_dm": "https://x.com"})["structuredContent"]["saved"]
        self.assertEqual((saved["keywords"], saved["require_follow"]), (["GUIDE"], True))
        self.assertEqual(call("save_automation", {"target": "777", "require_follow": False})["structuredContent"]["saved"]["final_dm"], "https://x.com")
        self.assertFalse(call("set_automation_enabled", {"automation_id": "777", "enabled": False})["structuredContent"]["enabled"])
        self.assertTrue(call("pause_all_automations", {"paused": True})["structuredContent"]["paused"])
        self.assertEqual(call("delete_automation", {"automation_id": "777"})["structuredContent"], {"deleted": "777"})
        # ?key= works too (claude.ai connector link); another account's key can't see this one; disconnect kills it
        self.assertIn("result", self.c.post(f"/mcp?key={key}", json={"jsonrpc": "2.0", "id": 5, "method": "ping"}).get_json())
        self.c.delete("/api/mcp-key", json={})
        self.assertEqual(self.c.post("/mcp", headers=H, json={}).status_code, 401)

    def test_mcp_advanced_tools(self):
        self.login()
        key = self.c.post("/api/mcp-key", json={}).get_json()["key"]
        H = {"Authorization": f"Bearer {key}"}
        rpc = lambda method, params=None: self.c.post("/mcp", headers=H, json={
            "jsonrpc": "2.0", "id": 1, "method": method, **({"params": params} if params is not None else {})}).get_json()
        call = lambda name, args={}: rpc("tools/call", {"name": name, "arguments": args})["result"]
        out = lambda name, args={}: call(name, args)["structuredContent"]
        init = rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertIn("prompts", init["capabilities"])
        self.assertIn("@creator", init["instructions"])
        self.assertGreaterEqual(len(rpc("tools/list")["result"]["tools"]), 30)
        # prompts
        names = [p["name"] for p in rpc("prompts/list")["result"]["prompts"]]
        self.assertEqual(names, ["weekly_review", "launch_plan", "new_reel_automation", "plan_my_week", "fix_problems", "inbox_catchup",
                                 "launch_product", "recover_carts", "brand_deals", "course_from_topic", "client_report"])
        msg = rpc("prompts/get", {"name": "launch_plan", "arguments": {"product": "Prompt pack", "price": "149"}})["result"]["messages"][0]
        self.assertIn("Prompt pack", msg["content"]["text"])
        self.assertIn("error", rpc("prompts/get", {"name": "launch_plan", "arguments": {}}))  # product is required
        # full wizard options through Claude
        saved = out("save_automation", {"target": "next_post", "keywords": ["PROMPTS"], "final_dm": "{Hi|Hey} {username}! Pick one:",
                                         "menu": [{"title": "Free", "text": "https://f.com"}, {"title": "Paid", "text": "₹149 https://p.com"}],
                                         "ask_phone": True, "followup_dm": "Pack is ₹149 today", "followup_url": "https://p.com",
                                         "starts_at": "2030-01-01T18:00", "label": "Launch reel"})
        self.assertTrue(saved["created"])
        st = saved["saved"]["settings"]
        self.assertEqual((st["ask_phone"], st["followup_on"], len(st["menu"]), st["starts_at"]), (True, True, 2, "2030-01-01 18:00 IST"))
        self.assertEqual(saved["saved"]["trigger"], "comments on your next post")
        story = out("save_automation", {"target": "story_replies", "final_dm": "Thanks!"})["saved"]
        self.assertFalse(story["require_follow"])
        dm_only = out("save_automation", {"target": "keyword", "keywords": ["price"], "final_dm": "₹149", "dm_only": True})["saved"]
        self.assertEqual(dm_only["trigger"], "keyword in a DM")
        self.assertEqual(out("duplicate_automation", {"automation_id": "next", "to": ["777", "GUIDE"]})["copied_to"], ["777", "kw:GUIDE"])
        self.assertTrue(call("save_automation", {"target": "nonsense"})["isError"])
        # numbers
        self.hook(dm("PRICE", sender="44"))
        rows = out("list_automations", {"sort_by": "runs"})["automations"]
        self.assertEqual(rows[0]["automation_id"], "kw:PRICE")
        self.assertEqual(out("get_automation_insights", {"automation_id": "kw:PRICE"})["last_30_days"]["runs"], 1)
        self.assertEqual(out("get_trends", {"days": 7})["metrics"]["dms"]["this_period"], 1)
        self.assertIn("busiest_hours", out("get_best_posting_times"))
        self.assertEqual(out("get_automation", {"automation_id": "next"})["settings"]["label"], "Launch reel")
        # products and sales
        prod = out("add_product", {"name": "Prompt pack", "price": 149})["product"]
        self.assertIn("/s/", prod["link"])
        self.assertEqual(out("get_sales")["products"][0]["name"], "Prompt pack")
        self.assertFalse(out("set_utm_tags", {"on": False})["utm_tags_on"])
        # contacts and tags
        found = out("search_contacts", {"query": "fan"})
        self.assertEqual(found["matches"], 1)
        self.assertEqual(out("tag_contacts", {"contact_ids": ["@fan", "ghost"], "add_tags": ["vip"]}), {"updated": 1, "not_found": ["ghost"]})
        self.assertEqual(out("search_contacts", {"tag": "vip"})["matches"], 1)
        out("tag_contacts", {"contact_ids": ["fan"], "remove_tags": ["vip"]})
        self.assertEqual(out("search_contacts", {"tag": "vip"})["matches"], 0)
        # welcome, broadcast (preview, then send)
        self.assertEqual(len(out("set_welcome_message", {"text": "Hi!", "buttons": [{"title": "Price", "automation_id": "kw:PRICE"},
                                                                                   {"title": "Shop", "link": "https://s.com"}]})["welcome_message"]["buttons"]), 2)
        before = len(self.ig.messages())
        prev = out("broadcast_to_recent_chats", {"text": "Live in 1 hour!"})
        self.assertEqual((prev["preview"], prev["would_reach"], len(self.ig.messages())), (True, 1, before))
        store.redis("DEL", store.account_key("1789", "counts"))
        sent = out("broadcast_to_recent_chats", {"text": "Live in 1 hour!", "confirm": True})
        self.assertEqual((sent["sent"], sent["done"]), (1, True))
        self.assertEqual(out("get_messaging_settings")["welcome_message"]["text"], "Hi!")
        # inbox
        import ai_agent
        ai_agent.add_message("1789", "44", "fan", "refund chahiye", "fan", status="needs_you", reason="Refund")
        chats = out("list_inbox")["chats"]
        self.assertEqual((chats[0]["chat_id"], chats[0]["can_reply"]), ("44", True))
        self.assertEqual(out("get_conversation", {"chat_id": "44"})["messages"][-1]["text"], "refund chahiye")
        self.assertTrue(out("reply_in_dm", {"chat_id": "44", "text": "Sorry! Sending now"})["sent"])
        self.assertEqual(out("hand_chat_to", {"chat_id": "44", "to": "ai"})["handled_by"], "ai")
        self.assertTrue(call("reply_in_dm", {"chat_id": "nope", "text": "x"})["isError"])
        # every change is in the activity log
        claude = [a for a in self.c.get("/api/activity?all=1").get_json() if a["action"] == "claude"]
        self.assertIn("Created Launch reel", [a["detail"] for a in claude])
        self.assertNotIn("Preview only", [a["detail"] for a in claude])
        self.assertTrue(out("delete_automation", {"automation_id": "kw:GUIDE"}))

    def test_mcp_read_only_link(self):
        self.login()
        d = self.c.post("/api/mcp-key", json={"read_only": True}).get_json()
        self.assertTrue(d["read_only"])
        self.assertTrue(self.c.get("/api/mcp-key").get_json()["read_only"])
        H = {"Authorization": f"Bearer {d['key']}"}
        rpc = lambda method, params=None: self.c.post("/mcp", headers=H, json={
            "jsonrpc": "2.0", "id": 1, "method": method, **({"params": params} if params is not None else {})}).get_json()
        tools = rpc("tools/list")["result"]["tools"]
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))
        self.assertNotIn("save_automation", [t["name"] for t in tools])
        self.assertIn("error", rpc("tools/call", {"name": "pause_all_automations", "arguments": {"paused": True}}))
        self.assertIn("read-only", rpc("initialize", {})["result"]["instructions"])
        self.assertFalse(store.load_account("1789").get("paused"))

    def test_plans_and_sale_fee(self):
        import plans
        import time as _t
        free, creator, pro = {"plan": "free"}, {"plan": "creator"}, {"plan": "pro"}
        # no fee on sales on any plan (Dec 2026): the creator gets the whole price
        for p in (free, creator, pro, {"plan": "agency"}):
            f = plans.platform_fee(p, 499)
            self.assertEqual((f["fee"], f["gst"], f["gateway"], f["total_fee"], f["creator_gets"]), (0.0, 0.0, 0.0, 0.0, 499.0))
        # referral months count as Pro; unknown plans as Free
        self.assertEqual(plans.plan_of({"plan": "free", "pro_until": _t.time() + 99}), "pro")
        self.assertEqual(plans.plan_of({"plan": "gold"}), "free")
        self.assertTrue(store.is_pro(creator))
        # Starter (the decoy): paid, 3,000 DMs, no monthly AI, 5% fee
        self.assertEqual(engine.monthly_limit({"plan": "starter"}), 3000)
        self.assertEqual(ai_agent.allowance({"plan": "starter"}), ("trial", 25))
        self.assertEqual(plans.platform_fee({"plan": "starter"}, 499)["total_fee"], 0.0)
        self.assertFalse(store.is_pro(free))
        # limits follow the plan
        self.assertEqual(ai_agent.allowance({"plan": "creator"}), ("month", 300))
        self.assertEqual(ai_agent.allowance({"plan": "agency"}), ("month", 10000))
        self.assertEqual(ai_agent.allowance({}), ("trial", 25))
        self.assertEqual(engine.monthly_limit({"plan": "creator"}), 0)
        # the owner sets plans by hand; MRR shows on /owner
        self.login()
        auth = {"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}
        self.assertEqual(self.c.post("/owner/plan", json={"id": "1789", "plan": "pro"}).status_code, 401)
        self.assertEqual(self.c.post("/owner/plan", headers=auth, data="id=1789&plan=pro").status_code, 415)
        self.assertEqual(self.c.post("/owner/plan", headers=auth, json={"id": "1789", "plan": "gold"}).status_code, 400)
        self.assertEqual(self.c.post("/owner/plan", headers=auth, json={"id": "1789", "plan": "creator"}).get_json()["plan"], "creator")
        page = self.c.get("/owner", headers=auth).get_data(as_text=True)
        self.assertIn("MRR ₹199", page)
        self.assertNotIn("sale_fee", self.c.get("/").get_data(as_text=True))

    def test_follow_gate_is_paid(self):
        import plans
        self.login()
        self.put_rule("555", comment_reply="", require_follow=True, opening_dm="Hi", dm="Link https://x.com")
        tap = lambda: {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "52"}, "postback": {"payload": "GET|555|555"}}]}]}
        self.ig.follows = False
        with mock.patch.object(plans, "LOCKS_ON", False):  # beta: everyone has it
            self.hook(tap())
        self.assertNotIn("https://x.com", json.dumps(self.ig.messages()[-1]))  # asked to follow first
        with mock.patch.object(plans, "LOCKS_ON", True):  # locks on, Free plan: no gate, the link goes out
            self.assertFalse(plans.has(store.load_account("1789"), "follow_gate"))
            self.assertFalse(self.c.get("/api/me").get_json()["account"]["follow_gate"])
            self.hook(tap())
            self.assertIn("https://x.com", json.dumps(self.ig.messages()[-1]))
            acc = store.load_account("1789")
            acc["plan"] = "creator"
            store.save_account(acc)
            self.assertTrue(plans.has(acc, "follow_gate"))
            acc["plan"] = "starter"  # retired, but the logins that still have it keep its features
            self.assertTrue(plans.has(acc, "follow_gate"))
            self.assertRaises(billing.BillingError, billing.price, "starter", "month")

    def test_seo_pages_and_files(self):
        import re as _re
        import seo_content as seo
        for path in seo.all_paths():
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertIsNone(r.headers.get("X-Robots-Tag"), path)
            html = r.get_data(as_text=True)
            self.assertIn('<link rel="canonical" href="http://localhost' + (path if path != "/" else "/") + '"', html, path)
            for block in _re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, _re.S):
                json.loads(block)  # every structured-data block is valid JSON
            self.assertNotIn("{brand}", html, path)
        page = self.c.get("/vs/manychat").get_data(as_text=True)
        self.assertIn('"@type": "FAQPage"', page.replace('":"', '": "'))
        self.assertIn("not affiliated", page)
        self.assertEqual(self.c.get("/vs/nobody").status_code, 404)
        sitemap = self.c.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("<loc>http://localhost/vs/repli</loc>", sitemap)
        robots = self.c.get("/robots.txt").get_data(as_text=True)
        self.assertIn("Sitemap: http://localhost/sitemap.xml", robots)
        self.assertIn("Disallow: /app/", robots)
        llms = self.c.get("/llms.txt").get_data(as_text=True)
        self.assertIn("Creator: ₹199 / $9", llms)
        self.assertIn("/features/ai-dm-agent", llms)
        # private pages stay out of search; creator link pages don't
        self.assertEqual(self.c.get("/app").headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertEqual(self.c.get("/demo").headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertFalse(saas.is_private_path("/apple.store"))
        self.assertTrue(saas.is_private_path("/l/abc"))
        landing = self.c.get("/").get_data(as_text=True)
        self.assertIn('"SoftwareApplication"', landing.replace('": "', '":"'))
        with mock.patch.object(saas, "SITE_URL", "https://replyinbox.in"):
            self.assertIn('<link rel="canonical" href="https://replyinbox.in/">', self.c.get("/").get_data(as_text=True))

    def test_pillar_cluster_architecture(self):
        import re as _re
        import seo_content as seo
        owner = seo.pillar_of()
        every = [("feature", k) for k in seo.FEATURES] + [("compare", k) for k in seo.COMPARE] + [("guide", k) for k in seo.GUIDES]
        self.assertEqual(sorted(owner), sorted(every))  # every page belongs to exactly one pillar
        url = {"feature": "/features/", "compare": "/vs/", "guide": "/guides/"}
        for slug, pillar in seo.PILLARS.items():
            hub = self.c.get(f"/{slug}").get_data(as_text=True)
            for kind, s_ in pillar["clusters"]:  # the hub links down to every spoke
                self.assertIn(f'href="{url[kind]}{s_}"', hub, (slug, s_))
            self.assertIn('"CollectionPage"', hub.replace('": "', '":"'))
        for (kind, s_), pillar in owner.items():  # every spoke links up to its hub, with matching schema
            page = self.c.get(f"{url[kind]}{s_}").get_data(as_text=True)
            self.assertIn(f'<a href="/{pillar}">', page, s_)
            self.assertIn(f'/{pillar}", "@type": "CollectionPage"'.replace('", "', '","'), page.replace('", "', '","'), s_)
        glossary = self.c.get("/glossary").get_data(as_text=True)
        anchors = set(_re.findall(r'<div id="([a-z0-9-]+)">', glossary))
        self.assertEqual(anchors, set(seo.GLOSSARY))
        for slug in seo.PILLARS:  # term links from hubs resolve
            for term in _re.findall(r'/glossary#([a-z0-9-]+)', self.c.get(f"/{slug}").get_data(as_text=True)):
                self.assertIn(term, anchors)
        self.assertIn("### [Instagram lead generation with DMs]", self.c.get("/llms.txt").get_data(as_text=True))

    def test_demo_mode(self):
        r = self.c.get("/demo")
        self.assertTrue(r.location.endswith("/app"))
        for path in ("/app", "/app/automations", "/app/report", "/app/links", "/app/contacts", "/app/apps", "/app/settings"):
            self.assertEqual(self.c.get(path).status_code, 200, path)
        report = self.c.get("/api/report").get_json()
        self.assertEqual(len(report["reels"]), 5)
        self.assertEqual(self.c.get("/api/contacts").get_json()["contacts"][0]["username"], "rahul.creates")
        self.assertIn("demo.creator", self.c.get("/demo.creator").get_data(as_text=True))
        self.assertEqual(len(self.ig.calls), 0)  # the demo never calls Instagram
        self.c.post("/api/disconnect", json={})
        self.assertIsNotNone(store.load_account(demo.DEMO_ID))  # demo data isn't deleted, just logged out

    def test_link_page_contacts_and_apps(self):
        self.login()
        body = {"name": "Creator", "bio": "Hi", "theme": "mint", "socials": {"youtube": "https://yt.com"},
                "items": [{"type": "product", "title": "Pack", "url": "https://shop.com/p", "price": "₹149", "featured": True},
                          {"type": "link", "title": "Bad", "url": "javascript:alert(1)"}]}
        page = self.c.put("/api/page", json=body).get_json()["page"]
        self.assertEqual([i["title"] for i in page["items"]], ["Pack"])  # unsafe link dropped
        html = self.c.get("/creator").get_data(as_text=True)
        self.assertIn("Pack", html)
        self.assertIn('class="t-ocean"', html)  # old "mint" pages open as ocean
        go = self.c.get(f"/creator/go/{page['items'][0]['id']}")
        self.assertEqual(go.location, "https://shop.com/p")
        self.assertEqual(list(self.c.get("/api/page").get_json()["clicks"].values()), [1])
        self.assertEqual(self.c.get("/nobody").status_code, 404)
        # contacts come from the automation
        self.put_rule("555")
        self.hook(comment("PROMPTS"))
        c = self.c.get("/api/contacts").get_json()["contacts"]
        self.assertEqual((c[0]["username"], c[0]["keyword"]), ("fan", "PROMPTS"))
        self.assertIn("fan,", self.c.get("/api/contacts.csv").get_data(as_text=True))
        # apps switch sections off
        self.c.put("/api/apps", json={"contacts": False})
        page = self.c.get("/app").get_data(as_text=True)
        self.assertRegex(page, r'href="/app/leads" data-nav="contacts" hidden')  # hidden, so the Apps page can show it again without a reload
        self.c.put("/api/apps", json={"contacts": True})
        self.assertRegex(self.c.get("/app").get_data(as_text=True), r'href="/app/leads" data-nav="contacts"\s+(aria-current|>)')
        self.assertNotIn("Reload to update the menu", self.c.get("/app/apps").get_data(as_text=True))

    def test_ai_agent_replies_and_hands_over(self):
        self.login()
        # without the server's Claude key the AI can't be switched on
        with mock.patch.object(ai_agent, "client", lambda: None):
            self.assertEqual(self.c.put("/api/ai", json={"enabled": True}).status_code, 400)
        claude = FakeClaude()
        self.enterContext(mock.patch.object(ai_agent, "client", lambda: claude))
        self.c.put("/api/page", json={"items": [{"type": "product", "title": "Prompt Pack", "url": "https://shop.com/p", "price": "₹149"}]})
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="")
        state = self.c.put("/api/ai", json={"enabled": True, "faq": "Q: UPI? A: Yes", "language": "hinglish"}).get_json()
        self.assertTrue(state["settings"]["enabled"])
        # keyword DMs still go to the automation, not the AI
        self.hook(dm("GUIDE"))
        self.assertEqual(claude.requests, [])
        # anything else: Claude answers from the creator's products and FAQ
        claude.answers.append({"reply": "Sirf ₹149 👉 https://shop.com/p", "needs_human": False, "reason": "", "suggested_reply": ""})
        self.hook(dm("price kya hai?"))
        system = claude.requests[0]["system"][0]["text"]
        self.assertIn("Prompt Pack", system)
        self.assertIn("₹149", system)
        self.assertIn("Q: UPI? A: Yes", system)
        self.assertIn("Hinglish", system)
        self.assertEqual(claude.requests[0]["messages"][-1], {"role": "user", "content": "price kya hai?"})
        self.assertEqual(claude.requests[0]["model"], "claude-haiku-5-5")
        self.assertNotIn("fallbacks", claude.requests[0])  # Haiku has no server-side fallbacks
        self.assertEqual(self.ig.messages()[-1], {"recipient": {"id": "88"}, "message": {"text": "Sirf ₹149 👉 https://shop.com/p"}})
        self.hook(dm("price kya hai?"))  # Instagram delivering the same message again
        self.assertEqual(len(claude.requests), 1)
        # a refund: handed over with a suggestion and one holding message, then the AI stays quiet
        claude.answers.append({"reply": "", "needs_human": True, "reason": "Refund", "suggested_reply": "Sorry! Sending it now"})
        sent = len(self.ig.messages())
        self.hook(dm("refund chahiye", mid="m2"))
        self.assertEqual(self.ig.messages()[-1]["message"]["text"], ai_agent.DEFAULT_HOLD)
        self.hook(dm("hello??", mid="m3"))
        self.assertEqual(len(self.ig.messages()), sent + 1)
        self.assertEqual(len(claude.requests), 2)
        inbox = self.c.get("/api/inbox").get_json()
        t = inbox["threads"][0]
        self.assertEqual((t["status"], t["reason"], t["suggestion"], t["username"]), ("needs_you", "Refund", "Sorry! Sending it now", "fan"))
        self.assertEqual(self.c.get("/api/me").get_json()["inbox_waiting"], 1)
        # the creator answers: the AI stays out until it's handed back
        r = self.c.post("/api/inbox/88/send", json={"text": "Bhej diya 🙏"}).get_json()
        self.assertEqual(r["thread"]["status"], "you")
        self.assertEqual([m["role"] for m in r["messages"]], ["fan", "ai", "fan", "ai", "fan", "you"])
        self.hook(dm("thanks", mid="m4"))
        self.assertEqual(len(claude.requests), 2)
        self.c.post("/api/inbox/88/status", json={"status": "ai"})
        self.hook(dm("one more question", mid="m5"))
        self.assertEqual(len(claude.requests), 3)
        self.assertEqual(claude.requests[2]["messages"][-1]["role"], "user")
        # refusals and errors hand over instead of sending anything
        claude.answers.append("refusal")
        sent = len(self.ig.messages())
        self.hook(dm("hmm", sender="99"))
        self.assertEqual(ai_agent.get_thread("1789", "99")["status"], "needs_you")
        # try-it box doesn't send
        sent = len(self.ig.messages())
        self.assertEqual(self.c.post("/api/ai/test", json={"message": "hi"}).get_json()["reply"], "Hi!")
        self.assertEqual(len(self.ig.messages()), sent)
        # monthly AI limit
        acc = store.load_account("1789")
        acc["ai_limit"] = 1
        store.save_account(acc)
        self.c.post("/api/inbox/88/status", json={"status": "ai"})
        self.hook(dm("are you there", mid="m6"))
        self.assertIn("used up", ai_agent.get_thread("1789", "88")["reason"])
        # disconnect removes the conversations
        self.c.post("/api/disconnect", json={})
        self.assertEqual(ai_agent.threads("1789"), [])
        self.assertIsNone(store.redis("GET", store.account_key("1789", "chat:88")))
        self.assertEqual(store.redis("LRANGE", store.account_key("1789", "chat:88"), 0, -1), [])

    def test_ai_free_trial_and_paid_plan(self):
        self.login()
        claude = FakeClaude()
        self.enterContext(mock.patch.object(ai_agent, "client", lambda: claude))
        self.enterContext(mock.patch.object(ai_agent, "FREE_AI_TRIAL", 2))
        self.c.put("/api/ai", json={"enabled": True})
        for i in range(3):
            self.hook(dm(f"question {i}", sender=f"7{i}"))
        self.assertEqual(len(claude.requests), 2)  # the third is handed over: trial used up
        self.assertIn("free AI replies are used up", ai_agent.get_thread("1789", "72")["reason"])
        state = self.c.get("/api/inbox").get_json()
        self.assertEqual((state["kind"], state["used"], state["limit"], state["over"]), ("trial", 2, 2, True))
        acc = store.load_account("1789")
        acc["plan"] = "pro"
        store.save_account(acc)
        state = self.c.get("/api/inbox").get_json()
        self.assertEqual((state["kind"], state["limit"], state["over"]), ("month", 2000, False))
        self.hook(dm("question 3", sender="73"))
        self.assertEqual(len(claude.requests), 3)
        with mock.patch.object(ai_agent, "AI_MODEL", "claude-opus-5-5"):
            self.hook(dm("question 4", sender="74"))
        self.assertEqual(claude.requests[-1]["fallbacks"], "default")

    def test_story_replies_and_mentions(self):
        self.login()
        story = lambda text, sender="61", sid="st1": {"entry": [{"id": "1789", "messaging": [{"sender": {"id": sender}, "message": {
            "mid": f"{sender}{sid}{text}", "text": text, "reply_to": {"story": {"id": sid, "url": "https://x"}}}}]}]}
        self.hook(story("GUIDE"))  # nothing set up: nothing sent
        self.assertEqual(self.ig.messages(), [])
        self.assertEqual(self.put_rule("story:reply", keywords=[], require_follow=False, dm="Story link https://s.com").status_code, 200)
        self.hook(story("🔥🔥"))
        self.assertEqual(self.ig.messages()[-1], {"recipient": {"id": "61"}, "message": {"text": "Story link https://s.com"}})
        self.hook(story("again"))  # once per person per story
        self.assertEqual(len(self.ig.messages()), 1)
        # a keyword automation wins over the story rule
        self.put_rule("kw:PROMPTS", keywords=["PROMPTS"], require_follow=False, comment_reply="", dm="Prompts https://p.com")
        self.hook(story("PROMPTS", sender="62"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Prompts https://p.com"})
        # story rule with a keyword and the follow gate: button first, then the usual follow check
        self.put_rule("story:reply", keywords=["LINK"], require_follow=True, dm="Gated https://g.com")
        self.hook(story("hello", sender="63"))
        self.assertEqual(len(self.ig.messages()), 2)  # no keyword: not answered
        self.hook(story("link please", sender="63"))
        self.assertEqual(self.ig.messages()[-1]["message"]["attachment"]["payload"]["buttons"][0]["payload"], "GET|story:reply")
        self.hook({"entry": [{"id": "1789", "messaging": [{"sender": {"id": "63"}, "postback": {"payload": "GET|story:reply"}}]}]})
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Gated https://g.com"})
        # the story rule doesn't answer plain DMs
        self.hook(dm("link", sender="64"))
        self.assertFalse(any(m["recipient"] == {"id": "64"} for m in self.ig.messages()))
        # mentions: thank-you once a day
        store.redis("DEL", store.account_key("1789", "counts"))  # tests run with a 3-DM monthly limit
        self.put_rule("story:mention", keywords=[], require_follow=False, dm="Thanks {username}! 🙏")
        mention = {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "65"}, "message": {
            "mid": "mm", "attachments": [{"type": "story_mention", "payload": {"url": "https://x"}}]}}]}]}
        self.hook(mention)
        self.hook(mention)
        sent = [m for m in self.ig.messages() if m["recipient"] == {"id": "65"}]
        self.assertEqual(sent, [{"recipient": {"id": "65"}, "message": {"text": "Thanks fan! 🙏"}}])
        self.assertEqual(store.counts("1789").get("story_mentions"), 1)
        c = {x["username"]: x for x in self.c.get("/api/contacts").get_json()["contacts"]}
        self.assertIn("fan", c)

    def test_email_capture(self):
        self.login()
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", ask_email=True, dm="Guide https://g.com")
        self.hook(dm("GUIDE", sender="81"))
        self.assertIn("buttons", self.ig.messages()[-1]["message"]["attachment"]["payload"])  # button first
        tap = lambda p, who="81": {"entry": [{"id": "1789", "messaging": [{"sender": {"id": who}, "postback": {"payload": p}}]}]}
        self.hook(tap("GET|kw:GUIDE"))
        ask = self.ig.messages()[-1]["message"]
        self.assertIn("email", ask["text"])
        self.assertEqual(ask["quick_replies"][0]["payload"], "SKIPMAIL|kw:GUIDE|")
        self.hook(dm("hmm what", sender="81", mid="e1"))
        self.assertIn("doesn't look like an email", self.ig.messages()[-1]["message"]["text"])
        self.hook(dm("sure: Fan.Name@Gmail.com", sender="81", mid="e2"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Guide https://g.com"})
        c = self.c.get("/api/contacts").get_json()["contacts"][0]
        self.assertEqual(c["email"], "fan.name@gmail.com")
        # asked only once: next time the link comes straight away
        self.hook(tap("GET|kw:GUIDE"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Guide https://g.com"})
        # skip (optional email) delivers too; required email can't be skipped
        self.ig.calls.clear()
        store.redis("DEL", store.account_key("1789", "contacts"), store.account_key("1789", "counts"))
        self.hook(tap("GET|kw:GUIDE", who="82"))
        self.hook({"entry": [{"id": "1789", "messaging": [{"sender": {"id": "82"}, "message": {
            "mid": "q1", "text": "Skip", "quick_reply": {"payload": "SKIPMAIL|kw:GUIDE|"}}}]}]})
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Guide https://g.com"})
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", ask_email=True,
                      email_required=True, dm="Guide https://g.com")
        store.redis("DEL", store.account_key("1789", "contacts"))
        self.hook(tap("GET|kw:GUIDE", who="83"))
        self.assertNotIn("quick_replies", self.ig.messages()[-1]["message"])
        sent = len(self.ig.messages())
        self.hook(tap("SKIPMAIL|kw:GUIDE|", who="83"))
        self.assertEqual(len(self.ig.messages()), sent)

    def test_followup_offer(self):
        self.login()
        r = self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", dm="Guide https://g.com",
                          followup_on=True, followup_hours=3, followup_dm="Full pack ₹149 {username}",
                          followup_url="https://shop.com/p", followup_button="Buy now")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.put_rule("kw:X", followup_on=True, followup_dm="").status_code, 400)
        self.hook(dm("GUIDE", sender="91"))  # a follow-up needs the chat the button opens
        tap = {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "91"}, "postback": {"payload": "GET|kw:GUIDE"}}]}]}
        self.hook(tap)
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Guide https://g.com"})
        self.hook(tap)  # a second tap doesn't schedule a second follow-up
        self.assertEqual(len(store.redis("ZRANGEBYSCORE", store.FOLLOWUPS, "-inf", "+inf")), 1)
        self.assertEqual(engine.send_due_followups(), 0)  # not due yet
        later = engine.time.time() + 3 * 3600 + 5
        with mock.patch.object(engine.time, "time", lambda: later), mock.patch.object(store.time, "time", lambda: later):
            self.assertEqual(engine.send_due_followups(), 1)
        msg = self.ig.messages()[-1]["message"]["attachment"]["payload"]
        self.assertEqual(msg["text"], "Full pack ₹149 fan")
        self.assertEqual(msg["buttons"][0], {"type": "web_url", "title": "Buy now", "url": "https://shop.com/p"})
        self.assertEqual(store.counts("1789").get("followups_sent"), 1)
        # past Instagram's 24 hours: skipped
        store.schedule(0, {"acc": "1789", "igsid": "92", "key": "kw:GUIDE", "since": 1})
        sent = len(self.ig.messages())
        self.assertEqual(engine.send_due_followups(), 0)
        self.assertEqual(len(self.ig.messages()), sent)
        # the cron also sends them
        self.assertEqual(self.c.get("/cron/followups", headers={"Authorization": "Bearer cron"}).get_json(), {"sent": 0})

    def test_past_comments_and_retries(self):
        self.login()
        self.assertEqual(self.c.post("/api/reels/555/past-comments", json={}).status_code, 400)  # no automation yet
        self.put_rule("555", require_follow=False, comment_reply="Sent!", dm="Here https://x.com")
        stamp = lambda h: engine.datetime.fromtimestamp(engine.time.time() - h * 3600, engine.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S%z")
        self.ig.comments = [{"id": "p1", "text": "PROMPTS", "timestamp": stamp(5), "from": {"id": "11", "username": "a"}},
                            {"id": "p2", "text": "nice", "timestamp": stamp(5), "from": {"id": "12", "username": "b"}},
                            {"id": "p3", "text": "PROMPTS", "timestamp": stamp(24 * 8), "from": {"id": "13", "username": "c"}}]
        r = self.c.post("/api/reels/555/past-comments", json={}).get_json()
        self.assertEqual((r["sent"], r["too_old"], r["already_done_or_no_match"]), (1, 1, 1))
        self.assertEqual(self.ig.messages()[-1], {"recipient": {"comment_id": "p1"}, "message": {"text": "Here https://x.com"}})
        self.assertEqual(self.c.post("/api/reels/555/past-comments", json={}).get_json()["sent"], 0)  # never twice
        # Instagram refuses to open the chat: queued, then retried
        self.ig.fail_dm = True
        self.hook(comment("PROMPTS", cid="c9"))
        self.assertEqual(self.c.get("/api/retry").get_json(), {"waiting": 1})
        r = self.c.post("/api/retry", json={}).get_json()
        self.assertEqual((r["sent"], r["still_failing"], r["waiting"]), (0, 1, 1))
        self.ig.fail_dm = False
        store.redis("DEL", store.account_key("1789", "counts"))  # tests run with a 3-DM monthly limit
        r = self.c.post("/api/retry", json={}).get_json()
        self.assertEqual((r["sent"], r["waiting"]), (1, 0))
        self.assertEqual(self.ig.messages()[-1]["recipient"], {"comment_id": "c9"})
        # too old to retry: dropped
        engine.add_retry(store.load_account("1789"), "old", {"key": "555", "media_id": "555", "username": "z", "text": "x", "at": 1})
        self.assertEqual(self.c.post("/api/retry", json={}).get_json()["expired"], 1)

    def test_dm_blocked_reply_is_off_by_default(self):
        """Their settings refuse our DM: by default the usual public reply goes out, nothing new."""
        self.login()
        self.put_rule("555", require_follow=False, comment_reply="Sent!", dm="Here https://x.com")
        self.ig.fail_dm, self.ig.fail_sub = True, 1545133
        self.hook(comment("PROMPTS", cid="b0"))
        self.assertEqual([r["message"] for r in self.ig.replies()], ["@fan Sent!"])

    def test_dm_blocked_by_their_settings(self):
        """Their settings refuse our DM: a public reply asks them to follow + DM, and any DM from them starts the flow."""
        self.enterContext(mock.patch.object(engine, "BLOCKED_REPLY_ON", True))
        self.login()
        self.put_rule("555", require_follow=False, comment_reply="Sent!", dm="Here https://x.com")
        self.ig.fail_dm, self.ig.fail_sub = True, 1545133
        self.hook(comment("PROMPTS", cid="b1"))
        replies = [r["message"] for r in self.ig.replies()]
        self.assertEqual(len(replies), 1)  # no "Sent!" on top
        self.assertIn("follow karke", replies[0]); self.assertIn('"PROMPTS"', replies[0]); self.assertIn("@fan", replies[0])
        self.assertEqual(self.c.get("/api/retry").get_json(), {"waiting": 0})  # not retried: it can't work
        a = self.c.get("/api/activity").get_json()
        self.assertEqual([x["status"] for x in a if x["action"] == "dm"], ["not_sent"])
        self.ig.fail_dm = False
        n = len(self.ig.messages())
        self.hook(dm("hello"))  # no keyword, but we asked them to DM us
        self.assertEqual(self.ig.messages()[n]["message"], {"text": "Here https://x.com"})
        n = len(self.ig.messages())
        self.hook(dm("hello again", mid="m2"))  # only once
        self.assertFalse(any(m["message"] == {"text": "Here https://x.com"} for m in self.ig.messages()[n:]))

    def test_replies_on_all_automations(self):
        """One tap puts the same comment replies on every automation that replies to comments; nothing else changes."""
        self.login()
        self.put_rule("555")
        self.put_rule("kw:GUIDE", keywords=["GUIDE"])
        self.put_rule("kw:DMONLY", keywords=["DMONLY"], comments=False)
        self.put_rule("556", replies_on=False, comment_reply="")
        self.put_rule("story:reply", keywords=[], comment_reply="")
        self.assertEqual(self.c.post("/api/rules/replies-all", json={"comment_reply": " \n "}).status_code, 400)
        r = self.c.post("/api/rules/replies-all", json={"comment_reply": "@{username} One\n@{username} Two"}).get_json()
        self.assertEqual(r["updated"], 2)
        reels = self.c.get("/api/rules").get_json()["reels"]
        self.assertEqual(reels["555"]["comment_reply"], "@{username} One\n@{username} Two")
        self.assertEqual(reels["kw:GUIDE"]["comment_reply"], "@{username} One\n@{username} Two")
        self.assertEqual(reels["555"]["dm"], "Here you go https://x.com")
        self.assertNotIn("One", reels["kw:DMONLY"].get("comment_reply", ""))
        self.assertNotIn("One", reels["556"].get("comment_reply", ""))
        self.assertNotIn("One", reels["story:reply"].get("comment_reply", ""))
        page = self.c.get("/app/automations").get_data(as_text=True)
        self.assertIn("data-repall", page); self.assertIn("data-repdef", page)

    def test_typed_reply_instead_of_tapping_the_button(self):
        """They answer our button DM with "Hy" instead of tapping: treated as the tap, once; a tap first means no repeat."""
        self.login()
        self.put_rule("555", require_follow=True, comment_reply="", dm="Here https://x.com")
        self.hook(comment("PROMPTS", cid="t1"))
        self.assertEqual(self.ig.messages()[-1]["recipient"], {"comment_id": "t1"})
        n = len(self.ig.messages())
        self.hook(dm("Hy", mid="m0"))  # already a follower: the link goes out
        self.assertIn("x.com", json.dumps(self.ig.messages()[n:]))
        self.put_rule("556", require_follow=True, comment_reply="", dm="Here https://x.com")
        self.hook(comment("PROMPTS", cid="t1b", media="556"))
        self.ig.follows = False
        n = len(self.ig.messages())
        self.hook(dm("Hy"))
        self.assertIn("Follow me first", self.ig.messages()[n]["message"]["attachment"]["payload"]["text"])
        self.ig.follows = True
        n = len(self.ig.messages())
        self.hook(dm("hello", mid="m2"))  # only once: later chat goes to the normal inbox flow
        self.assertFalse(any("x.com" in json.dumps(m["message"]) for m in self.ig.messages()[n:]))
        # they tapped first, then typed: nothing extra
        self.put_rule("557", require_follow=True, comment_reply="", dm="Here https://x.com")
        self.hook(comment("PROMPTS", cid="t2", media="557"))
        tap = {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "88"}, "postback": {"payload": "GET|557|557"}}]}]}
        self.hook(tap)
        n = len(self.ig.messages())
        self.hook(dm("thanks", mid="m3"))
        self.assertFalse(any("x.com" in json.dumps(m["message"]) for m in self.ig.messages()[n:]))

    def test_direct_dm_keeps_its_link_buttons(self):
        """No opening button: the comment's one private reply is the final DM itself, with its link buttons."""
        self.login()
        self.put_rule("555", require_follow=False, comment_reply="Sent!", dm="Hi {username}! Here's the link",
                      dm_button_text="Get guide", dm_button_url="https://x.com/g",
                      dm_buttons_more=[{"text": "Shop", "url": "https://x.com/s"}])
        self.hook(comment("PROMPTS", cid="d1"))
        msg = self.ig.messages()[-1]
        self.assertEqual(msg["recipient"], {"comment_id": "d1"})
        buttons = msg["message"]["attachment"]["payload"]["buttons"]
        self.assertEqual([b["title"] for b in buttons], ["Get guide", "Shop"])
        self.assertTrue(all(b["type"] == "web_url" for b in buttons))

    def test_phone_capture(self):
        for text, want in [("98765 43210", "+919876543210"), ("my no is +91-98765-43210", "+919876543210"),
                           ("09876543210", "+919876543210"), ("+44 7700 900123", "+447700900123"),
                           ("12345", ""), ("call me", ""), ("1234567890", "")]:
            self.assertEqual(engine.parse_phone(text), want, text)
        self.login()
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", ask_email=True,
                      ask_phone=True, phone_required=True, dm="Guide https://g.com")
        tap = lambda p, who="71": {"entry": [{"id": "1789", "messaging": [{"sender": {"id": who}, "postback": {"payload": p}}]}]}
        self.hook(tap("GET|kw:GUIDE"))
        self.assertIn("email", self.ig.messages()[-1]["message"]["text"])
        # skip the email: the phone is asked next, and it's required (no Skip button)
        self.hook(tap("SKIPMAIL|kw:GUIDE|"))
        ask = self.ig.messages()[-1]["message"]
        self.assertIn("WhatsApp", ask["text"])
        self.assertNotIn("quick_replies", ask)
        self.hook(dm("abc", sender="71", mid="p0"))
        self.assertIn("doesn't look like a phone number", self.ig.messages()[-1]["message"]["text"])
        self.hook(dm("98765 43210", sender="71", mid="p1"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Guide https://g.com"})
        c = self.c.get("/api/contacts").get_json()["contacts"][0]
        self.assertEqual((c["phone"], c["email"]), ("+919876543210", ""))
        self.assertIn("+919876543210", self.c.get("/api/contacts.csv").get_data(as_text=True))
        sent = len(self.ig.messages())
        self.hook(tap("SKIPPHONE|kw:GUIDE|", who="72"))  # a required phone can't be skipped
        self.assertEqual(len(self.ig.messages()), sent)
        # both given in a row: email, then phone, then the link
        store.redis("DEL", store.account_key("1789", "contacts"), store.account_key("1789", "counts"))
        self.hook(tap("GET|kw:GUIDE", who="73"))
        self.hook(dm("me@x.com", sender="73", mid="p2"))
        self.assertIn("WhatsApp", self.ig.messages()[-1]["message"]["text"])
        self.hook(dm("+91 91234 56789", sender="73", mid="p3"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Guide https://g.com"})
        self.assertEqual(store.counts("1789").get("phones"), 1)

    def test_chat_menu(self):
        self.login()
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", dm="Guide https://g.com")
        bad = self.c.put("/api/ice", json={"enabled": True, "items": [{"question": "Price?", "answer": ""}]})
        self.assertEqual(bad.status_code, 400)
        r = self.c.put("/api/ice", json={"enabled": True, "items": [
            {"question": "How do I buy?", "answer": "Here {username}: https://shop.com"},
            {"question": "Free guide?", "answer": "", "rule": "kw:GUIDE"}, {"question": "", "answer": "x"}]}).get_json()
        self.assertEqual(len(r["items"]), 2)
        profile = [c for c in self.ig.calls if c[1].endswith("/me/messenger_profile")][-1][2]
        self.assertEqual(profile["ice_breakers"][0]["call_to_actions"][1], {"question": "Free guide?", "payload": "ICE|1"})
        tap = lambda p: {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "41"}, "postback": {"payload": p}}]}]}
        self.hook(tap("ICE|0"))
        self.assertEqual(self.ig.messages()[-1], {"recipient": {"id": "41"}, "message": {"text": "Here fan: https://shop.com"}})
        self.hook(tap("ICE|1"))
        self.assertEqual(self.ig.messages()[-1]["message"], {"text": "Guide https://g.com"})
        self.hook(tap("ICE|9"))  # unknown question: nothing
        self.assertEqual(len(self.ig.messages()), 2)
        deleted = []
        with mock.patch.object(engine.requests, "delete", lambda url, **k: deleted.append((url, k.get("json"))) or Resp({})):
            self.assertFalse(self.c.put("/api/ice", json={"enabled": False, "items": []}).get_json()["enabled"])
        self.assertEqual(deleted[0][1], {"platform": "instagram", "fields": ["ice_breakers"]})

    def test_comment_guard(self):
        self.login()
        self.put_rule("555")
        self.c.put("/api/guard", json={"enabled": True, "links": True, "words": "cheap followers, crypto"})
        self.assertEqual(self.c.post("/api/guard/test", json={"text": "Buy CHEAP followers!!"}).get_json()["reason"],
                         'blocked word "cheap followers"')
        self.assertEqual(self.c.post("/api/guard/test", json={"text": "visit mysite.xyz"}).get_json()["reason"], "link")
        self.assertEqual(self.c.post("/api/guard/test", json={"text": "great reel"}).get_json()["reason"], "")
        self.hook(comment("PROMPTS crypto giveaway", cid="g1"))
        hide = [c for c in self.ig.calls if c[1].endswith("/g1")]
        self.assertEqual(hide[0][0], "POST")
        self.assertEqual(self.ig.messages(), [])  # hidden comments don't get the automation
        self.hook({"entry": [{"id": "1789", "changes": [{"field": "comments", "value": {
            "id": "g2", "text": "DM me www.spam.com", "parent_id": "g0", "from": {"id": "8", "username": "spammer"}, "media": {"id": "555"}}}]}]})
        self.assertTrue(any(c[1].endswith("/g2") for c in self.ig.calls))  # replies in threads are guarded too
        g = self.c.get("/api/guard").get_json()
        self.assertEqual((g["total"], g["hidden"][0]["username"]), (2, "spammer"))
        self.hook(comment("PROMPTS", cid="g3"))
        self.assertEqual(len(self.ig.messages()), 1)  # normal comments still work

    def test_giveaway(self):
        self.login()
        self.assertEqual(self.c.get("/app/giveaway").status_code, 200)
        self.ig.comments = [{"id": f"w{i}", "text": t, "from": {"id": str(i), "username": u}}
                            for i, (u, t) in enumerate([("a", "WIN @x @y"), ("a", "WIN again @x @y"), ("b", "win @x"),
                                                        ("c", "nice"), ("creator", "WIN @x @y"), ("d", "WIN @p @q")])]
        r = self.c.post("/api/giveaway", json={"media_id": "555", "keyword": "WIN", "min_mentions": 2, "winners": 5,
                                               "exclude": "d"}).get_json()
        self.assertEqual((r["entries"], [w["username"] for w in r["winners"]]), (1, ["a"]))  # one entry each, own account out
        r = self.c.post("/api/giveaway", json={"media_id": "555", "winners": 2}).get_json()
        self.assertEqual((r["entries"], len(r["winners"])), (4, 2))
        store.save_contact("1789", {"username": "b", "followed": True})
        r = self.c.post("/api/giveaway", json={"media_id": "555", "followed_only": True}).get_json()
        self.assertEqual([w["username"] for w in r["winners"]], ["b"])
        self.assertEqual(len(self.c.get("/api/giveaway").get_json()["history"]), 3)
        res = self.c.post("/api/giveaway/announce", json={"winners": r["winners"], "reply": "Congrats @{username}!",
                                                           "dm": "You won {username}"}).get_json()["results"]
        self.assertEqual(res, [{"username": "b", "reply": "ok", "dm": "ok"}])
        self.assertEqual(self.ig.messages()[-1], {"recipient": {"comment_id": "w2"}, "message": {"text": "You won b"}})

    def test_automation_schedule(self):
        self.login()
        now = int(engine.time.time())
        self.assertEqual(self.put_rule("555", starts_at=now + 100, ends_at=now + 50).status_code, 400)
        self.put_rule("555", comment_reply="", require_follow=False, starts_at=now + 3600)  # not started yet
        self.hook(comment("PROMPTS", cid="s1"))
        self.assertEqual(self.ig.messages(), [])
        self.put_rule("555", comment_reply="", require_follow=False, starts_at=now - 60, ends_at=now + 3600)  # running
        self.hook(comment("PROMPTS", cid="s2"))
        self.assertEqual(len(self.ig.messages()), 1)
        self.put_rule("555", comment_reply="", require_follow=False, ends_at=now - 1)  # ended
        self.hook(comment("PROMPTS", cid="s3"))
        self.assertEqual(len(self.ig.messages()), 1)
        self.assertEqual(store.load_rules("1789")["reels"]["555"]["ends_at"], now - 1)

    def test_ab_test_first_dm(self):
        self.login()
        self.put_rule("555", comment_reply="", require_follow=True, opening_dm="Version A text", opening_dm_b="Version B text")
        tap = lambda p, who: {"entry": [{"id": "1789", "messaging": [{"sender": {"id": who}, "postback": {"payload": p}}]}]}
        with mock.patch.object(engine.random, "random", lambda: 0.9):  # B
            self.hook(comment("PROMPTS", cid="ab1"))
        first = self.ig.messages()[-1]["message"]["attachment"]["payload"]
        self.assertEqual(first["text"], "Version B text")
        payload = first["buttons"][0]["payload"]
        self.assertEqual(payload, "GET|555|555|B")
        self.hook(tap(payload, "51"))  # follows (fake) → link
        self.hook(tap(payload, "51"))  # a second tap isn't counted twice
        with mock.patch.object(engine.random, "random", lambda: 0.1):  # A
            self.hook(comment("PROMPTS", cid="ab2"))
        self.assertEqual(self.ig.messages()[-1]["message"]["attachment"]["payload"]["text"], "Version A text")
        st = self.c.get("/api/ab").get_json()["555"]
        self.assertEqual((st["sent_A"], st["sent_B"], st["tap_B"], st["link_B"]), (1, 1, 1, 1))
        self.assertNotIn("tap_A", st)
        # changing a version starts a fresh test
        self.put_rule("555", comment_reply="", opening_dm="Version A text", opening_dm_b="New B")
        self.assertEqual(self.c.get("/api/ab").get_json()["555"], {})
        # without version B there's no test and the payload stays as before
        self.put_rule("555", comment_reply="", opening_dm="Only A", opening_dm_b="")
        self.hook(comment("PROMPTS", cid="ab3"))
        self.assertEqual(self.ig.messages()[-1]["message"]["attachment"]["payload"]["buttons"][0]["payload"], "GET|555|555")
        self.assertEqual(self.c.get("/api/ab").get_json(), {})

    def test_week_summary(self):
        self.login()
        store.count("1789", "links_sent", 3)
        store.count("1789", f"dms:{engine.month()}")  # monthly counters aren't split by day
        old = store.account_key("1789", f"day:{store.day_str(8)}")
        store.redis("HINCRBY", old, "links_sent", 6)
        w = self.c.get("/api/week").get_json()
        self.assertEqual((w["this_week"]["links_sent"], w["last_week"]["links_sent"]), (3, 6))
        self.assertEqual(len(w["daily"]), 14)
        self.assertEqual(w["daily"][-1]["date"], store.day_str())
        self.c.post("/api/disconnect", json={})
        self.assertIsNone(store.redis("HGET", old, "links_sent"))

    def test_onboarding_checklist(self):
        self.login()
        o = self.c.get("/api/onboarding").get_json()
        state = {s["id"]: s["done"] for s in o["steps"]}
        self.assertEqual((state["connect"], state["automation"], state["test"], o["hidden"]), (True, False, False, False))
        self.put_rule("555", require_follow=False, comment_reply="")
        self.hook(comment("PROMPTS"))
        o = self.c.post("/api/onboarding", json={"done": "bio"}).get_json()
        state = {s["id"]: s["done"] for s in o["steps"]}
        self.assertEqual((state["automation"], state["test"], state["bio"]), (True, True, True))
        self.assertTrue(self.c.post("/api/onboarding", json={"dismissed": True}).get_json()["hidden"])
        self.assertIn('id="onb"', self.c.get("/app").get_data(as_text=True))

    def test_team_access(self):
        self.login()
        self.assertEqual(self.c.post("/api/team", json={"name": "", "role": "manager"}).status_code, 400)
        m = self.c.post("/api/team", json={"name": "Riya", "role": "manager"}).get_json()
        v = self.c.post("/api/team", json={"name": "Aman", "role": "viewer"}).get_json()
        path = lambda link: "/join/" + link.rsplit("/join/", 1)[1]
        owner = self.c
        # the manager joins in their own browser
        mgr = saas.app.test_client()
        self.assertIn("Join @creator", mgr.get(path(m["link"])).get_data(as_text=True))  # GET doesn't use the invite
        self.assertEqual(mgr.post(path(m["link"])).status_code, 302)
        self.assertEqual(saas.app.test_client().post(path(m["link"])).status_code, 404)  # one time only
        self.assertIn("Manager access", mgr.get("/app").get_data(as_text=True))
        self.assertEqual(mgr.put("/api/rules/555", json={"enabled": True, "keywords": ["X"], "dm": "hi"}).status_code, 200)
        for method, url in (("post", "/api/disconnect"), ("get", "/api/team"), ("post", "/api/mcp-key")):
            self.assertEqual(getattr(mgr, method)(url, json={}).status_code, 403, url)
        # the viewer can look but not change
        view = saas.app.test_client()
        view.post(path(v["link"]))
        self.assertEqual(view.get("/api/rules").status_code, 200)
        self.assertEqual(view.put("/api/rules/555", json={"enabled": False, "dm": "x"}).status_code, 403)
        self.assertIn("view-only", view.get("/app").get_data(as_text=True))
        # removing someone logs them out
        owner.delete(f"/api/team/{m['member']['id']}", json={})
        self.assertEqual(mgr.get("/api/rules").status_code, 401)
        self.assertEqual([x["name"] for x in owner.get("/api/team").get_json()["team"]], ["Aman"])
        self.assertEqual(owner.get("/app/settings").status_code, 200)

    def test_pro_plan_limits(self):
        acc = {"id": "1", "plan": "pro"}
        self.assertEqual(engine.monthly_limit(acc), 0)  # no ReplyInbox DM limit
        self.assertEqual(engine.monthly_limit({"id": "1"}), 3)  # free (tests run with FREE_MONTHLY_DMS=3)
        self.assertEqual(engine.monthly_limit({"id": "1", "plan": "pro", "dm_limit": 50}), 50)
        html = self.c.get("/").get_data(as_text=True)
        self.assertIn('property="og:image" content="http://localhost/static/og.png"', html)
        self.assertEqual(self.c.get("/static/og.png").status_code, 200)
        for text in ("₹149", "₹199", "₹599", "₹2,000", "₹5,999", 'data-usd="$9"', 'data-usd-m="$19"', "MOST POPULAR", "300 DMs every month", "25 AI replies", "AI DM agent",
                     "Giveaway picker", "Connect ChatGPT &amp; Claude (MCP)", "No fee"):
            self.assertIn(text, html)

    def test_connect_ai_tab(self):
        import plans
        self.login()
        page = self.c.get("/app/ai").get_data(as_text=True)
        for x in ("ChatGPT", "Claude Code", "Cursor", "Gemini CLI", "mcp-remote", 'href="/app/ai" data-nav="ai"', "Create AI link"):
            self.assertIn(x, page)
        self.assertIn('href="/app/ai"', self.c.get("/app/settings").get_data(as_text=True))
        with mock.patch.object(plans, "LOCKS_ON", False):
            d = self.c.post("/api/mcp-key", json={}).get_json()
        self.assertTrue(d["url"].endswith("/mcp?key=" + d["key"]))
        # ChatGPT and claude.ai send the key inside the URL (no header)
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                             "clientInfo": {"name": "openai-mcp", "version": "1"}}}
        with mock.patch.object(plans, "LOCKS_ON", False):
            r = saas.app.test_client().post("/mcp?key=" + d["key"], json=init)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("Connect AI", saas.app.test_client().post("/mcp", json=init).get_json()["error"])

    def test_referral_sticks_across_browsers(self):
        """The invite counts when Instagram is connected from another browser, after signing out, or when typed in."""
        self.login()  # @creator, om@example.com: the referrer
        me_id = users.by_email("om@example.com")["id"]
        self.c.post("/logout")
        friend_me = lambda n: {"id": f"asid{n}", "user_id": str(4000 + n), "username": f"friend{n}", "name": "F",
                               "profile_picture_url": "", "followers_count": 1}
        # 1. link opened and signed in in Instagram's browser, Instagram connected later in Chrome
        insta, chrome = saas.app.test_client(), saas.app.test_client()
        insta.get("/r/creator")
        self.signin(insta, "a@example.com")
        self.ig.me = friend_me(1)
        self.login(chrome, "a@example.com")
        self.assertEqual(users.by_email("a@example.com").get("referred_by"), me_id)
        # 2. link opened, then signed out and back in (the session is cleared, the 60-day cookie isn't)
        b = saas.app.test_client()
        b.get("/r/creator")
        with b.session_transaction() as sess:
            sess.clear()
        self.ig.me = friend_me(2)
        self.login(b, "b@example.com")
        self.assertEqual(users.by_email("b@example.com").get("referred_by"), me_id)
        # 3. no link at all: typed on the Connect page
        c = saas.app.test_client()
        self.signin(c, "c@example.com")
        self.assertIn("Invited by a creator?", c.get("/connect").get_data(as_text=True))
        self.assertEqual(c.post("/api/invited-by", json={"username": "nobody.here"}).status_code, 400)
        self.assertEqual(c.post("/api/invited-by", json={"username": "@Creator"}).get_json(), {"ok": True, "username": "creator"})
        self.assertIn("Invited by <b id=\"invName\">@creator</b>", c.get("/connect").get_data(as_text=True))
        self.ig.me = friend_me(3)
        self.login(c, "c@example.com")
        self.assertEqual(users.by_email("c@example.com").get("referred_by"), me_id)
        self.assertEqual(c.post("/api/invited-by", json={"username": "creator"}).status_code, 400)  # too late now
        self.assertEqual(len(users.get(me_id)["ref_signups"]), 3)
        # nobody can refer themselves
        self.c.post("/logout")
        self.signin(self.c, "om@example.com")
        self.assertNotIn("Invited by a creator?", self.c.get("/connect").get_data(as_text=True))

    def test_referrals(self):
        import referrals
        import users
        self.login()  # @creator, om@example.com
        r = self.c.get("/api/refer").get_json()
        self.assertTrue(r["link"].endswith("/r/creator"))
        self.assertEqual((r["signups"], r["to_next"], r["pct"]), (0, 10, 20))
        self.assertEqual(self.c.get("/app/refer").status_code, 200)
        me_id = users.by_email("om@example.com")["id"]
        creator_me = self.ig.me
        self.c.post("/logout")
        # a new creator follows the invite link, signs in and connects Instagram: one sign-up, no free Pro any more
        self.ig.calls.clear()
        self.ig.me = {"id": "asid2", "user_id": "2002", "username": "friend.creates", "name": "F", "profile_picture_url": "", "followers_count": 10}
        new = saas.app.test_client()
        new.get("/r/creator")
        self.assertIn("@creator invited you", new.get("/").get_data(as_text=True))
        self.login(new, "friend@example.com")
        friend = users.by_email("friend@example.com")
        self.assertEqual(friend["referred_by"], me_id)
        self.assertFalse(store.is_pro(store.load_account("2002")))
        me = users.get(me_id)
        self.assertEqual([x["username"] for x in me["ref_signups"]], ["friend.creates"])
        # connecting again (or another account) doesn't count twice; nor does inviting yourself
        new.get("/r/creator")
        self.connect_ig(new)
        self.assertEqual(len(users.get(me_id)["ref_signups"]), 1)
        self.assertIsNone(referrals.record_signup(users.get(me_id), "creator"))
        # 10 sign-ups: one free month of Creator for every Instagram account of the referrer, no money
        for i in range(9):
            u = users.create(f"f{i}@example.com")
            self.assertIsNotNone(referrals.record_signup(u, "creator", f"f{i}"))
        me = users.get(me_id)
        self.assertEqual((me["ref_months"], me.get("earnings", [])), (1, []))
        self.assertEqual(users.current_plan(me), "creator")
        self.assertEqual(billing.plans.plan_of(store.load_account("1789")), "creator")
        # a referrer on a paid plan gets the free month too, queued after the paid period ends
        users.set_plan(users.get(me_id), "pro")
        me = users.get(me_id)
        me["plan_until"] = int(time.time()) + 10 * 86400
        users.save(me)
        for i in range(10):
            referrals.record_signup(users.create(f"g{i}@example.com"), "creator")
        me = users.get(me_id)
        self.assertEqual((me["ref_months"], me.get("earnings", [])), (2, []))
        self.assertGreaterEqual(me["bonus_until"], me["plan_until"] + 29 * 86400)
        # the friend pays monthly: no commission; yearly: 20% to the referrer, once
        store.set_json("s:order:order_M", {"id": "order_M", "user": friend["id"], "plan": "pro", "period": "month", "amount": 599,
                                           "receipt": "r", "status": "created", "created": int(time.time())})
        billing.activate("order_M", "pay_M")
        self.assertEqual(users.get(me_id).get("earnings", []), [])
        store.set_json("s:order:order_F", {"id": "order_F", "user": friend["id"], "plan": "pro", "period": "year", "amount": 5999,
                                           "receipt": "r", "status": "created", "created": int(time.time())})
        billing.activate("order_F", "pay_F")
        billing.activate("order_F", "pay_F")
        me = users.get(me_id)
        comm = [e for e in me["earnings"] if e["kind"] == "commission"]
        self.assertEqual([(e["amount"], e["commission"], e["from"]) for e in comm], [(5999, 1200, "fr•••@example.com")])
        self.assertEqual(referrals.balance(me)["available"], 1200)
        me["earnings"][0]["commission"] = 300  # pretend it was a smaller plan, to check the ₹500 minimum
        users.save(me)
        # withdraw: needs a UPI ID and ₹500
        self.ig.me = creator_me
        self.login()
        self.assertEqual(self.c.post("/api/refer/payout", json={}).status_code, 400)
        self.assertEqual(self.c.put("/api/refer/upi", json={"upi": "not a upi"}).status_code, 400)
        self.assertEqual(self.c.put("/api/refer/upi", json={"upi": "om@okaxis"}).get_json()["upi"], "om@okaxis")
        self.assertIn("from ₹500", self.c.post("/api/refer/payout", json={}).get_json()["error"])
        me = users.get(me_id)
        me["earnings"].insert(0, {"id": "x", "kind": "commission", "amount": 2000, "commission": 400, "plan": "pro", "at": 1, "from": "x"})
        users.save(me)
        p = self.c.post("/api/refer/payout", json={}).get_json()["payout"]
        self.assertEqual((p["amount"], p["upi"], p["status"]), (700, "om@okaxis", "requested"))
        self.assertEqual(self.c.get("/api/refer").get_json()["available"], 0)
        # the team marks it paid on /owner
        h = {"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}
        self.assertIn("om@okaxis", self.c.get("/owner", headers=h).get_data(as_text=True))
        self.assertEqual(self.c.post("/owner/payout", json={"user": me_id, "id": p["id"]}).status_code, 401)
        self.assertEqual(self.c.post("/owner/payout", headers=h, json={"user": me_id, "id": p["id"]}).get_json()["payout"]["status"], "paid")
        r = self.c.get("/api/refer").get_json()
        self.assertEqual((r["paid"], r["requested"], r["payouts"][0]["status"]), (700, 0, "paid"))

    def test_bio_signup_form(self):
        self.login()
        self.c.put("/api/page", json={"items": [{"type": "link", "title": "Site", "url": "https://x.com"}],
                                      "signup": {"enabled": True, "ask": "both", "title": "Free guide", "link": "https://g.com"}})
        html = self.c.get("/creator").get_data(as_text=True)
        self.assertIn("Free guide", html)
        self.assertIn('name="phone"', html)
        fan = saas.app.test_client()
        r = fan.post("/creator/join", data={"email": "nope", "phone": "98765 43210"})
        self.assertIn("error=invalid", r.location)
        r = fan.post("/creator/join", data={"email": "Fan@Mail.com", "phone": "98765 43210", "instagram": "@fan.page"})
        self.assertIn("joined=1", r.location)
        self.assertIn("https://g.com", fan.get("/creator?joined=1").get_data(as_text=True))
        c = {x["username"]: x for x in self.c.get("/api/contacts").get_json()["contacts"]}
        self.assertEqual((c["fan.page"]["email"], c["fan.page"]["phone"], c["fan.page"]["source"]), ("fan@mail.com", "+919876543210", "bio_page"))
        self.assertIn("slow", fan.post("/creator/join", data={"email": "b@b.com", "phone": "9876543211"}).location)  # one per minute
        self.assertIn("joined=1", fan.post("/creator/join", data={"website": "spam"}).location)  # bots are silently ignored
        self.assertEqual(self.c.get("/api/page").get_json()["signups"], 1)
        self.c.put("/api/page", json={"signup": {"enabled": False}})
        self.assertEqual(fan.post("/creator/join", data={"email": "c@c.com"}).status_code, 404)

    def test_copy_automation(self):
        self.login()
        self.put_rule("555", keywords=["PROMPTS"], dm="Prompts https://p.com", followup_on=True, followup_dm="Offer")
        self.put_rule("777", keywords=["OTHER"], dm="Keep me")
        r = self.c.post("/api/rules/555/copy", json={"targets": ["777", "888", "kw:GUIDE", "bad key"]}).get_json()
        self.assertEqual((r["copied"], r["skipped"]), (["888", "kw:GUIDE"], ["777"]))
        reels = r["rules"]["reels"]
        self.assertEqual((reels["888"]["dm"], reels["888"]["followup_dm"]), ("Prompts https://p.com", "Offer"))
        self.assertEqual(reels["kw:GUIDE"]["keywords"], ["GUIDE"])
        self.assertEqual(reels["777"]["dm"], "Keep me")
        r = self.c.post("/api/rules/555/copy", json={"targets": ["777"], "replace": True}).get_json()
        self.assertEqual(r["rules"]["reels"]["777"]["dm"], "Prompts https://p.com")
        self.assertEqual(self.c.post("/api/rules/999/copy", json={"targets": ["1"]}).status_code, 404)

    def test_scheduled_posts(self):
        import scheduler
        import videos
        self.login()
        self.assertEqual(self.c.get("/app/schedule").status_code, 302)  # not for everyone until Meta approves posting
        self.assertEqual(self.c.get("/api/schedule").status_code, 403)
        env = mock.patch.dict(os.environ, {"SCHEDULE_ACCOUNTS": "@Creator"})
        env.start()
        self.addCleanup(env.stop)
        self.assertEqual(self.c.get("/app/schedule").status_code, 200)
        self.assertFalse(self.c.get("/api/schedule").get_json()["can_publish"])
        # the normal login never asks for posting; "Allow posting" does
        self.assertNotIn("content_publish", self.c.get("/login").location)
        r = self.c.get("/login?publish=1")
        self.assertIn("instagram_business_content_publish", parse_qs(urlparse(r.location).query)["scope"][0])
        self.c.get("/auth/callback?code=abc&state=" + parse_qs(urlparse(r.location).query)["state"][0])
        self.assertTrue(self.c.get("/api/schedule").get_json()["can_publish"])

        def photo(fid, name="p.jpg"):
            store.set_json(f"s:file:{fid}", {"id": fid, "acc": "1789", "name": name, "size": 9, "type": "image/jpeg",
                                              "blob": f"https://b.private.blob.vercel-storage.com/{fid}", "created": 1})
            return f"/f/{fid}/{name}"
        later = int(time.time()) + 3600
        dm = {"on": True, "keywords": ["GUIDE"], "comment_reply": "Check DMs", "dm": "Here https://g.com", "opening_dm": "Hey {username}!",
              "dm_button_text": "One", "dm_button_url": "https://a.com", "dm_buttons_more": [{"text": "Two", "url": "https://b.com"}],
              "button_text": "Send it", "ask_email": True, "email_dm": "Your email?", "once_per_person": True, "tags": "launch", "evil": "x"}
        bad = [({"kind": "carousel", "photos": [photo("aaaaaa1")], "at": later}, "2 to 10"),
               ({"kind": "photo", "photos": [photo("bbbbbb1", "p.png")], "at": later}, "JPEG"),
               ({"kind": "photo", "photos": ["/f/nope12/x.jpg"], "at": later}, "missing"),
               ({"kind": "photo", "photos": [photo("aaaaaa1")], "at": 1000}, "passed"),
               ({"kind": "photo", "photos": [photo("aaaaaa1")], "at": later, "caption": "#a " * 31}, "hashtags"),
               ({"kind": "photo", "photos": [photo("aaaaaa1")], "at": later, "auto_dm": {"on": True, "dm": ""}}, "Auto DM"),
               ({"kind": "reel", "video": "nope", "at": later}, "video")]
        for body, words in bad:
            r = self.c.post("/api/schedule", json=body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(words, r.get_json()["error"])

        r = self.c.post("/api/schedule", json={"kind": "photo", "photos": [photo("aaaaaa1")], "at": later, "caption": "Comment GUIDE", "auto_dm": dm})
        self.assertEqual(r.status_code, 200, r.get_json())
        post = r.get_json()["post"]
        self.assertEqual((post["status"], post["photos"]), ("scheduled", ["/f/aaaaaa1/p.jpg"]))
        self.assertEqual(scheduler.run_due(store.load_account, saas.publish_auto_dm), 0)  # not yet
        r = self.c.put(f"/api/schedule/{post['id']}", json={"kind": "photo", "photos": [photo("aaaaaa1")], "at": later + 60, "caption": "Edited", "auto_dm": dm})
        self.assertEqual(r.get_json()["post"]["caption"], "Edited")
        self.assertEqual(self.c.post(f"/hooks/publish/{post['id']}?sig=wrong").status_code, 403)
        p = store.get_json(f"s:post:{post['id']}")
        p["at"] = int(time.time()) - 5
        scheduler.put({"id": "1789"}, p)
        self.assertEqual(self.c.post(f"/hooks/publish/{post['id']}?sig={scheduler.hook_sig(post['id'])}").status_code, 200)
        posts = self.c.get("/api/schedule").get_json()["posts"]
        self.assertEqual((posts[0]["status"], posts[0]["media_id"], posts[0]["error"]), ("published", "18000001", ""))
        made = [c for c in self.ig.calls if c[1].endswith("/me/media")]
        self.assertTrue(made[0][2]["image_url"].endswith("/f/aaaaaa1/p.jpg"))
        self.assertEqual(made[0][2]["caption"], "Edited")
        self.assertIn({"creation_id": "x"}, [c[2] for c in self.ig.calls if c[1].endswith("/me/media_publish")])
        rule = self.c.get("/api/rules").get_json()["reels"]["18000001"]  # Auto DM is on the new post
        self.assertEqual((rule["keywords"], rule["dm"], rule["label"]), (["GUIDE"], "Here https://g.com", "Edited"))
        self.assertEqual((rule["opening_dm"], rule["button_text"], rule["ask_email"], rule["once_per_person"], rule["tags"]),
                         ("Hey {username}!", "Send it", True, True, "launch"))  # every Auto DM option carries over
        self.assertEqual(rule["dm_buttons_more"], [{"text": "Two", "url": "https://b.com"}])
        self.assertNotIn("evil", store.get_json(f"s:post:{post['id']}")["auto_dm"])
        self.assertEqual(self.c.put(f"/api/schedule/{post['id']}", json={}).status_code, 409)  # already out
        published = len([c for c in self.ig.calls if c[1].endswith("/media_publish")])
        scheduler.run_due(store.load_account, saas.publish_auto_dm)
        self.assertEqual(len([c for c in self.ig.calls if c[1].endswith("/media_publish")]), published)  # never twice

        # carousel, posted now; Instagram refuses it → failed with Instagram's words → retry
        real_post = self.ig.post

        def refuse(url, **kw):
            if url.endswith("/me/media") and (kw.get("data") or kw.get("json") or {}).get("media_type") == "CAROUSEL":
                return Resp({"error": {"code": 100, "message": "Invalid parameter", "error_user_msg": "The aspect ratio is not supported."}}, 400)
            return real_post(url, **kw)
        with mock.patch.object(engine.requests, "post", refuse):
            r = self.c.post("/api/schedule", json={"kind": "carousel", "photos": [photo("aaaaaa1"), photo("cccccc1")], "now": True})
        post = r.get_json()["post"]
        self.assertEqual(post["status"], "failed")
        self.assertIn("aspect ratio", post["error"])
        self.assertEqual(len([c for c in self.ig.calls if (c[2] or {}).get("is_carousel_item")]), 2)
        r = self.c.post(f"/api/schedule/{post['id']}/retry", json={})
        self.assertEqual(r.get_json()["post"]["status"], "published")
        self.assertEqual(self.c.get("/api/activity").status_code, 200)
        aid = self.c.get("/api/me").get_json()["account"]["id"]
        store.redis("LPUSH", store.account_key(aid, "activity"), json.dumps({"at": "2026-12-05T00:00:00Z", "media_id": "m", "username": "old",
            "comment": "Group", "action": "opening_dm", "status": "error", "detail": 'button DM: 400: {"error":{"code":2,"error_subcode":1545133}}'}))
        old = self.c.get("/api/activity").get_json()[0]
        self.assertEqual((old["username"], old["status"]), ("old", "not_sent")); self.assertNotIn("{", old["detail"])
        self.assertNotIn(b'data-f="error"', self.c.get("/app/activity").data)  # no Errors section

        # Reel: Instagram downloads it from a signed link that streams our stored pieces, then it waits for processing
        v = {"id": "vid123456789", "acc": "1789", "name": "r.mp4", "size": videos.CHUNK + 10, "type": "video/mp4", "parts": 2,
             "chunks": {"0": "https://b.private.blob.vercel-storage.com/0", "1": "https://b.private.blob.vercel-storage.com/1"}, "done": True}
        store.set_json("s:video:vid123456789", v)
        checks = []

        def status(url, params=None, **kw):
            if (params or {}).get("fields") == "status_code,status":
                checks.append(url)
                return Resp({"status_code": "IN_PROGRESS" if len(checks) == 1 else "FINISHED"})
            return self.ig.get(url, params=params, **kw)
        with mock.patch.object(engine.requests, "get", status), \
                mock.patch.object(videos, "delete", lambda v: store.redis("DEL", f"s:video:{v['id']}")):
            r = self.c.post("/api/schedule", json={"kind": "reel", "video": "vid123456789", "caption": "Reel!", "cover": photo("aaaaaa1"), "now": True})
            post = r.get_json()["post"]
            self.assertEqual(post["status"], "publishing")  # Instagram is still processing it
            reel = [c for c in self.ig.calls if c[1].endswith("/me/media") and (c[2] or {}).get("media_type") == "REELS"]
            link = reel[0][2]["video_url"]
            self.assertTrue(reel[0][2]["cover_url"].endswith("/f/aaaaaa1/p.jpg"))  # the cover they picked
            self.assertIn(f"/hooks/video/{post['id']}?sig=", link)
            path = link.split("://", 1)[1].split("/", 1)[1]
            with mock.patch.object(videos, "stream", lambda v: iter([b"a" * 5, b"b" * 5])), \
                    mock.patch.object(videos, "read", lambda v, rng: (b"xy", 0, 1)):
                full = self.c.get("/" + path)
                self.assertEqual((full.status_code, full.data, full.headers["Content-Length"]), (200, b"aaaaabbbbb", str(v["size"])))
                part = self.c.get("/" + path, headers={"Range": "bytes=0-1"})
                self.assertEqual((part.status_code, part.headers["Content-Range"]), (206, f"bytes 0-1/{v['size']}"))
            self.assertEqual(self.c.get(f"/hooks/video/{post['id']}?sig=wrong").status_code, 403)
            p = store.get_json(f"s:post:{post['id']}")
            store.redis("ZADD", scheduler.DUE, 0, f"1789|{p['id']}")
            scheduler.run_due(store.load_account, saas.publish_auto_dm)
        self.assertEqual(store.get_json(f"s:post:{post['id']}")["status"], "published")
        self.assertIsNone(store.get_json("s:video:vid123456789"))  # Instagram has its copy; ours is deleted

        # delete a scheduled one; someone else's post isn't reachable
        r = self.c.post("/api/schedule", json={"kind": "photo", "photos": [photo("aaaaaa1")], "at": later})
        pid = r.get_json()["post"]["id"]
        self.assertEqual(self.c.delete(f"/api/schedule/{pid}", json={}).get_json(), {"ok": True})
        self.assertEqual(self.c.delete(f"/api/schedule/{pid}", json={}).status_code, 404)

    def test_scheduled_post_wakes_qstash(self):
        import scheduler
        self.login()
        acc = store.load_account("1789")
        acc["can_publish"] = True
        store.save_account(acc)
        store.set_json("s:file:aaaaaa1", {"id": "aaaaaa1", "acc": "1789", "name": "p.jpg", "blob": "https://b/p", "created": 1})
        with mock.patch.dict(os.environ, {"SCHEDULE_ACCOUNTS": "all", "QSTASH_TOKEN": "qs", "PUBLIC_URL": "https://replyinbox.in"}):
            at = int(time.time()) + 600
            r = self.c.post("/api/schedule", json={"kind": "photo", "photos": ["/f/aaaaaa1/p.jpg"], "at": at})
        pid = r.get_json()["post"]["id"]
        q = [c for c in self.ig.calls if "qstash.upstash.io" in c[1]]
        self.assertEqual(len(q), 1)
        self.assertIn(f"/v2/publish/https://replyinbox.in/hooks/publish/{pid}?sig={scheduler.hook_sig(pid)}", q[0][1])

    def test_facebook_page_auto_dm(self):
        """Connect a Facebook Page; a comment with the keyword on a Page post gets a Messenger DM and a public reply."""
        self.login()  # @creator on Instagram
        self.assertIn("error=", self.c.get("/login/facebook").location)  # not switched on yet
        self.assertNotIn(b"Connect a Facebook Page", self.c.get("/connect").data)
        for name, value in (("FB_APP_ID", "fbapp"), ("FB_APP_SECRET", "fbshh")):
            p = mock.patch.object(saas, name, value)
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.dict(os.environ, {"FACEBOOK_PAGES": "@Creator"}):  # an Instagram username of this login works too
            self.assertIn(b"Connect a Facebook Page", self.c.get("/connect").data)
        with mock.patch.dict(os.environ, {"FACEBOOK_PAGES": "someone.else"}):
            self.assertNotIn(b"Connect a Facebook Page", self.c.get("/connect").data)
        env = mock.patch.dict(os.environ, {"FACEBOOK_PAGES": "om@example.com", "SCHEDULE_ACCOUNTS": "all"})
        env.start()
        self.addCleanup(env.stop)
        self.assertIn(b"Connect a Facebook Page", self.c.get("/connect").data)  # once an Instagram account is connected
        self.assertIn(b'href="/login/facebook"', self.c.get("/app").data)  # and in the account switcher
        fresh = saas.app.test_client()  # first-time sign-up: Instagram only, no Facebook choice
        self.signin(fresh, "new@example.com")
        with mock.patch.dict(os.environ, {"FACEBOOK_PAGES": "all"}):
            self.assertNotIn(b"Connect a Facebook Page", fresh.get("/connect").data)
        r = self.c.get("/login/facebook")
        q = parse_qs(urlparse(r.location).query)
        self.assertTrue(r.location.startswith("https://www.facebook.com/"))
        self.assertIn("pages_messaging", q["scope"][0])
        with mock.patch.object(saas, "FB_LOGIN_CONFIG_ID", "cfg9"):
            q2 = parse_qs(urlparse(self.c.get("/login/facebook?config=1").location).query)
            self.assertEqual(q2["config_id"], ["cfg9"]); self.assertNotIn("scope", q2)
            q3 = parse_qs(urlparse(self.c.get("/login/facebook").location).query)
            self.assertNotIn("config_id", q3); self.assertIn("pages_messaging", q3["scope"][0])
            self.assertNotIn("pages_read_user_content", q3["scope"][0])
        pages = {"data": [{"id": "5005", "name": "Om Kumar Page", "access_token": "PAGETOKEN", "picture": {"data": {"url": "https://p/x.jpg"}}},
                          {"id": "6006", "name": "Other Page", "access_token": "OTHER"}]}
        real_get = self.ig.get

        def fb_get(url, params=None, **kw):
            if url.endswith("/me/accounts"):
                return Resp(pages)
            if "graph.facebook.com" in url and url.endswith("/me"):
                return Resp({"id": "fbuser7"})
            if url.endswith("/5005/posts"):
                return Resp({"data": [{"id": "5005_77", "message": "Comment GUIDE for the guide", "created_time": "2026-12-01T10:00:00+0000",
                                       "full_picture": "https://p/post.jpg", "permalink_url": "https://facebook.com/5005/posts/77"}]})
            return real_get(url, params=params, **kw)
        with mock.patch.object(engine.requests, "get", fb_get):
            r = self.c.get(f"/auth/fb/callback?code=fbcode&state={q['state'][0]}")
            self.assertTrue(r.location.endswith("/connect/facebook"))  # two Pages: pick one
            page = self.c.get("/connect/facebook").data
            self.assertIn(b"Om Kumar Page", page)
            self.assertNotIn(b"PAGETOKEN", page)  # Page tokens never reach the browser
            self.assertEqual(self.c.post("/connect/facebook/9999").status_code, 302)
            r = self.c.post("/connect/facebook/5005")
            self.assertTrue(r.location.endswith("/app/automations"))
            acc = store.load_account("5005")
            self.assertEqual((acc["platform"], acc["username"], acc["token"]), ("facebook", "Om Kumar Page", "PAGETOKEN"))
            sub = [c for c in self.ig.calls if "graph.facebook.com" in c[1] and c[1].endswith("/5005/subscribed_apps")]
            self.assertEqual(len(sub), 1)
            me = self.c.get("/api/me").get_json()["account"]
            self.assertEqual((me["id"], me["platform"]), ("5005", "facebook"))
            reels = self.c.get("/api/reels").get_json()["reels"]  # Page posts, in the shape the Auto DM editor knows
            self.assertEqual((reels[0]["id"], reels[0]["caption"], reels[0]["thumbnail_url"]), ("5005_77", "Comment GUIDE for the guide", "https://p/post.jpg"))
        app_page = self.c.get("/app/automations").data
        self.assertIn(b'want === "_=_"', app_page)  # Facebook's #_=_ after login must not open the wizard
        self.assertIn(b"data-jump=", app_page); self.assertIn(b"data-onoff", app_page)  # edit view: a pencil per part, Disable button
        self.assertIn(b"const IS_FB = true", app_page)
        self.assertNotIn(b'href="/app/schedule"', app_page)  # posting is Instagram only
        self.assertNotIn(b'href="/app/report"', app_page)
        r = self.put_rule("5005_77", keywords=["GUIDE"], require_follow=False, comment_reply="Check Messenger 📩", dm="Here https://g.com")
        self.assertEqual(r.status_code, 200, r.get_json())

        def page_hook(value, secret=b"fbshh"):
            raw = json.dumps({"object": "page", "entry": [{"id": "5005", "time": 1, "changes": [{"field": "feed", "value": value}]}]}).encode()
            return self.c.post("/webhook", data=raw, headers={"X-Hub-Signature-256": "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest(),
                                                               "Content-Type": "application/json"})
        comment = {"item": "comment", "verb": "add", "comment_id": "77_901", "post_id": "5005_77", "parent_id": "5005_77",
                   "message": "GUIDE please", "from": {"id": "4242", "name": "Riya Sharma"}, "created_time": 1}
        self.assertEqual(page_hook(comment, b"wrong").status_code, 403)
        before = len(self.ig.calls)
        self.assertEqual(page_hook(comment).status_code, 200)
        calls = self.ig.calls[before:]
        dm = [c for c in calls if c[1].endswith("/5005/messages")]
        self.assertTrue(dm and dm[0][1].startswith("https://graph.facebook.com/"))
        self.assertEqual(dm[0][2]["recipient"], {"comment_id": "77_901"})
        self.assertIn("https://", json.dumps(dm[0][2]["message"]))
        reply = [c for c in calls if c[1].endswith("/77_901/comments")]
        self.assertEqual(reply[0][2], {"message": "Check Messenger 📩"})
        self.assertFalse([c for c in calls if "graph.instagram.com" in c[1]])
        # the Page's own comment, a reply inside a thread, a like and a repeat do nothing
        before = len(self.ig.calls)
        page_hook({**comment, "comment_id": "77_902", "from": {"id": "5005", "name": "Om Kumar Page"}})
        page_hook({**comment, "comment_id": "77_903", "parent_id": "77_901"})
        page_hook({"item": "reaction", "verb": "add", "post_id": "5005_77", "from": {"id": "4242"}})
        page_hook(comment)
        self.assertFalse([c for c in self.ig.calls[before:] if c[1].endswith("/messages")])
        # a keyword sent in Messenger
        self.assertEqual(self.put_rule("kw:PRICE", keywords=["PRICE"], require_follow=False, dm="Price list https://p.com").status_code, 200)
        raw = json.dumps({"object": "page", "entry": [{"id": "5005", "time": 1, "messaging": [
            {"sender": {"id": "4242"}, "recipient": {"id": "5005"}, "timestamp": 1, "message": {"mid": "m1", "text": "price?"}}]}]}).encode()
        before = len(self.ig.calls)
        self.c.post("/webhook", data=raw, headers={"X-Hub-Signature-256": "sha256=" + hmac.new(b"fbshh", raw, hashlib.sha256).hexdigest(),
                                                   "Content-Type": "application/json"})
        sent = [c for c in self.ig.calls[before:] if c[1].endswith("/5005/messages")]
        self.assertTrue(sent and sent[0][1].startswith("https://graph.facebook.com/"), self.ig.calls[before:])
        self.assertEqual(sent[0][2]["recipient"], {"id": "4242"})
        # Instagram accounts still work as before
        self.c.post("/api/switch", json={"id": "1789"})
        self.assertNotIn(b"const IS_FB = true", self.c.get("/app/automations").data)
        # Facebook's data deletion request (signed with the Meta app secret) removes that person's Pages only
        payload = base64.urlsafe_b64encode(json.dumps({"user_id": "fbuser7"}).encode()).decode().rstrip("=")
        sig = base64.urlsafe_b64encode(hmac.new(b"fbshh", payload.encode(), hashlib.sha256).digest()).decode().rstrip("=")
        self.assertIn("confirmation_code", self.c.post("/meta/data-deletion", data={"signed_request": f"{sig}.{payload}"}).get_json())
        self.assertIsNone(store.load_account("5005"))
        self.assertIsNotNone(store.load_account("1789"))

    def test_copy_automation_to_other_account(self):
        """⋮ Copy to another account saves it there and keeps you on the account you're on."""
        self.login()  # @creator (1789)
        self.ig.me = {"id": "asid3", "user_id": "3003", "username": "second.page", "name": "S", "profile_picture_url": "", "followers_count": 5}
        self.connect_ig()
        self.c.post("/api/switch", json={"id": "1789"})
        self.put_rule("555", keywords=["PROMPTS"], dm="Prompts https://p.com", opening_dm="Hey!")
        store.set_json(store.account_key("3003", "stats"), {"reels": [{"id": "9001", "caption": "Second page reel"}]})
        self.assertEqual(self.c.get("/api/accounts/3003/reels").get_json()["reels"][0]["id"], "9001")
        r = self.c.post("/api/rules/555/copy-to", json={"to": "3003", "target_key": "9001"}).get_json()
        self.assertEqual((r["username"], r["key"]), ("second.page", "9001"))
        copied = store.load_rules("3003")["reels"]["9001"]
        self.assertEqual((copied["dm"], copied["opening_dm"], copied["keywords"]), ("Prompts https://p.com", "Hey!", ["PROMPTS"]))
        self.assertEqual(self.c.get("/api/me").get_json()["account"]["username"], "creator")  # still here
        self.assertEqual(self.c.post("/api/rules/555/copy-to", json={"to": "3003", "target_key": "9001"}).status_code, 409)
        self.assertEqual(self.c.post("/api/rules/555/copy-to", json={"to": "3003", "target_key": "9001", "replace": True}).status_code, 200)
        self.assertEqual(self.c.post("/api/rules/555/copy-to", json={"to": "3003", "target_key": "next"}).get_json()["key"], "next")
        self.assertTrue(store.load_rules("3003")["reels"]["next"]["since"])
        self.assertEqual(self.c.post("/api/rules/555/copy-to", json={"to": "9999", "target_key": "1"}).status_code, 403)  # not yours
        self.assertEqual(self.c.get("/api/accounts/9999/reels").status_code, 403)
        self.assertEqual(self.c.post("/api/rules/404/copy-to", json={"to": "3003"}).status_code, 404)

    def test_multiple_accounts(self):
        self.login()  # @creator (1789)
        self.ig.me = {"id": "asid3", "user_id": "3003", "username": "second.page", "name": "S", "profile_picture_url": "", "followers_count": 5}
        self.connect_ig()
        self.assertEqual(self.c.get("/api/me").get_json()["account"]["username"], "second.page")
        html = self.c.get("/app").get_data(as_text=True)
        self.assertIn('data-switch="1789"', html)
        self.assertEqual(self.c.post("/api/switch", json={"id": "1789"}).status_code, 200)
        self.assertEqual(self.c.get("/api/me").get_json()["account"]["username"], "creator")
        self.assertEqual(self.c.post("/api/switch", json={"id": "9999"}).status_code, 403)  # not connected to this login
        # the Auto DM page offers the switch inside the editor too, and its row-menu cleanup can't remove the sidebar switcher
        page = self.c.get("/app/automations").get_data(as_text=True)
        self.assertIn('"username": "second.page"', page)  # LINKED, for the editor's Switch account
        self.assertIn('class="swmenu"', page)
        self.assertNotIn('querySelectorAll(".menu")', page)
        # disconnecting one keeps you in the other
        self.assertTrue(self.c.post("/api/disconnect", json={}).get_json()["switched"])
        self.assertEqual(self.c.get("/api/me").get_json()["account"]["username"], "second.page")
        self.c.post("/logout")
        self.assertEqual(self.c.get("/api/me").status_code, 401)

    def test_saved_replies(self):
        self.login()
        r = self.c.put("/api/saved-replies", json={"replies": [{"title": "UPI", "text": "UPI chalta hai {username}"}, {"title": "", "text": "x"}]})
        self.assertEqual(r.get_json()["replies"], [{"title": "UPI", "text": "UPI chalta hai {username}"}])
        self.assertEqual(len(self.c.get("/api/saved-replies").get_json()["replies"]), 1)

    def test_contact_tags(self):
        self.login()
        self.put_rule("555", require_follow=False, comment_reply="", tags="Prompts Lead, launch")
        self.assertEqual(store.load_rules("1789")["reels"]["555"]["tags"], "prompts lead, launch")
        self.hook(comment("PROMPTS"))
        c = self.c.get("/api/contacts").get_json()["contacts"][0]
        self.assertEqual(c["tags"], ["prompts lead", "launch"])
        r = self.c.put("/api/contacts/tags", json={"key": c["key"], "tags": "vip, VIP, bought"}).get_json()
        self.assertEqual(r["contact"]["tags"], ["vip", "bought"])
        csv = self.c.get("/api/contacts.csv?tag=vip").get_data(as_text=True)
        self.assertIn("vip; bought", csv)
        self.assertEqual(self.c.get("/api/contacts.csv?tag=nobody").get_data(as_text=True).count("\n"), 1)
        self.assertEqual(self.c.put("/api/contacts/tags", json={"key": "nope", "tags": "x"}).status_code, 404)

    def test_autodm_wizard_backend(self):
        self.login()
        # primary DM with a button, comment replies switched off, per-automation numbers
        self.put_rule("555", require_follow=True, comment_reply="Thanks!", replies_on=False, dm="Here you go",
                      dm_button_text="Open", dm_button_url="https://x.com/p")
        self.assertEqual(self.put_rule("556", dm="x", dm_button_url="javascript:1").status_code, 400)
        self.hook(comment("PROMPTS", cid="w1"))
        self.assertEqual(self.ig.replies(), [])  # replies switched off
        payload = self.ig.messages()[-1]["message"]["attachment"]["payload"]["buttons"][0]["payload"]
        tap = lambda p: {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "31"}, "postback": {"payload": p}}]}]}
        self.hook(tap(payload))
        final = self.ig.messages()[-1]["message"]["attachment"]["payload"]
        self.assertEqual((final["text"], final["buttons"][0]["url"]), ("Here you go", "https://x.com/p"))
        st = self.c.get("/api/rules").get_json()["stats"]["555"]
        self.assertEqual((st["runs"], st["clicks"]), (1, 1))
        summary = self.c.get("/api/autodm-summary").get_json()
        self.assertEqual(len(summary["daily"]["dms"]), 14)
        # "next post": waits, then moves onto the first reel posted after it was created
        self.assertEqual(self.put_rule("next", keywords=["GUIDE"], require_follow=False, comment_reply="", dm="Guide!").status_code, 200)
        since = store.load_rules("1789")["reels"]["next"]["since"]
        self.assertTrue(since)
        self.ig.media[0]["timestamp"] = "2999-01-01T00:00:00+0000"  # reel 777 is newer
        self.hook(comment("GUIDE pls", cid="w2", media="777"))
        reels = store.load_rules("1789")["reels"]
        self.assertNotIn("next", reels)
        self.assertEqual(reels["777"]["dm"], "Guide!")
        self.assertEqual(self.ig.messages()[-1]["recipient"], {"comment_id": "w2"})
        # deleting removes its numbers
        self.c.delete("/api/rules/555", json={})
        self.assertNotIn("555", self.c.get("/api/rules").get_json()["stats"])

    def test_exclude_once_delay(self):
        self.login()
        self.put_rule("555", keywords=["PROMPTS"], require_follow=False, comment_reply="", dm="Here", exclude=["scam"],
                      once_per_person=True)
        self.hook(comment("PROMPTS scam?", cid="x1"))
        self.assertEqual(self.ig.messages(), [])  # excluded word
        self.hook(comment("PROMPTS", cid="x2"))
        self.hook(comment("PROMPTS again", cid="x3"))  # same person, same post
        self.assertEqual(len(self.ig.messages()), 1)
        # delay: queued, then sent when due
        self.put_rule("777", keywords=["GUIDE"], require_follow=False, comment_reply="Sent!", dm="Guide", delay_min=5)
        self.hook(comment("GUIDE", cid="x4", media="777"))
        self.assertEqual(len(self.ig.messages()), 1)
        self.assertEqual(len(self.ig.replies()), 1)  # the public reply doesn't wait
        later = engine.time.time() + 5 * 60 + 5
        with mock.patch.object(engine.time, "time", lambda: later), mock.patch.object(store.time, "time", lambda: later):
            self.assertEqual(engine.send_due_followups(), 1)
        self.assertEqual(self.ig.messages()[-1], {"recipient": {"comment_id": "x4"}, "message": {"text": "Guide"}})
        self.assertEqual(self.put_rule("778", dm="x", delay_min=7).get_json()["reels"]["778"]["delay_min"], 0)

    def test_integrations_webhook(self):
        self.login()
        self.assertEqual(self.c.put("/api/integrations", json={"url": "http://x.com/h", "enabled": True}).status_code, 400)
        self.assertEqual(self.c.put("/api/integrations", json={"url": "https://127.0.0.1/h", "enabled": True}).status_code, 400)
        public = lambda host, port: [(2, 1, 6, "", ("93.184.216.34", port))]
        with mock.patch("socket.getaddrinfo", public):
            r = self.c.put("/api/integrations", json={"url": "https://hooks.example.com/catch/1", "enabled": True}).get_json()
            self.assertTrue(r["enabled"])
            self.assertEqual(self.c.post("/api/integrations/test", json={}).status_code, 200)
            # a lead from the DM flow is sent too
            self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", ask_email=True, dm="Guide")
            tap = {"entry": [{"id": "1789", "messaging": [{"sender": {"id": "71"}, "postback": {"payload": "GET|kw:GUIDE"}}]}]}
            self.hook(tap)
            self.hook(dm("me@x.com", sender="71", mid="h1"))
        hooks = [c[2] for c in self.ig.calls if c[1] == "https://hooks.example.com/catch/1"]
        self.assertEqual([h["event"] for h in hooks], ["test", "lead"])
        self.assertEqual((hooks[1]["email"], hooks[1]["automation"], hooks[1]["account"]), ("me@x.com", "kw:GUIDE", "creator"))

    def test_live_variations_activity(self):
        self.login()
        # Live comments: the "live" automation, private-reply DM, no public reply
        self.assertEqual(self.put_rule("live", keywords=["LINK"], require_follow=False, comment_reply="x", dm="{Hi|Hey} there").status_code, 200)
        body = {"entry": [{"id": "1789", "changes": [{"field": "live_comments", "value": {
            "id": "lc1", "text": "link please", "from": {"id": "44", "username": "viewer"}, "media": {"id": "999"}}}]}]}
        self.hook(body)
        msg = self.ig.messages()[-1]
        self.assertEqual(msg["recipient"], {"comment_id": "lc1"})
        self.assertIn(msg["message"]["text"], ("Hi there", "Hey there"))  # variations
        self.assertEqual(self.ig.replies(), [])
        self.hook(comment("LINK", cid="lc2"))  # ordinary comments don't use the Live automation
        self.assertEqual(len(self.ig.messages()), 1)
        self.assertEqual(engine.vary("{username} {a|b}") in ("{username} a", "{username} b"), True)
        # activity page and CSV
        self.assertEqual(self.c.get("/app/activity").status_code, 200)
        self.assertGreaterEqual(len(self.c.get("/api/activity?all=1").get_json()), 1)
        self.assertIn("viewer", self.c.get("/api/activity.csv").get_data(as_text=True))

    def test_demo_inbox(self):
        self.c.get("/demo")
        self.assertEqual(self.c.get("/app/inbox").status_code, 200)
        inbox = self.c.get("/api/inbox").get_json()
        self.assertTrue(inbox["ready"])
        self.assertEqual(sum(t["status"] == "needs_you" for t in inbox["threads"]), 2)
        self.assertTrue(self.c.post("/api/ai/test", json={"message": "refund chahiye"}).get_json()["needs_human"])
        self.hook({"entry": [{"id": demo.DEMO_ID, "messaging": [{"sender": {"id": "5"}, "message": {"text": "kitne ka hai", "mid": "d1"}}]}]})
        self.assertIn("₹149", ai_agent.messages(demo.DEMO_ID, "5")[-1]["text"])
        self.assertEqual(len(self.ig.calls), 0)

    def tap(self, payload, sender="41"):
        return self.hook({"entry": [{"id": "1789", "messaging": [{"sender": {"id": sender}, "postback": {"payload": payload}}]}]})

    def test_quick_reply_menu(self):
        self.login()
        r = self.put_rule("kw:START", keywords=["START"], require_follow=False, comment_reply="", dm="Kya chahiye {username}?",
                          menu=[{"title": "Free guide", "text": "Ye lo guide", "url": "https://g.com", "button": "Open"},
                                {"title": "Course", "text": "Course details"}, {"title": "", "text": "dropped"},
                                {"title": "4th", "text": "x"}, {"title": "5th", "text": "y"}])
        self.assertEqual(len(r.get_json()["rule"]["menu"]) if "rule" in r.get_json() else
                         len(store.load_rules("1789")["reels"]["kw:START"]["menu"]), 3)
        self.hook(dm("start", sender="41"))
        first = json.dumps(self.ig.messages()[-1])
        self.assertIn("MENU|kw:START|0", first)
        self.assertIn("Kya chahiye fan?", first)
        self.tap("MENU|kw:START|0")
        last = json.dumps(self.ig.messages()[-1])
        self.assertIn("Ye lo guide", last)
        self.assertIn("https://g.com", last)
        self.tap("MENU|kw:START|1")
        self.assertIn("Course details", json.dumps(self.ig.messages()[-1]))
        n = len(self.ig.messages())
        self.tap("MENU|kw:START|7")
        self.tap("MENU|kw:NOPE|0")
        self.assertEqual(len(self.ig.messages()), n)
        self.assertEqual(store.rule_stats("1789", ["kw:START"])["kw:START"].get("menu_0"), 1)

    def test_seo_batch_a(self):
        import seo_dates
        import seo_content as seo
        self.assertEqual(seo_dates.stale(), [], "Public page content changed: run python3 tools/seo_dates.py")
        c = saas.app.test_client()
        # /pricing: live prices from plans.py, Offer schema, in the sitemap with its own date
        page = c.get("/pricing").get_data(as_text=True)
        for x in ("₹149", "₹199", "₹599", "₹2,000", "no fee on your sales", '"@type": "Product"', "1,000"):
            self.assertIn(x, page)
        sitemap = c.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("/pricing</loc>", sitemap)
        self.assertGreater(len(set(re.findall(r"<lastmod>([^<]+)</lastmod>", sitemap))), 1)  # not one date for every page
        # every title fits in search results, every article links to 3+ related pages in its body
        for path in seo.all_paths():
            t = c.get(path).get_data(as_text=True)
            title = re.search(r"<title>(.*?)</title>", t, re.S).group(1)
            self.assertLessEqual(len(title.replace("&amp;", "&").replace("&#39;", "'")), 65, path)
            art = re.search(r"<article>(.*?)</article>", t, re.S)
            if art and path.startswith(("/features/", "/vs/", "/guides/")):
                body = re.sub(r"<details.*", "", art.group(1), flags=re.S)
                self.assertGreaterEqual(len(re.findall(r'<a href="/', body)), 3, path)
                self.assertNotIn(f'<a href="{path}"', body)  # never links to itself
        # slash URLs redirect, unknown pages get the branded 404 (noindex), the API still gets JSON
        r = c.get("/features/")
        self.assertEqual((r.status_code, r.location), (301, "/features"))
        r = c.get("/no-such-page")
        self.assertEqual(r.status_code, 404)
        self.assertIn("noindex", r.get_data(as_text=True))
        self.assertEqual(c.get("/api/nope").mimetype, "application/json")
        # the brand is told apart from replyinbox.com; AI assistants get every page in full
        home = c.get("/").get_data(as_text=True)
        self.assertIn("sameAs", home)
        self.assertIn("replyinbox.com", home)
        self.assertIn("Instagram DM automation", re.search(r"<h1.*?</h1>", home, re.S).group(0))
        full = c.get("/llms-full.txt").get_data(as_text=True)
        self.assertIn("/guides/instagram-dm-limits", full)
        self.assertIn("llms-full.txt", c.get("/llms.txt").get_data(as_text=True))

    def test_redis_speed_keepalive_pipeline_and_request_cache(self):
        """One kept-alive connection, pipelined reads, and the account/login read once per request (writes forget it)."""
        sent = []

        class Resp:
            def __init__(self, body): self.body = body
            def raise_for_status(self): pass
            def json(self): return self.body

        class Session:
            made = 0
            def __init__(self): Session.made += 1
            def post(self, url, headers=None, json=None, timeout=None):
                sent.append((url, json))
                if url.endswith("/pipeline"):
                    return Resp([{"result": ["dms", "3"]} for _ in json])
                return Resp({"result": '{"id": "5", "username": "x"}' if json[0] == "GET" else "OK"})

        import threading as th
        with mock.patch.object(store, "REDIS_URL", "https://r.example"), mock.patch.object(store, "REDIS_TOKEN", "t"), \
                mock.patch.object(store.requests, "Session", Session), mock.patch.object(store, "_http", th.local()):
            self.assertEqual(store.pipeline([("HGETALL", "a"), ("HGETALL", "b")]), [["dms", "3"], ["dms", "3"]])
            self.assertEqual(sent[-1], ("https://r.example/pipeline", [["HGETALL", "a"], ["HGETALL", "b"]]))
            self.assertEqual(store.days("5", 3)[0][1], {"dms": 3})
            with saas.app.test_request_context("/"):
                sent.clear()
                for _ in range(4):
                    store.redis("GET", "s:t:5")
                self.assertEqual(len(sent), 1)  # remembered for the rest of the request
                store.redis("SET", "s:t:5", "{}")
                store.redis("GET", "s:t:5")
                self.assertEqual([j[0] for _, j in sent], ["GET", "SET", "GET"])  # a write makes the next read fresh
                store.redis("GET", "s:t:5:counts")
                store.redis("GET", "s:t:5:counts")
                self.assertEqual(len(sent), 5)  # only the account and login records are remembered
            sent.clear()
            store.redis("GET", "s:t:5"); store.redis("GET", "s:t:5")
            self.assertEqual(len(sent), 2)  # outside a web request (cron, webhooks in threads) nothing is remembered
            self.assertEqual(Session.made, 1)  # one connection reused for every command

    def test_seo_batch_b_deep_pages(self):
        import seo_deep
        c = saas.app.test_client()
        paths = {"feature": "/features/", "compare": "/vs/", "guide": "/guides/", "pillar": "/"}
        import seo_new
        import seo_hinglish
        pages = list(seo_deep.DEEP) + [("guide", g) for g in seo_new.NEW_GUIDES] + [("compare", v) for v in seo_new.NEW_COMPARE] \
            + [("pillar", "instagram-automation-by-industry")]
        import seo_compete
        pages += [("guide", g) for g in seo_compete.NEW_GUIDES] + [("compare", v) for v in seo_compete.NEW_COMPARE]
        hinglish = [("guide", g) for g in seo_hinglish.HINGLISH_GUIDES]
        for (kind, slug) in pages + hinglish:
            path = paths[kind] + slug
            t = c.get(path).get_data(as_text=True)
            main = re.search(r"<main>(.*?)<section class=\"cta\">", t, re.S).group(1)
            self.assertGreaterEqual(len(re.sub(r"<[^>]+>", " ", main).split()), 600 if (kind, slug) in hinglish else 800, path)
            if (kind, slug) in hinglish:  # Hindi in Latin script, labelled for search engines and screen readers
                self.assertIn('<html lang="hi-Latn">', t)
                self.assertIn("Aksar pooche jaane wale sawaal", t)
            for src, alt in re.findall(r'<img src="([^"]+)" alt="([^"]*)"', main):
                self.assertTrue(alt, path)  # every screenshot describes itself
                self.assertEqual(c.get(src).status_code, 200, src)

    def test_seo_rank_tracker(self):
        import datetime as dt
        import seo_rank
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        h = {"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}
        self.assertEqual(self.c.get("/owner/seo").status_code, 401)
        self.assertIn("Google Search Console API", self.c.get("/owner/seo", headers=h).get_data(as_text=True))  # setup steps
        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        key = json.dumps({"client_email": "r@p.iam.gserviceaccount.com", "private_key": pem})
        week = {"pos": 14.0}
        calls = []

        class R:
            def __init__(self, body): self.body = body
            def raise_for_status(self): pass
            def json(self): return self.body

        def post(url, **kw):
            calls.append(url)
            if "oauth2" in url:
                self.assertEqual(kw["data"]["assertion"].count("."), 2)
                return R({"access_token": "tok", "expires_in": 3600})
            dim = kw["json"]["dimensions"][0]
            if dim == "query":
                return R({"rows": [{"keys": ["linkdm alternatives"], "clicks": 3, "impressions": 120, "position": week["pos"]},
                                   {"keys": ["replyinbox"], "clicks": 40, "impressions": 90, "position": 1.0}]})
            return R({"rows": [{"keys": ["https://replyinbox.in/guides/linkdm-alternatives"], "clicks": 3, "impressions": 120, "position": week["pos"]}]})

        get = lambda url, **kw: R({"siteEntry": [{"siteUrl": "https://other.com/"}, {"siteUrl": "sc-domain:replyinbox.in"}]})
        with mock.patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT": base64.b64encode(key.encode()).decode()}), \
                mock.patch.object(seo_rank.requests, "post", post), mock.patch.object(seo_rank.requests, "get", get), \
                mock.patch.dict(seo_rank._token, {"value": "", "until": 0}):
            self.assertTrue(seo_rank.configured())
            snap = seo_rank.snapshot(dt.date(2026, 12, 1))
            self.assertEqual((snap["site"], snap["end"], snap["start"]), ("sc-domain:replyinbox.in", "2026-11-29", "2026-11-23"))
            self.assertIn("sc-domain%3Areplyinbox.in", calls[1])
            week["pos"] = 9.0
            self.assertEqual(self.c.post("/owner/seo/refresh").status_code, 401)
            with mock.patch.object(seo_rank.dt, "date", type("D", (dt.date,), {"today": classmethod(lambda c: dt.date(2026, 12, 8))})):
                self.assertEqual(self.c.post("/owner/seo/refresh", headers=h).status_code, 302)
            self.assertEqual(sum("oauth2" in c for c in calls), 1)  # the token is reused
            r = seo_rank.report()
            t = {x["keyword"]: x for x in r["tracked"]}
            self.assertEqual((t["linkdm alternatives"]["position"], t["linkdm alternatives"]["change"]), (9.0, 5.0))
            self.assertEqual(t["linkdm alternative"]["query"], "linkdm alternatives")  # close match
            self.assertIsNone(t["zorcha alternatives"]["position"])
            self.assertEqual([q["key"] for q in r["almost"]], ["linkdm alternatives"])
            page = self.c.get("/owner/seo", headers=h).get_data(as_text=True)
            self.assertIn("▲ 5.0", page)
            self.assertIn("Not yet", page)
            self.assertIn("/guides/linkdm-alternatives", page)

    def test_freebie_guides_written_in_the_editor(self):
        self.login()
        md = ("# DOC: Map documentaries\nOne topic in.\n\n## Setup\n> 💡 a tip\n> ⚠️ careful\n```prompt\nmake a map\n```\n"
              "```terminal\nnpm i\n```\n| A | B |\n|---|---|\n| 1 | 2 |\n![Map](https://x.com/a.png)\n1. one\n2. two\n"
              "<script>alert(1)</script> ![x](javascript:alert(1))")
        self.assertEqual(self.c.put("/api/guides/doc-1", json={"md": md}).get_json()["url"], "/creator/free/g/DOC1")
        self.assertIn("make a map", self.c.get("/api/guides/DOC1").get_json()["md"])
        self.c.put("/api/page", json={"freebies": [{"k": "DOC1", "t": "Map guide", "u": "https://replyinbox.in/creator/free/g/DOC1"}]})
        live = self.c.get("/creator/free/g/doc1")
        self.assertEqual(live.status_code, 200)
        html = live.get_data(as_text=True)
        for x in ('class="tip warn"', 'class="code prompt"', "<th>A</th>", 'src="https://x.com/a.png"', "<ol"):
            self.assertIn(x, html)
        self.assertNotIn("<script>alert(1)</script>", html)  # guide text is escaped
        self.assertNotIn('src="javascript:', html)
        # preview renders without saving; import turns a TXT into guide text
        prev = self.c.post("/api/guides/preview", json={"md": "# Hi there\n\n## One\ntext", "kw": "X"})
        self.assertIn("Hi there", prev.get_data(as_text=True))
        imp = self.c.post("/api/guides/import", data={"file": (io.BytesIO(b"MY TITLE\n\nIntro.\n\nSTEP ONE\nDo it."), "g.txt")},
                          headers={"X-Upload": "1"}, content_type="multipart/form-data").get_json()
        self.assertIn("## STEP ONE", imp["md"])
        self.assertEqual(self.c.post("/api/guides/import", data={"file": (io.BytesIO(b"x"), "g.exe")}, headers={"X-Upload": "1"},
                                     content_type="multipart/form-data").status_code, 400)
        # empty text removes the guide; a guide that doesn't exist is a 404
        self.c.put("/api/guides/DOC1", json={"md": ""})
        self.assertEqual(self.c.get("/creator/free/g/DOC1").status_code, 404)
        self.assertEqual(self.c.put("/api/guides/---", json={"md": "x"}).status_code, 400)
        # the link editor has the guide box and the bottom save bar
        ed = self.c.get("/app/links").get_data(as_text=True)
        self.assertIn('id="saveBar"', ed)
        self.assertIn("Write the guide here", ed)

    def test_automations_remember_when_they_were_made(self):
        self.login()
        acc = store.load_account("1789")
        rule = lambda **kw: {"enabled": True, "keywords": ["X"], "dm": "Here https://x.com", **kw}
        with mock.patch.object(saas.time, "time", return_value=1000):
            saas.save_rule(acc, "kw:OLD", rule())
        with mock.patch.object(saas.time, "time", return_value=2000):
            saas.save_rule(acc, "kw:NEW", rule())
            saas.save_rule(acc, "kw:OLD", rule(dm="Edited https://x.com"))  # editing keeps the date
        reels = store.load_rules("1789")["reels"]
        self.assertEqual((reels["kw:OLD"]["created"], reels["kw:NEW"]["created"]), (1000, 2000))
        self.assertIn("ageOf(b) - ageOf(a)", self.c.get("/app/automations").get_data(as_text=True))  # newest first

    def test_favicon_is_a_real_file_google_can_fetch(self):
        c = saas.app.test_client()
        r = c.get("/favicon.ico")
        self.assertEqual((r.status_code, r.mimetype), (200, "image/vnd.microsoft.icon"))
        r.close()
        for path in ("/", "/pricing", "/guides/instagram-auto-dm-kya-hai", "/signin"):
            page = c.get(path).get_data(as_text=True)
            self.assertIn('<link rel="icon" href="/favicon.ico" sizes="48x48">', page, path)
            self.assertNotIn('rel="icon" href="data:image/svg', page, path)
        for f in ("favicon-96.png", "favicon-144.png", "icon-192.png"):
            r = c.get("/static/" + f)
            self.assertEqual(r.status_code, 200, f)
            r.close()

    def test_post_picker_loads_every_page_of_posts(self):
        self.login()
        posts = [{"id": str(9000 - i), "caption": f"post {i}", "media_product_type": "REELS"} for i in range(70)]

        def fake_get(ig, path, **params):
            if path == "me":
                return {"followers_count": 10, "media_count": 70}
            start = int(params.get("after") or 0)
            page = posts[start:start + int(params["limit"])]
            nxt = start + len(page)
            return {"data": page, "paging": {"cursors": {"after": str(nxt)}, **({"next": "x"} if nxt < len(posts) else {})}}

        seen = []
        with mock.patch.object(engine.Instagram, "get", fake_get), \
                mock.patch.object(engine, "auto_setup", lambda acc, m: seen.append(m["id"]) or False):
            reels = self.c.get("/api/reels?fresh=1").get_json()["reels"]
        self.assertEqual(len(reels), 70)  # two pages, not just the first 24
        self.assertEqual(reels[0]["id"], "9000")  # newest first
        self.assertEqual(len(seen), saas.AUTO_SETUP_RECENT)  # old reels never get automations made for them

    def test_google_tag_only_on_the_live_public_site(self):
        self.login()
        tag = "googletagmanager.com/gtm.js?id=GTM-5QQG3RH6"
        live = {"base_url": "https://replyinbox.in"}
        for path in ("/", "/pricing", "/guides/instagram-auto-dm-kya-hai", "/privacy", "/signin"):
            self.assertIn(tag, self.c.get(path, **live).get_data(as_text=True), path)
        self.assertNotIn(tag, self.c.get("/").get_data(as_text=True))  # tests and preview deployments: no tag
        self.assertNotIn(tag, self.c.get("/app", **live).get_data(as_text=True))  # never the dashboard
        self.c.put("/api/page", json={"name": "Creator"})
        self.assertNotIn(tag, self.c.get("/creator", **live).get_data(as_text=True))  # never a creator's own page

    def test_demo_opens_fast(self):
        """The demo rebuild is batched (one round trip per ~200 writes) and done at most every 15 minutes."""
        import demo
        calls = {"seed": 0}
        orig_seed = demo.seed

        def counting_seed():
            calls["seed"] += 1
            self.assertIsNotNone(store._batch.cmds)  # inside store.batch()
            return orig_seed()
        with mock.patch.object(demo, "seed", counting_seed):
            self.assertEqual(saas.app.test_client().get("/demo").location, "/app")
            self.assertEqual(saas.app.test_client().get("/demo").location, "/app")
        self.assertEqual(calls["seed"], 1)  # the second visitor gets the demo without a rebuild
        self.assertEqual(store.load_account(demo.DEMO_ID)["username"], demo.USERNAME)
        # the demo links are hidden on public pages (SHOW_DEMO off), the demo itself still opens
        c = saas.app.test_client()
        for path in ("/", "/signin", "/pricing", "/guides/instagram-auto-dm-kya-hai", "/llms.txt"):
            self.assertNotIn('/demo"', c.get(path).get_data(as_text=True).replace("llms", ""), path)
        self.assertNotIn("/demo\n", c.get("/llms.txt").get_data(as_text=True))

    def test_signup_follow_up_emails(self):
        import onboarding
        sent = []
        with mock.patch.object(onboarding, "send", lambda u, k: sent.append((u["email"], k)) or onboarding.users.save(
                {**u, "onb": {"sent": (u.get("onb") or {}).get("sent", []) + [k], "at": int(time.time())}}) or True):
            # a new email sign-up gets the welcome right away (no Instagram connected yet)
            c = saas.app.test_client()
            self.signin(c, "fresh@example.com")
            self.assertIn(("fresh@example.com", "welcome"), sent)
            u = users.by_email("fresh@example.com")
            day = 86400
            # nothing more the same day; day 1 the next day; at most one a day
            self.assertIsNone(onboarding.due_step(u, u["created"] + 3600))
            u["onb"]["at"] = u["created"]
            self.assertEqual(onboarding.due_step(u, u["created"] + day + 60), "day1")
            # someone 5 days in who was never emailed starts at the latest due step, not the welcome
            old = users.create("old@example.com"); old["created"] = int(time.time()) - 5 * day; users.save(old)
            self.assertEqual(onboarding.due_step(old), "day4")
            very_old = users.create("veryold@example.com"); very_old["created"] = int(time.time()) - 30 * day; users.save(very_old)
            self.assertEqual(onboarding.due_step(very_old), "day9")  # never "last email" as the first one
            # connecting Instagram stops it; so does unsubscribing; team members never get it
            self.login()
            self.assertFalse(onboarding.eligible(users.by_email("om@example.com")))
            self.assertFalse(onboarding.eligible({**old, "invite": "abc"}))
            r = saas.app.test_client().get(f"/email/stop?u={old['id']}&t={onboarding._token(old['id'])}")
            self.assertEqual(r.status_code, 200)
            self.assertFalse(onboarding.eligible(users.get(old["id"])))
            self.assertEqual(saas.app.test_client().get(f"/email/stop?u={old['id']}&t=wrong").status_code, 400)
            # the daily job sends what's due to those still eligible
            sent.clear()
            self.assertEqual(onboarding.run(), 1)  # very_old only: old unsubscribed, fresh already had today's
            self.assertEqual(sent, [("veryold@example.com", "day9")])
        # every email has the connect button, the unsubscribe link and the person's name
        subject, page, text = onboarding.render({**old, "name": "Rahul Sharma"}, "day9")
        self.assertIn("Hi Rahul", page)
        self.assertIn("/connect?utm_source=email", page)
        self.assertIn("/email/stop?u=", page)
        self.assertIn("Unsubscribe:", text)

    def test_health_alerts_and_daily_report(self):
        import monitor
        sent = []
        monitor._last_sent.clear()
        with mock.patch.object(monitor, "email", lambda subj, h, t: sent.append((subj, t)) or True):
            # an error in a request emails once; the same kind again within 30 minutes doesn't
            with saas.app.test_request_context("/api/me"):
                monitor.on_error(saas.app, exception=RuntimeError("boom"))
                monitor.on_error(saas.app, exception=RuntimeError("boom again"))
            self.assertEqual(len(sent), 1)
            self.assertIn("RuntimeError", sent[0][0])
            # the database refusing requests gets its own alert with what to do
            db = __import__("requests").HTTPError("400 Client Error: Bad Request for url: https://trusted-cow-1.upstash.io/")
            with saas.app.test_request_context("/webhook", method="POST"):
                monitor.on_error(saas.app, exception=db)
            self.assertIn("database is refusing", sent[-1][0])
            self.assertIn("console.upstash.com", sent[-1][1])
            # a traffic spike (sampled 1 in 10) alerts once a day
            with mock.patch.object(monitor.random, "randrange", return_value=0), mock.patch.dict(os.environ, LOAD_ALERT_PER_HOUR="30"):
                for _ in range(5):
                    monitor.note_webhook()
            spikes = [x for x in sent if "traffic spike" in x[0]]
            self.assertEqual(len(spikes), 1)
            self.assertIn("~30 ", spikes[0][0])  # alerts when the level (30) is reached: 3 sampled x 10
            # the daily report
            self.login()
            rows = dict(monitor.daily_report())
            self.assertTrue(rows["Database"].startswith("OK"))
            self.assertIn("Errors (yesterday + today)", rows)
            self.assertIn("daily health", sent[-1][0])

    def test_three_link_buttons(self):
        self.login()
        self.assertEqual(self.put_rule("kw:B3", keywords=["B3"], require_follow=False, comment_reply="", dm="Pick one",
                                       dm_button_text="Course", dm_button_url="https://c.com",
                                       dm_buttons_more=[{"text": "Bad", "url": "javascript:x"}]).status_code, 400)
        self.put_rule("kw:B3", keywords=["B3"], require_follow=False, comment_reply="", dm="Pick one", track_links=False,
                      dm_button_text="Course", dm_button_url="https://c.com",
                      dm_buttons_more=[{"text": "CLIP", "url": "https://l.com"}, {"text": "Prompt", "url": "https://p.com"},
                                       {"text": "4th", "url": "https://x.com"}])
        rule = store.load_rules("1789")["reels"]["kw:B3"]
        self.assertEqual([b["text"] for b in rule["dm_buttons_more"]], ["CLIP", "Prompt"])
        self.hook(dm("b3", sender="71"))
        btns = self.ig.messages()[-1]["message"]["attachment"]["payload"]["buttons"]
        self.assertEqual([(b["title"], b["url"]) for b in btns],
                         [("Course", "https://c.com"), ("CLIP", "https://l.com"), ("Prompt", "https://p.com")])
        # labels up to 60 characters are sent whole; if Instagram refuses a long one, the DM goes again with 20
        long = "🔥 Claude se Instagram grow karo"
        self.put_rule("kw:B5", keywords=["B5"], require_follow=False, comment_reply="", dm="Pick", track_links=False,
                      dm_button_text=long, dm_button_url="https://c.com")
        self.assertEqual(store.load_rules("1789")["reels"]["kw:B5"]["dm_button_text"], long)
        self.hook(dm("b5", sender="72"))
        self.assertEqual(self.ig.messages()[-1]["message"]["attachment"]["payload"]["buttons"][0]["title"], long)
        orig = self.ig.post
        def refuse_long(url, json=None, **kw):
            btns = (((json or {}).get("message") or {}).get("attachment") or {}).get("payload", {}).get("buttons", [])
            if any(len(b["title"]) > 20 for b in btns):
                self.ig.calls.append(("POST", url, json))
                return test_saas_resp({"error": {"code": 100, "message": "(#100) Param title must be at most 20 characters"}}, 400)
            return orig(url, json=json, **kw)
        with mock.patch.object(engine.requests, "post", refuse_long):
            self.hook(dm("b5", sender="73", mid="m73"))
        self.assertEqual(self.ig.messages()[-1]["message"]["attachment"]["payload"]["buttons"][0]["title"], long[:20])
        self.put_rule("kw:B4", keywords=["B4"], require_follow=False, dm="No main button",
                      dm_buttons_more=[{"text": "CLIP", "url": "https://l.com"}])
        self.assertEqual(store.load_rules("1789")["reels"]["kw:B4"]["dm_buttons_more"], [])

    def test_welcome_message(self):
        self.login()
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", dm="Guide https://g.com")
        self.assertEqual(self.c.put("/api/welcome", json={"enabled": True, "text": ""}).status_code, 400)
        w = self.c.put("/api/welcome", json={"enabled": True, "text": "Hi {username}! Kya chahiye?", "buttons": [
            {"type": "url", "title": "Shop", "value": "https://shop.com"}, {"type": "kw", "title": "Guide", "value": "kw:GUIDE"},
            {"type": "kw", "title": "Bad", "value": "kw:MISSING"}, {"type": "url", "title": "Bad", "value": "javascript:x"}]}).get_json()
        self.assertEqual([b["title"] for b in w["buttons"]], ["Shop", "Guide"])
        self.hook(dm("hello", sender="61"))
        first = json.dumps(self.ig.messages()[-1])
        self.assertIn("Hi fan! Kya chahiye?", first)
        self.assertIn("KW|kw:GUIDE", first)
        n = len(self.ig.messages())
        self.hook(dm("hello again", sender="61", mid="m2"))  # only the first time
        self.assertEqual(len(self.ig.messages()), n)
        self.tap("KW|kw:GUIDE", sender="61")
        self.assertIn("Guide https://g.com", json.dumps(self.ig.messages()[-1]))
        self.hook(dm("GUIDE", sender="62"))  # a keyword wins over the welcome
        self.assertNotIn("Kya chahiye", json.dumps(self.ig.messages()[-1]))

    def test_link_click_tracking(self):
        self.login()
        with mock.patch.object(engine, "PUBLIC_URL", "https://replyinbox.in"):
            self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", dm="Guide https://g.com/x?a=1",
                          dm_button_text="Open", dm_button_url="https://shop.com")
            self.put_rule("kw:AFF", keywords=["AFF"], require_follow=False, comment_reply="", dm="Deal https://amzn.to/abc", track_links=False)
            self.hook(dm("GUIDE", sender="71"))
            sent = json.dumps(self.ig.messages()[-1])
            self.assertNotIn("g.com", sent)
            self.assertNotIn("shop.com", sent)
            codes = __import__("re").findall(r"https://replyinbox.in/l/([0-9a-f]{10})", sent)
            self.assertEqual(len(codes), 2)
            self.hook(dm("AFF", sender="72"))
            self.assertIn("https://amzn.to/abc", json.dumps(self.ig.messages()[-1]))
        self.c.get("/logout")
        r = self.c.get(f"/l/{codes[0]}")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.location.startswith(("https://g.com/x?a=1&utm_source=instagram&utm_medium=dm&utm_campaign=guide",
                                                "https://shop.com?utm_source=instagram")), r.location)
        self.c.get(f"/l/{codes[1]}")
        self.assertEqual(self.c.get("/l/0000000000").status_code, 404)
        self.assertEqual(self.c.get("/l/../etc").status_code, 404)
        self.assertEqual(store.rule_stats("1789", ["kw:GUIDE"])["kw:GUIDE"].get("link_clicks"), 2)

    def test_broadcast_to_recent_chats(self):
        self.login()
        for i in range(3):
            self.hook(dm("hi", sender=f"9{i}", mid=f"b{i}"))
        old = store.account_key("1789", "recent")
        store.redis("HSET", old, "999", 1)  # a chat from long ago is outside Instagram's window
        info = self.c.get("/api/broadcast").get_json()
        self.assertEqual(info["eligible"], 3)
        self.assertEqual(self.c.post("/api/broadcast", json={"id": "x1", "text": ""}).status_code, 400)
        self.assertEqual(self.c.post("/api/broadcast", json={"id": "x1", "text": "Live!", "url": "ftp://x"}).status_code, 400)
        store.redis("DEL", store.account_key("1789", "counts"))
        before = len(self.ig.messages())
        with mock.patch.object(saas, "BROADCAST_BATCH", 2):
            r1 = self.c.post("/api/broadcast", json={"id": "x1", "text": "Live in 1 hour {username}!", "url": "https://live.com", "button": "Join"}).get_json()
            self.assertEqual((r1["sent"], r1["done"]), (2, False))
            r2 = self.c.post("/api/broadcast", json={"id": "x1", "text": "Live in 1 hour {username}!", "url": "https://live.com", "button": "Join"}).get_json()
            self.assertEqual((r2["sent"], r2["left"], r2["done"]), (1, 0, True))
        sent = self.ig.messages()[before:]
        self.assertEqual(sorted(m["recipient"]["id"] for m in sent), ["90", "91", "92"])
        self.assertIn("https://live.com", json.dumps(sent[0]))
        self.assertEqual(self.c.get("/api/broadcast").get_json()["history"][0]["to"], 3)

    def test_push_notifications_and_app(self):
        import push
        self.assertEqual(self.c.get("/manifest.webmanifest").status_code, 200)
        sw = self.c.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertIn("/api/notifications/latest", sw.get_data(as_text=True))
        self.login()
        info = self.c.get("/api/notifications").get_json()
        self.assertEqual(len(base64.urlsafe_b64decode(info["key"] + "==")), 65)
        bad = self.c.post("/api/notifications/subscribe", json={"endpoint": "https://evil.example.com/x"})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.c.post("/api/notifications/subscribe", json={"endpoint": "http://fcm.googleapis.com/x"}).status_code, 400)
        ep = "https://fcm.googleapis.com/fcm/send/abc"
        self.assertEqual(self.c.post("/api/notifications/subscribe", json={"endpoint": ep}).status_code, 200)
        self.assertEqual(self.c.get("/api/notifications").get_json()["devices"], 1)
        pushes = []
        with mock.patch.object(push.requests, "post", lambda url, **k: pushes.append((url, k["headers"])) or Resp({}, 201)):
            self.assertEqual(self.c.post("/api/notifications/test", json={}).get_json()["sent"], 1)
        self.assertEqual(pushes[0][0], ep)
        self.assertTrue(pushes[0][1]["Authorization"].startswith("vapid t="))
        header = json.loads(base64.urlsafe_b64decode(pushes[0][1]["Authorization"][8:].split(".")[0] + "=="))
        self.assertEqual(header["alg"], "ES256")
        self.assertTrue(self.c.get("/api/notifications/latest").get_json()["title"])
        with mock.patch.object(push.requests, "post", lambda url, **k: Resp({}, 410)):
            push.notify(store.load_account("1789"), "x", "y")
        self.assertEqual(push.devices("1789"), 0)  # an expired device is dropped
        self.c.put("/api/notifications/prefs", json={"lead": False, "handoff": True})
        self.assertEqual(self.c.get("/api/notifications").get_json()["prefs"]["lead"], False)
        self.assertEqual(push.notify({"demo": True, "id": "d"}, "x", "y"), 0)

    def test_automation_insights(self):
        self.login()
        self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", dm="Guide https://g.com",
                      menu=[{"title": "A", "text": "a"}, {"title": "B", "text": "b"}])
        self.hook(dm("GUIDE", sender="31"))
        self.tap("MENU|kw:GUIDE|1", sender="31")
        r = self.c.get("/api/rules/kw:GUIDE/insights").get_json()
        self.assertEqual(len(r["daily"]), 30)
        self.assertEqual(r["daily"][-1]["runs"], 1)
        self.assertEqual(r["last30"]["runs"], 1)
        self.assertEqual(sum(r["hours"]), 1)
        self.assertEqual(len(r["best_hours"]), 3)
        self.assertEqual([m["picked"] for m in r["menu"]], [0, 1])
        self.assertEqual(self.c.get("/api/rules/kw:NOPE/insights").status_code, 404)
        # stats follow a next-post automation onto the reel, and go away with the automation
        store.rule_count("1789", "next", "runs", 2)
        store.move_rule_stats("1789", "next", "777")
        self.assertEqual(store.rule_daily("1789", "777", 1)[0][1]["runs"], 2)
        self.c.delete("/api/rules/kw:GUIDE", json={})
        self.assertEqual(store.hash_all(store.account_key("1789", "rsd:kw:GUIDE")), {})

    def test_content_plan_approval_queue(self):
        self.login()
        claude = FakeClaude()
        self.enterContext(mock.patch.object(ai_agent, "client", lambda: claude))
        self.enterContext(mock.patch.object(ai_agent, "FREE_AI_TRIAL", 5))
        week = lambda n, start="2030-01-01": {"drafts": [
            {"date": f"2030-01-0{i + 1}", "format": "reel" if i % 2 == 0 else "carousel", "hook": f"Hook {i}",
             "outline": ["beat 1", "beat 2"], "caption": f"Caption {i}. Comment GUIDE", "keyword": "guide" if i == 0 else ""}
            for i in range(n)]}
        self.assertIn("Content plan", self.c.get("/app/plan").get_data(as_text=True))
        # 7 days needs 7 credits; the free trial here has 5
        r = self.c.post("/api/drafts/fill", json={"days": 7, "start": "2030-01-01"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("7 AI credits", r.get_json()["error"])
        self.assertEqual(claude.requests, [])
        claude.answers.append(week(3))
        d = self.c.post("/api/drafts/fill", json={"days": 3, "start": "2030-01-01", "brief": "Launch on Friday"}).get_json()
        self.assertEqual((d["added"], d["counts"]["draft"], d["credits_left"]), (3, 3, 2))
        self.assertIn("Launch on Friday", claude.requests[0]["messages"][0]["content"])
        self.assertEqual(claude.requests[0]["model"], ai_agent.AI_MODEL)
        first = d["drafts"][0]
        self.assertEqual((first["keyword"], first["status"], first["format"]), ("GUIDE", "draft", "reel"))
        # approve / reject with a note / edit / bad status; PATCH-style changes go through PUT so viewers stay read-only
        did = first["id"]
        self.assertEqual(self.c.put(f"/api/drafts/{did}", json={"status": "approved"}).get_json()["counts"]["approved"], 1)
        other = d["drafts"][1]["id"]
        self.c.put(f"/api/drafts/{other}", json={"status": "rejected", "note": "too salesy"})
        self.assertEqual(self.c.put(f"/api/drafts/{did}", json={"status": "nope"}).status_code, 400)
        edited = self.c.put(f"/api/drafts/{did}", json={"hook": "New hook", "outline": "a\nb\n", "format": "story"}).get_json()
        e = next(x for x in edited["drafts"] if x["id"] == did)
        self.assertEqual((e["hook"], e["outline"], e["format"], e["edited"], e["status"]), ("New hook", ["a", "b"], "story", True, "approved"))
        # the next week's prompt learns from approvals and rejections
        claude.answers.append({"drafts": [{"date": "2030-01-03", "format": "carousel", "hook": "Better hook", "outline": [],
                                           "caption": "c", "keyword": ""}]})
        r = self.c.post(f"/api/drafts/{d['drafts'][2]['id']}/rewrite", json={"feedback": "funnier"}).get_json()
        rw = next(x for x in r["drafts"] if x["id"] == d["drafts"][2]["id"])
        self.assertEqual((rw["hook"], rw["note"], r["credits_left"]), ("Better hook", "funnier", 1))
        system = claude.requests[1]["system"][0]["text"]
        self.assertIn("New hook", system)
        self.assertIn("too salesy", system)
        self.assertIn("funnier", claude.requests[1]["messages"][0]["content"])
        # delete; unknown id
        self.assertEqual(self.c.delete(f"/api/drafts/{other}", json={}).get_json()["counts"]["rejected"], 0)
        self.assertEqual(self.c.delete("/api/drafts/zzz", json={}).status_code, 400)
        # Claude (MCP) sees and decides on drafts
        key = self.c.post("/api/mcp-key", json={}).get_json()["key"]
        H = {"Authorization": f"Bearer {key}"}
        call = lambda name, args={}: self.c.post("/mcp", headers=H, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                                          "params": {"name": name, "arguments": args}}).get_json()["result"]
        listed = call("list_drafts", {})["structuredContent"]
        self.assertEqual([x["hook"] for x in listed["drafts"]], ["Better hook"])
        self.assertEqual(call("approve_draft", {"draft_id": listed["drafts"][0]["id"], "decision": "approve"})["structuredContent"]["draft"]["status"], "approved")
        self.assertTrue(call("approve_draft", {"draft_id": "zzz"})["isError"])
        claude.answers.append(week(1))
        self.assertEqual(call("draft_week", {"days": 1, "start_date": "2030-02-01"})["structuredContent"]["added"], 1)
        self.assertTrue(call("draft_week", {"days": 2})["isError"])  # out of credits
        self.assertEqual(call("edit_draft", {"draft_id": did, "caption": "Short"})["structuredContent"]["draft"]["caption"], "Short")
        self.assertIn("plan", [a["action"] for a in self.c.get("/api/activity").get_json()])

    def test_content_plan_demo(self):
        self.c.get("/demo")
        d = self.c.post("/api/drafts/fill", json={"days": 7}).get_json()
        self.assertEqual(d["added"], 7)
        self.assertTrue(all(x["hook"] and x["caption"] for x in d["drafts"]))

    def test_youtube_scheduling(self):
        self.login()
        g = FakeGoogle()
        # off unless configured and allowed for this username
        self.assertNotIn("/app/youtube", self.c.get("/app/plan").get_data(as_text=True))
        self.assertEqual(self.c.post("/api/youtube/videos", json={}).status_code, 403)
        self.enterContext(mock.patch.dict(os.environ, YT_CLIENT_ID="cid", YT_CLIENT_SECRET="sec", YT_ACCOUNTS="@Creator, other"))
        self.enterContext(mock.patch.object(youtube.requests, "post", g.post))
        self.enterContext(mock.patch.object(youtube.requests, "request", g.request))
        self.assertIn("/app/youtube", self.c.get("/app/plan").get_data(as_text=True))
        self.assertIsNone(self.c.get("/api/youtube").get_json()["channel"])
        # connect: state is checked, offline access asked, channel saved
        r = self.c.get("/youtube/connect")
        q = parse_qs(urlparse(r.location).query)
        self.assertEqual((q["access_type"][0], q["prompt"][0]), ("offline", "consent"))
        self.assertTrue(q["redirect_uri"][0].endswith("/youtube/callback"))
        self.assertIn("error", self.c.get("/youtube/callback?code=x&state=wrong").location)
        r = self.c.get("/youtube/connect")
        state = parse_qs(urlparse(r.location).query)["state"][0]
        self.assertIn("connected=1", self.c.get(f"/youtube/callback?code=x&state={state}").location)
        st = self.c.get("/api/youtube").get_json()
        self.assertEqual(st["channel"]["title"], "Om Tech")
        self.assertNotIn("1//R", json.dumps(st))  # the refresh token never reaches the browser
        self.assertEqual(self.c.post("/api/youtube/token", json={}).get_json()["access_token"], "ya29.A")
        # add a short (vertical, 40 s): #Shorts is added; tags cleaned; then the browser reports the upload
        item = self.c.post("/api/youtube/videos", json={"file_name": "tip.mp4", "duration": 40, "vertical": True, "title": "Tip <1>",
                                                        "description": "One tip", "tags": "#ai, AI, chatgpt", "category": "28"}).get_json()["item"]
        self.assertEqual((item["status"], item["title"], item["tags"], item["short"]), ("uploading", "Tip ‹1›", ["ai", "chatgpt"], True))
        self.assertTrue(item["description"].endswith("#Shorts"))
        self.assertEqual(self.c.post(f"/api/youtube/videos/{item['id']}/uploaded", json={"video_id": "bad id!"}).status_code, 400)
        v = self.c.post(f"/api/youtube/videos/{item['id']}/uploaded", json={"video_id": "abc123XYZ_-"}).get_json()["item"]
        self.assertEqual((v["status"], v["studio_url"]), ("draft", "https://studio.youtube.com/video/abc123XYZ_-/edit"))
        v = self.c.post(f"/api/youtube/videos/{item['id']}/thumb", json={"ok": False, "error": "verify your phone"}).get_json()["item"]
        self.assertEqual(v["thumb_error"], "verify your phone")
        # approve: past time refused; future time → videos.update with the whole snippet and status.publishAt
        r = self.c.post(f"/api/youtube/videos/{item['id']}/approve", json={"publish_at": "2020-01-01T10:00:00Z"})
        self.assertIn("10 minutes", r.get_json()["error"])
        g.fail[youtube.API + "/videos"] = "quotaExceeded"
        r = self.c.post(f"/api/youtube/videos/{item['id']}/approve", json={"publish_at": "2099-05-01T12:30:00.000Z"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("daily upload limit", r.get_json()["error"])
        kept = next(x for x in r.get_json()["items"] if x["id"] == item["id"])
        self.assertEqual(kept["status"], "approved")  # stays in the queue, with the error, to retry
        del g.fail[youtube.API + "/videos"]
        v = self.c.post(f"/api/youtube/videos/{item['id']}/approve", json={}).get_json()["item"]
        self.assertEqual((v["status"], v["error"], v["publish_at"]), ("scheduled", "", "2099-05-01T12:30:00Z"))
        put = [c for c in g.calls if c[0] == "PUT"][-1]
        self.assertEqual(put[2], {"part": "snippet,status"})
        self.assertEqual(put[3]["status"], {"privacyStatus": "private", "publishAt": "2099-05-01T12:30:00Z", "selfDeclaredMadeForKids": False,
                                            "embeddable": True, "license": "youtube", "publicStatsViewable": True})
        self.assertEqual((put[3]["snippet"]["categoryId"], put[3]["snippet"]["tags"]), ("28", ["ai", "chatgpt"]))
        # editing a scheduled video updates YouTube too
        n = len(g.calls)
        self.c.put(f"/api/youtube/videos/{item['id']}", json={"title": "Better tip"})
        self.assertEqual(g.calls[n][3]["snippet"]["title"], "Better tip")
        # Claude sees it and can stop it
        key = self.c.post("/api/mcp-key", json={}).get_json()["key"]
        call = lambda name, args={}: self.c.post("/mcp", headers={"Authorization": f"Bearer {key}"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}).get_json()["result"]
        self.assertEqual(call("list_youtube_videos", {"status": "scheduled"})["structuredContent"]["videos"][0]["title"], "Better tip")
        self.assertEqual(call("approve_youtube_video", {"video_id": item["id"], "decision": "reject"})["structuredContent"]["video"]["status"], "rejected")
        self.assertEqual([c for c in g.calls if c[0] == "PUT"][-1][3]["status"], {"privacyStatus": "private", "selfDeclaredMadeForKids": False})
        self.c.post(f"/api/youtube/videos/{item['id']}/review", json={})
        self.c.post(f"/api/youtube/videos/{item['id']}/approve", json={})
        # once YouTube makes it public, the queue shows it as published
        g.public.add("abc123XYZ_-")
        with mock.patch.object(youtube.time, "strftime", lambda f, t=None: "2099-05-01T13:00:00Z"):
            st = self.c.get("/api/youtube").get_json()
        self.assertEqual(st["items"][0]["status"], "published")
        # AI details: needs notes; uses a credit
        claude = FakeClaude()
        claude.answers.append({"title": "Best tip", "description": "Desc", "tags": ["a", "b"]})
        self.enterContext(mock.patch.object(ai_agent, "client", lambda: claude))
        self.assertEqual(self.c.post("/api/youtube/details", json={}).status_code, 400)
        d = self.c.post("/api/youtube/details", json={"notes": "AI tools", "duration": 30, "vertical": True}).get_json()
        self.assertEqual((d["title"], d["description"]), ("Best tip", "Desc\n\n#Shorts"))
        self.assertIn("YouTube Short", claude.requests[0]["messages"][0]["content"])
        # disconnect revokes at Google
        self.c.post("/api/youtube/disconnect", json={})
        self.assertTrue(any(c[1] == youtube.REVOKE_URL for c in g.calls))
        self.assertIsNone(self.c.get("/api/youtube").get_json()["channel"])

    def test_unsaved_link_page_previews_for_owner_only(self):
        self.login()
        self.assertEqual(self.c.get("/creator").status_code, 200)
        self.assertEqual(saas.app.test_client().get("/creator").status_code, 404)

    def test_studio_link_page_theme(self):
        import store
        self.login()
        acc = store.load_account("1789")
        acc["followers"] = 28709
        store.save_account(acc)
        self.c.put("/api/page", json={"name": "Om AI Tips", "theme": "studio", "socials": {"instagram": "aiwith.om"},
                                      "items": [{"title": "Freebies", "url": "https://x.com/free", "featured": True},
                                                {"type": "product", "title": "Course", "url": "https://x.com/c", "price": "₹499"}]})
        h = self.c.get("/creator").get_data(as_text=True)
        for part in ('class="t-studio"', "Om <span>AI Tips</span>", "28K followers", "Follow @aiwith.om", "FREE FOR YOU", "Links &amp; products", "₹499"):
            self.assertIn(part, h)
        self.assertEqual([saas.compact_number(n) for n in (950, 1250, 28709, 1_250_000)], ["950", "1.2K", "28K", "1.2M"])

    def test_link_page_themes_and_socials(self):
        self.login()
        # pages saved with the old theme names still open in the new look
        self.c.put("/api/page", json={"name": "C", "theme": "violet", "socials": {"youtube": "@chan", "whatsapp": "+91 98765 43210",
                                                                                  "email": "a@b.co", "x": "@me", "website": "me.in"}})
        h = self.c.get("/creator").get_data(as_text=True)
        for part in ('class="t-studio"', "https://www.youtube.com/@chan", "https://wa.me/919876543210", "mailto:a@b.co",
                     "https://x.com/me", "https://me.in", "https://www.instagram.com/creator/"):
            self.assertIn(part, h)
        self.c.put("/api/page", json={"name": "C", "theme": "ocean", "photo": "javascript:alert(1)"})
        page = self.c.get("/api/page").get_json()["page"]
        self.assertEqual((page["theme"], page["photo"]), ("ocean", ""))
        self.assertIn('class="t-ocean"', self.c.get("/creator").get_data(as_text=True))

    def test_avatar_link_stays_fresh(self):
        self.login()
        acc = store.load_account("1789")
        acc["pic"] = "https://cdn.example/old.jpg"
        store.save_account(acc)
        self.assertEqual(self.c.get("/api/me").get_json().get("pic", "/avatar/1789"), "/avatar/1789")
        heads = []

        def head(url, **kw):
            heads.append(url)
            return mock.Mock(status_code=403 if "old" in url else 200)
        with mock.patch.object(saas.requests, "head", head), \
                mock.patch.object(engine.Instagram, "get", return_value={"profile_picture_url": "https://cdn.example/new.jpg"}):
            r = saas.app.test_client().get("/avatar/1789")  # works without logging in (link pages use it)
            self.assertEqual((r.status_code, r.location), (302, "https://cdn.example/new.jpg"))
            self.assertEqual(store.load_account("1789")["pic"], "https://cdn.example/new.jpg")
            saas.app.test_client().get("/avatar/1789")
            self.assertEqual(heads, ["https://cdn.example/old.jpg"])  # checked once, then trusted for a while
        self.assertEqual(saas.app.test_client().get("/avatar/999").status_code, 404)
        self.assertEqual(saas.app.test_client().get("/avatar/x;y").status_code, 404)
        self.assertEqual(saas.avatar_url({"id": "1", "pic": "https://x", "demo": True}), "")

    def test_text_files_open_as_guides(self):
        import files
        import guides
        self.login()
        self.c.put("/api/page", json={"theme": "candy", "items": [{"type": "product", "title": "My Course", "url": "https://x.com/c",
                                                                   "price": "499", "featured": True}]})
        text = ("My Guide: Day 1 Plan\n\nWelcome to the plan.\n\nThe rules\n\n1. Post daily\n2. Track numbers\n\n"
                "Prompt 1: ideas\n\nGive me 30 ideas\nfor my niche.\n\nToolkit\n\n- Claude\n- Canva\n\n<script>alert(1)</script>")
        rec = {"id": "abc", "acc": "1789", "name": "guide.txt"}
        with mock.patch.object(files, "fetch", return_value=(text.encode(), "text/plain", rec)):
            h = saas.app.test_client().get("/f/abc/guide.txt").get_data(as_text=True)
            raw = saas.app.test_client().get("/f/abc/guide.txt?raw=1")
        for part in ('class="t-candy"', "My Guide:", "<span>Day 1 Plan</span>", 'class="stag">The rules', '<ol class="num">',
                     "Give me 30 ideas\nfor my niche.", "My Course", "₹499 · Get it", "Follow @creator", "?raw=1"):
            self.assertIn(part, h)
        self.assertNotIn("<script>alert", h)  # text is escaped
        self.assertEqual(raw.get_data(as_text=True), text)
        self.assertEqual(guides.product_promo({"items": []}, "x"), ("", ""))

    def test_freebies_page(self):
        self.login()
        anon = saas.app.test_client()
        self.c.put("/api/page", json={"name": "C", "freebies": []})
        self.assertNotIn("FREEBIES", anon.get("/creator").get_data(as_text=True))
        self.assertEqual(anon.get("/creator/free").status_code, 404)
        page = self.c.put("/api/page", json={"name": "C", "freebies": [
            {"k": "live!", "t": "Live Clipper guide", "topic": "AI video", "u": "https://x.com/live"},
            {"k": "tools", "t": "Clip Tools", "topic": "AI editing", "u": "https://x.com/tools"},
            {"k": "bad", "t": "No link", "u": "javascript:alert(1)"},
            {"k": "off", "t": "Hidden", "u": "https://x.com/off", "enabled": False}]}).get_json()["page"]
        self.assertEqual([f["k"] for f in page["freebies"]], ["LIVE", "TOOLS", "OFF"])
        h = anon.get("/creator").get_data(as_text=True)
        self.assertIn("FREEBIES", h)
        self.assertIn("2 FREE", h)
        self.assertIn('href="/creator/free"', h)
        f = anon.get("/creator/free").get_data(as_text=True)
        for part in ("All my freebies", "COMMENT KEYWORD", ">LIVE<", "Clip Tools", 'data-topic="AI video"', "2 free guides"):
            self.assertIn(part, f)
        self.assertNotIn("Hidden", f)
        live = page["freebies"][0]["id"]
        self.assertEqual(anon.get(f"/creator/free/{live}").location, "https://x.com/live")
        self.assertEqual(self.c.get("/api/page").get_json()["clicks"].get("fb_" + live), 1)
        self.assertEqual(anon.get(f"/creator/free/{page['freebies'][2]['id']}").status_code, 404)

    def test_owner_gives_timed_plans_and_deletes_logins(self):
        import users
        self.login()
        h = {"Authorization": "Basic " + base64.b64encode(b"x:boss").decode()}
        uid = users.by_email("om@example.com")["id"]
        self.assertEqual(self.c.post("/owner/plan", json={"user": uid, "plan": "pro", "days": 30}).status_code, 401)
        self.assertEqual(self.c.post("/owner/plan", headers=h, json={"user": uid, "plan": "gold", "days": 30}).status_code, 400)
        r = self.c.post("/owner/plan", headers=h, json={"user": uid, "plan": "pro", "days": 30}).get_json()
        self.assertEqual(r["plan"], "pro")
        self.assertAlmostEqual(r["until"], time.time() + 30 * 86400, delta=60)
        # the same plan again adds the days; the Instagram accounts follow
        r = self.c.post("/owner/plan", headers=h, json={"user": uid, "plan": "pro", "days": 90}).get_json()
        self.assertAlmostEqual(r["until"], time.time() + 120 * 86400, delta=60)
        self.assertEqual(store.load_account("1789")["plan_until"], r["until"])
        # no end date
        self.assertIsNone(self.c.post("/owner/plan", headers=h, json={"user": uid, "plan": "agency", "days": 0}).get_json()["until"])
        self.assertIn("no end date", self.c.get("/owner", headers=h).get_data(as_text=True))
        # a login without Instagram shows up and can be deleted; deleting a login removes its accounts too
        other = users.create("solo@example.com")
        page = self.c.get("/owner", headers=h).get_data(as_text=True)
        self.assertIn("solo@example.com", page)
        self.assertIn("no Instagram connected yet", page)
        self.assertTrue(self.c.post("/owner/user/delete", headers=h, json={"user": other["id"]}).get_json()["ok"])
        self.assertIsNone(users.by_email("solo@example.com"))
        r = self.c.post("/owner/user/delete", headers=h, json={"user": uid}).get_json()
        self.assertEqual(r["accounts_removed"], 1)
        self.assertIsNone(store.load_account("1789"))
        self.assertIsNone(users.get(uid))
        self.assertNotIn("om@example.com", self.c.get("/owner", headers=h).get_data(as_text=True))
        self.assertEqual(self.c.post("/owner/user/delete", headers=h, json={"user": uid}).status_code, 400)

    def test_digital_products_route_flow(self):
        import files
        import shop
        import users
        self.login()
        self.enterContext(mock.patch.dict(os.environ, RAZORPAY_KEY_ID="rzp_test_k", RAZORPAY_KEY_SECRET="sek",
                                          RAZORPAY_WEBHOOK_SECRET="whs", BLOB_READ_WRITE_TOKEN="vercel_blob_rw_store9_secret"))
        calls = []

        def rzp(method, url, json=None, timeout=None, auth=None):
            calls.append((method, url.replace(shop.API, ""), json))
            path = url.replace(shop.API, "")
            if path == "/v2/accounts":
                return Resp({"id": "acc_L1"})
            if path.endswith("/stakeholders"):
                return Resp({"id": "sth_1"})
            if path.endswith("/products") and method == "POST":
                return Resp({"id": "acc_prd_1", "activation_status": "requested"})
            if "/products/" in path:
                return Resp({"id": "acc_prd_1", "activation_status": "activated", "requirements": []})
            if path == "/v1/orders":
                return Resp({"id": "order_S1"})
            return Resp({}, 404)
        self.enterContext(mock.patch.object(shop.requests, "request", rzp))
        blobs = {}

        def put(url, params=None, data=None, headers=None, timeout=None):
            blobs[params["pathname"]] = data
            return Resp({"url": f"https://store9.private.blob.vercel-storage.com/{params['pathname']}", "pathname": params["pathname"]})

        def get(url, headers=None, timeout=None):
            r = Resp({}, 200 if url.split(".com/", 1)[1] in blobs else 404)
            r.content, r.headers = blobs.get(url.split(".com/", 1)[1], b""), {"content-type": "application/pdf"}
            return r
        self.enterContext(mock.patch.object(files.requests, "put", put))
        self.enterContext(mock.patch.object(files.requests, "get", get))
        self.enterContext(mock.patch.object(shop.requests, "post", lambda *a, **k: Resp({"id": "email"})))
        anon = saas.app.test_client()
        # payouts: validation, then the linked account with bank details; only the last 4 digits are kept
        bank = {"name": "Om Kumar", "email": "om@example.com", "phone": "98765 43210", "pan": "abcde1234f",
                "account_number": "4052842007", "ifsc": "kkbk0008072", "street": "12 MG Road", "city": "Bengaluru",
                "state": "Karnataka", "pincode": "560102"}
        self.assertIn("PAN", self.c.put("/api/shop/payout", json={**bank, "pan": "123"}).get_json()["error"])
        p = self.c.put("/api/shop/payout", json=bank).get_json()["payout"]
        self.assertEqual((p["account_id"], p["status"], p["bank"], p["ifsc"]), ("acc_L1", "activated", "•••• 2007", "KKBK0008072"))
        patch = [c for c in calls if c[0] == "PATCH"][0][2]
        self.assertEqual(patch["settlements"], {"account_number": "4052842007", "ifsc_code": "KKBK0008072", "beneficiary_name": "Om Kumar"})
        self.assertNotIn("4052842007", json.dumps(users.by_email("om@example.com")))
        # a product with a private file
        up = self.c.post("/api/shop/upload", data={"file": (io.BytesIO(b"%PDF-pack"), "pack.pdf")}, headers={"X-Upload": "1"},
                         content_type="multipart/form-data").get_json()
        self.assertEqual(anon.get(f"/f/{up['file_id']}/pack.pdf").status_code, 404)  # never public
        self.assertEqual(self.c.get("/api/files").status_code, 403)  # and not in Files
        self.assertIn("Price", self.c.put("/api/shop/products", json={"title": "Pack", "price": "5", **up}).get_json()["error"])
        prod = self.c.put("/api/shop/products", json={"title": "Prompt Pack", "price": "₹499", "desc": "39 prompts", **up}).get_json()["product"]
        page = anon.get(f"/creator/p/{prod['id']}").get_data(as_text=True)
        self.assertIn("Buy now · ₹499", page)
        # readable link name from the title; the old id link keeps working; names stay unique per account
        self.assertEqual(prod["slug"], "prompt-pack")
        # an uploaded cover (/f/…) is kept, and link previews get the full address
        cv = self.c.put("/api/shop/products", json={**prod, "cover": "/f/AbC123xyz/cover.png"}).get_json()["product"]
        self.assertEqual(cv["cover"], "/f/AbC123xyz/cover.png")
        self.assertIn('og:image" content="http://localhost/f/AbC123xyz/cover.png"', anon.get("/creator/p/prompt-pack").get_data(as_text=True))
        self.assertEqual(self.c.put("/api/shop/products", json={**prod, "cover": "javascript:alert(1)"}).get_json()["product"]["cover"], "")
        anon.get("/creator/p/prompt-pack", headers={"User-Agent": "Mozilla/5.0 (iPhone)"})
        anon.get("/creator/p/prompt-pack", headers={"User-Agent": "facebookexternalhit/1.1"})  # link previews don't count
        self.c.get("/creator/p/prompt-pack", headers={"User-Agent": "Mozilla/5.0"})  # nor the creator's own visits
        self.assertEqual(self.c.get("/api/shop").get_json()["products"][0]["views"], 3)  # the two visits above + this one
        self.assertIn("Buy now · ₹499", anon.get("/creator/p/prompt-pack").get_data(as_text=True))
        self.assertTrue(self.c.get("/api/shop").get_json()["products"][0]["url"].endswith("/creator/p/prompt-pack"))
        other = self.c.put("/api/shop/products", json={"title": "Prompt pack!", "price": "99", **up}).get_json()["product"]
        self.assertEqual(other["slug"], "prompt-pack-2")
        self.assertIn("already uses", self.c.put("/api/shop/products", json={**other, "slug": "Prompt Pack"}).get_json()["error"])
        self.assertEqual(self.c.put("/api/shop/products", json={**other, "slug": "AI Viral Prompts"}).get_json()["product"]["slug"], "ai-viral-prompts")
        self.assertEqual(anon.get("/creator/p/ai-viral-prompts").status_code, 200)
        self.assertEqual(anon.get(f"/creator/p/{other['id']}").status_code, 200)
        self.assertEqual(self.c.delete(f"/api/shop/products/{other['id']}", json={}).status_code, 200)
        # order: amount from the product, creator's share transferred to the linked account
        o = anon.post(f"/creator/p/{prod['id']}/order", json={"email": "Fan@Mail.com"}).get_json()
        self.assertEqual((o["order_id"], o["amount"]), ("order_S1", 49900))
        order_body = [c for c in calls if c[1] == "/v1/orders"][0][2]
        share = saas.plans.platform_fee(store.load_account("1789"), 499)["creator_gets"]
        self.assertEqual(order_body["transfers"][0]["account"], "acc_L1")
        self.assertEqual(order_body["transfers"][0]["amount"], int(round(share * 100)))
        self.assertEqual(order_body["transfers"][0]["amount"], 49900)  # no fee on sales
        # wrong signature refused; right one delivers once
        self.assertEqual(anon.post(f"/creator/p/{prod['id']}/paid", json={"order_id": "order_S1", "payment_id": "pay_1", "signature": "x"}).status_code, 400)
        sig = hmac.new(b"sek", b"order_S1|pay_1", hashlib.sha256).hexdigest()
        dl = anon.post(f"/creator/p/{prod['id']}/paid", json={"order_id": "order_S1", "payment_id": "pay_1", "signature": sig}).get_json()["download"]
        body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_1", "order_id": "order_S1", "status": "captured", "amount": 49900}}}}).encode()
        wsig = hmac.new(b"whs", body, hashlib.sha256).hexdigest()
        self.assertEqual(anon.post("/billing/webhook", data=body, headers={"X-Razorpay-Signature": wsig}).status_code, 200)
        r = self.c.get("/api/shop").get_json()
        self.assertEqual((len(r["sales"]), r["products"][0]["sales"], r["sales"][0]["email"]), (1, 1, "fan@mail.com"))
        self.assertIn("Prompt Pack", anon.get(dl).get_data(as_text=True))
        f = anon.get(dl + "/file")
        self.assertEqual((f.status_code, f.data), (200, b"%PDF-pack"))
        self.assertEqual(anon.get("/d/nope-nope-nope/file").status_code, 404)
        # deleting the product keeps the buyer's download
        self.c.delete(f"/api/shop/products/{prod['id']}", json={})
        self.assertEqual(anon.get(dl + "/file").status_code, 200)
        self.assertEqual(anon.get(f"/creator/p/{prod['id']}").status_code, 404)
        # sales-page extras: discount, link delivery, FAQs, about, coupon, phone, stock limit, pixel, theme
        lp = self.c.put("/api/shop/products", json={
            "title": "Big Pack", "price": "199", "mrp": "399", "link": "https://drive.google.com/x", "benefits": ["39 prompts", ""],
            "faqs": [{"q": "How is it delivered?", "a": "By email."}, {"q": ""}], "about": "Hi, I'm Om",
            "coupons": [{"code": "om50", "kind": "pct", "value": 50}], "ask_phone": True, "stock": 5, "pixel": "12ab34", "theme": "dark"}).get_json()["product"]
        self.assertEqual((lp["mrp"], lp["faqs"], lp["benefits"], lp["coupons"][0]["code"], lp["pixel"], lp["stock"]),
                         (399, [{"q": "How is it delivered?", "a": "By email."}], ["39 prompts"], "OM50", "1234", 5))
        page = anon.get(f"/creator/p/{lp['id']}").get_data(as_text=True)
        for t in ("₹399", "50% off", "How is it delivered?", "Only 5 left", "Coupon code", "fbq('init', '1234')", "About me", 'class="dark'):
            self.assertIn(t, page)
        self.assertEqual(anon.post(f"/creator/p/{lp['id']}/coupon", json={"code": "nope"}).status_code, 400)
        self.assertEqual(anon.post(f"/creator/p/{lp['id']}/coupon", json={"code": "om50"}).get_json(), {"price": 99, "code": "OM50", "off": 100, "gst": 0, "bump": 0, "total": 99, "currency": "INR"})
        self.assertIn("mobile", anon.post(f"/creator/p/{lp['id']}/order", json={"email": "a@b.co"}).get_json()["error"])
        o = anon.post(f"/creator/p/{lp['id']}/order", json={"email": "a@b.co", "phone": "98765 43210", "coupon": "OM50"}).get_json()
        self.assertEqual(o["amount"], 9900)
        sig = hmac.new(b"sek", b"order_S1|pay_2", hashlib.sha256).hexdigest()
        dl2 = anon.post(f"/creator/p/{lp['id']}/paid", json={"order_id": "order_S1", "payment_id": "pay_2", "signature": sig}).get_json()["download"]
        self.assertIn("https://drive.google.com/x", anon.get(dl2).get_data(as_text=True))
        r = self.c.get("/api/shop").get_json()
        p2 = [x for x in r["products"] if x["id"] == lp["id"]][0]
        self.assertEqual((p2["coupons"][0]["used"], p2["stock_left"], r["sales"][0]["phone"], r["sales"][0]["coupon"]), (1, 4, "9876543210", "OM50"))
        # an original price not above the price is dropped; a file or a link is needed
        self.assertEqual(self.c.put("/api/shop/products", json={"title": "X", "price": 199, "mrp": 150, "link": "https://a.co"}).get_json()["product"]["mrp"], 0)
        self.assertIn("link", self.c.put("/api/shop/products", json={"title": "X", "price": 199}).get_json()["error"])
        # GST on top, a bump add-on, a US$ price and customers-decide pricing (US$, GST and bump need Creator: patched here)
        self.enterContext(mock.patch.object(saas.plans, "has", lambda a, f: True))
        put = lambda **d: self.c.put("/api/shop/products", json=d).get_json()
        addon = put(title="Food pack", price=99, link="https://a.co/food")["product"]
        self.assertIn("US$", put(title="Y", price=99, link="https://a.co", intl={"enabled": True})["error"])
        self.assertIn("GSTIN", put(title="Y", price=99, link="https://a.co", gst={"enabled": True, "gstin": "BAD"})["error"])
        main = put(title="Main", price=199, link="https://a.co/main", gst={"enabled": True, "pct": 18},
                   bump={"enabled": True, "id": addon["id"], "price": 49}, intl={"enabled": True, "usd": 5})["product"]
        self.assertEqual(main["bump"]["title"], "Food pack")
        self.assertIn("Food pack for ₹49", anon.get(f"/creator/p/{main['id']}").get_data(as_text=True))
        q = anon.post(f"/creator/p/{main['id']}/coupon", json={"bump": True}).get_json()
        self.assertEqual((q["price"], q["gst"], q["bump"], q["total"]), (199, 36, 49, 284))
        calls.clear()
        o = anon.post(f"/creator/p/{main['id']}/order", json={"email": "b@b.co", "bump": True}).get_json()
        self.assertEqual((o["amount"], o["currency"]), (28400, "INR"))
        body = [c for c in calls if c[1] == "/v1/orders"][0][2]
        self.assertEqual(body["transfers"][0]["amount"], int(round(saas.plans.platform_fee(store.load_account("1789"), 284)["creator_gets"] * 100)))
        sig = hmac.new(b"sek", b"order_S1|pay_3", hashlib.sha256).hexdigest()
        anon.post(f"/creator/p/{main['id']}/paid", json={"order_id": "order_S1", "payment_id": "pay_3", "signature": sig})
        self.assertEqual(store.get_json("s:shoporder:order_S1_b")["status"], "paid")  # the add-on is delivered too
        self.assertEqual([x["title"] for x in self.c.get("/api/shop").get_json()["sales"][:2]], ["Food pack", "Main"])
        calls.clear()
        o = anon.post(f"/creator/p/{main['id']}/order", json={"email": "c@c.co", "currency": "USD", "bump": True}).get_json()
        self.assertEqual((o["amount"], o["currency"]), (500, "USD"))  # US$: no GST, no add-on, paid out after capture
        self.assertNotIn("transfers", [c for c in calls if c[1] == "/v1/orders"][0][2])
        pw = put(title="PW", price=49, link="https://a.co/pw", price_mode="pwyw", intl={"enabled": True, "usd": 3})["product"]
        self.assertEqual((pw["price_mode"], pw["intl"]["enabled"]), ("pwyw", False))
        self.assertIn("at least ₹49", anon.post(f"/creator/p/{pw['id']}/coupon", json={"amount": 20}).get_json()["error"])
        self.assertEqual(anon.post(f"/creator/p/{pw['id']}/order", json={"email": "d@d.co", "amount": 150}).get_json()["amount"], 15000)
        self.assertIn("₹49+", anon.get(f"/creator/p/{pw['id']}").get_data(as_text=True))

    def test_store_locked_event_booking(self):
        import shop
        import users
        self.login()
        self.enterContext(mock.patch.dict(os.environ, RAZORPAY_KEY_ID="rzp_test_k", RAZORPAY_KEY_SECRET="sek"))
        u = users.by_email("om@example.com")
        u["payout"] = {"account_id": "acc_L1", "product_id": "p", "status": "activated"}
        users.save(u)
        n = {"i": 0}
        mails = []

        def rzp(method, url, json=None, timeout=None, auth=None):
            n["i"] += 1
            return Resp({"id": f"order_{n['i']}"})
        self.enterContext(mock.patch.object(shop.requests, "request", rzp))
        self.enterContext(mock.patch.object(shop, "_mail", lambda to, subject, html, reply_to=None: mails.append((to, subject)) or True))
        anon = saas.app.test_client()

        def buy(pid, **buyer):
            o = anon.post(f"/creator/p/{pid}/order", json={"email": "fan@x.co", **buyer})
            if o.status_code != 200:
                return o.get_json()
            oid = o.get_json()["order_id"]
            sig = hmac.new(b"sek", f"{oid}|pay_{oid}".encode(), hashlib.sha256).hexdigest()
            return anon.post(f"/creator/p/{pid}/paid", json={"order_id": oid, "payment_id": f"pay_{oid}", "signature": sig}).get_json()

        # locked content: no file needed; the access page shows the content
        self.assertIn("unlock", self.c.put("/api/shop/products", json={"type": "locked", "title": "VIP", "price": 49}).get_json()["error"])
        lk = self.c.put("/api/shop/products", json={"type": "locked", "title": "VIP list", "price": 49,
                                                    "content": "Join https://chat.example/vip and use code OM10"}).get_json()["product"]
        self.assertIn("Unlock · ₹49", anon.get(f"/creator/p/{lk['id']}").get_data(as_text=True))
        page = anon.get(buy(lk["id"])["download"]).get_data(as_text=True)
        self.assertIn("code OM10", page)
        self.assertIn('href="https://chat.example/vip"', page)
        # event: date in the future, seats, sold out
        start = time.strftime("%Y-%m-%dT19:30", time.gmtime(time.time() + 5 * 86400 + shop.IST))
        ev = self.c.put("/api/shop/products", json={"type": "event", "title": "Live class", "price": 99, "start": start,
                                                    "minutes": 90, "capacity": 1, "join_url": "https://meet.example/abc"}).get_json()["product"]
        self.assertIn("1 seat left", anon.get(f"/creator/p/{ev['id']}").get_data(as_text=True))
        page = anon.get(buy(ev["id"])["download"]).get_data(as_text=True)
        self.assertIn("https://meet.example/abc", page)
        self.assertIn("calendar.google.com", page)
        self.assertIn("Sold out", anon.get(f"/creator/p/{ev['id']}").get_data(as_text=True))
        self.assertEqual(buy(ev["id"])["error"], "Sold out.")
        self.assertIn("past", self.c.put("/api/shop/products", json={"type": "event", "title": "Old", "price": 99,
                                                                     "start": "2020-01-01T10:00"}).get_json()["error"])
        # booking: free slots, a slot is held while paying and booked after
        bk = self.c.put("/api/shop/products", json={"type": "booking", "title": "1:1 call", "price": 499, "minutes": 30,
                                                    "days": [0, 1, 2, 3, 4, 5, 6], "from": "18:00", "to": "19:00", "ahead": 7,
                                                    "notice": 0}).get_json()["product"]
        days = anon.get(f"/creator/p/{bk['id']}/slots").get_json()["days"]
        first = days[-1]["slots"][0]["ts"]
        self.assertEqual(len(days[-1]["slots"]), 2)  # 18:00 and 18:30
        self.assertIn("name", buy(bk["id"], slot=first)["error"])
        anon.post(f"/creator/p/{bk['id']}/order", json={"email": "a@x.co", "name": "A", "slot": first})  # held, not paid
        self.assertIn("taken", buy(bk["id"], name="B", slot=first)["error"])
        store.redis("DEL", f"s:slothold:{bk['id']}:{first}")
        r = buy(bk["id"], name="Riya", slot=first)
        self.assertIn("/d/", r["download"])
        free = [t["ts"] for d in anon.get(f"/creator/p/{bk['id']}/slots").get_json()["days"] for t in d["slots"]]
        self.assertNotIn(first, free)
        self.assertTrue(any(to == "om@example.com" and "New booking" in sub for to, sub in mails))
        sales = self.c.get("/api/shop").get_json()["sales"]
        self.assertEqual(sales[0]["name"], "Riya")
        # reminders: events/bookings in the next 24 hours get one email
        self.assertEqual(shop.send_reminders(now=first - 3600), 1)
        self.assertEqual(shop.send_reminders(now=first - 1800), 0)

    def test_product_page_without_payouts_cant_buy(self):
        import shop
        self.login()
        self.enterContext(mock.patch.dict(os.environ, RAZORPAY_KEY_ID="rzp_test_k", RAZORPAY_KEY_SECRET="sek"))
        store.set_json(store.account_key("1789", "shop"), [{"id": "abcdef1234", "title": "Pack", "price": 99, "file_id": "x", "enabled": True}])
        anon = saas.app.test_client()
        page = anon.get("/creator/p/abcdef1234").get_data(as_text=True)
        self.assertIn("isn't on sale right now", page)
        self.assertNotIn("Only you see this", page)  # buyers never see the creator's setup hint
        mine = self.c.get("/creator/p/abcdef1234").get_data(as_text=True)
        self.assertIn("Only you see this", mine)
        self.assertIn("Connect Razorpay", mine)
        self.assertEqual(anon.post("/creator/p/abcdef1234/order", json={"email": "a@b.co"}).status_code, 400)
        self.assertFalse(shop.can_sell({}))

    def test_own_razorpay_keys(self):
        """Creators connect their own Razorpay keys: orders are made on their account (no transfer, no fee), the payment is
        checked with their secret, and a payment whose buyer closed the page is found and delivered later."""
        import shop
        self.login()
        self.enterContext(mock.patch.dict(os.environ, {"RAZORPAY_KEY_ID": "", "RAZORPAY_KEY_SECRET": "", "SECRET_KEY": "test-secret"}))
        self.enterContext(mock.patch.object(shop.requests, "post", lambda *a, **k: Resp({"id": "email"})))
        calls, paid = [], {}

        def rzp(method, url, json=None, timeout=None, auth=None, params=None):
            calls.append((method, url.replace(shop.API, ""), json, auth))
            path = url.replace(shop.API, "")
            if auth != ("rzp_live_Abc12345XYZ", "s3cretS3cretS3cret99"):
                return Resp({"error": {"description": "Authentication failed"}}, 401)
            if path == "/v1/orders" and method == "GET":
                return Resp({"items": []})
            if path == "/v1/orders":
                n = sum(1 for c in calls if c[1] == "/v1/orders" and c[0] == "POST")
                return Resp({"id": f"order_O{n}"})
            if path.startswith("/v1/payments/") and method == "GET":
                pid = path.split("/")[3]
                return Resp({"id": pid, "order_id": paid.get(pid, "order_O1"), "status": "authorized", "amount": 19900, "currency": "INR"})
            if path.endswith("/capture"):
                return Resp({"status": "captured"})
            if path.startswith("/v1/orders/") and path.endswith("/payments"):
                oid = path.split("/")[3]
                return Resp({"items": [{"id": "pay_late", "status": "captured", "amount": 19900}] if oid == "order_O2" else []})
            return Resp({}, 404)
        self.enterContext(mock.patch.object(shop.requests, "request", lambda m, u, **k: rzp(m, u, **k)))
        self.enterContext(mock.patch.object(shop.requests, "get", lambda u, **k: rzp("GET", u, **k)))
        anon = saas.app.test_client()
        # wrong format, wrong keys, then right keys; the secret never comes back and is stored encrypted
        self.assertIn("rzp_live_", self.c.put("/api/shop/keys", json={"key_id": "abc", "key_secret": "x" * 20}).get_json()["error"])
        self.assertIn("wrong", self.c.put("/api/shop/keys", json={"key_id": "rzp_live_Abc12345XYZ", "key_secret": "wrongwrongwrong123"}).get_json()["error"])
        k = self.c.put("/api/shop/keys", json={"key_id": " rzp_live_Abc12345XYZ ", "key_secret": "s3cretS3cretS3cret99"}).get_json()["keys"]
        self.assertEqual((k["connected"], k["test"]), (True, False))
        self.assertNotIn("s3cretS3cret", json.dumps(users.by_email("om@example.com")))
        self.assertNotIn("s3cretS3cret", self.c.get("/api/shop").get_data(as_text=True))
        self.assertTrue(self.c.get("/api/shop").get_json()["can_sell"])
        # an order on the creator's account: their key in Checkout, no transfer, the whole price is theirs
        prod = self.c.put("/api/shop/products", json={"title": "Pack", "price": 199, "link": "https://a.co/p"}).get_json()["product"]
        self.assertIn("Buy now", anon.get(f"/creator/p/{prod['id']}").get_data(as_text=True))
        o = anon.post(f"/creator/p/{prod['id']}/order", json={"email": "fan@x.co"}).get_json()
        self.assertEqual((o["key"], o["order_id"]), ("rzp_live_Abc12345XYZ", "order_O1"))
        body = [c for c in calls if c[1] == "/v1/orders" and c[0] == "POST"][0][2]
        self.assertNotIn("transfers", body)
        # signed with the creator's secret (ours is refused); an authorised payment is captured
        bad = hmac.new(b"sek", b"order_O1|pay_1", hashlib.sha256).hexdigest()
        self.assertEqual(anon.post(f"/creator/p/{prod['id']}/paid", json={"order_id": "order_O1", "payment_id": "pay_1", "signature": bad}).status_code, 400)
        sig = hmac.new(b"s3cretS3cretS3cret99", b"order_O1|pay_1", hashlib.sha256).hexdigest()
        r = anon.post(f"/creator/p/{prod['id']}/paid", json={"order_id": "order_O1", "payment_id": "pay_1", "signature": sig})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(any(c[1] == "/v1/payments/pay_1/capture" for c in calls))
        sale = self.c.get("/api/shop").get_json()["sales"][0]
        self.assertEqual((sale["price"], sale["creator_gets"]), (199, 199))
        self.assertEqual(saas.payouts_list(store.load_account("1789"))[0]["status"], "own")
        # a buyer who closes the page after paying still gets it: the check runs ~2 minutes later
        anon.post(f"/creator/p/{prod['id']}/order", json={"email": "late@x.co"})
        paid["pay_late"] = "order_O2"
        self.assertEqual(shop.reconcile_own(now=time.time()), 0)  # too early
        self.assertEqual(shop.reconcile_own(now=time.time() + 200), 1)
        self.assertEqual(store.get_json("s:shoporder:order_O2")["status"], "paid")
        self.assertEqual(shop.reconcile_own(now=time.time() + 400), 0)  # once
        # disconnecting stops new orders
        self.assertFalse(self.c.delete("/api/shop/keys", json={}).get_json()["keys"]["connected"])
        self.assertEqual(anon.post(f"/creator/p/{prod['id']}/order", json={"email": "a@b.co"}).status_code, 400)

    def test_private_files(self):
        import files
        self.login()
        # off unless the username is in FILES_ACCOUNTS
        self.assertNotIn("/app/files", self.c.get("/app/plan").get_data(as_text=True))
        self.assertEqual(self.c.get("/api/files").status_code, 403)
        self.assertEqual(self.c.get("/app/files").status_code, 302)
        self.enterContext(mock.patch.dict(os.environ, FILES_ACCOUNTS="@Creator", BLOB_READ_WRITE_TOKEN="vercel_blob_rw_store9_secret"))
        blobs = {}

        def put(url, params=None, data=None, headers=None, timeout=None):
            path = params["pathname"]
            self.assertEqual(headers["x-vercel-blob-store-id"], "store9")
            if headers["x-vercel-blob-access"] != "private":
                return Resp({}, 400)
            blobs[path] = data
            return Resp({"url": f"https://store9.private.blob.vercel-storage.com/{path}", "pathname": path})

        def get(url, headers=None, timeout=None):
            path = url.split(".com/", 1)[1]
            r = Resp({}, 200 if path in blobs and headers["authorization"].endswith("secret") else 404)
            r.content, r.headers = blobs.get(path, b""), {"content-type": "application/pdf"}
            return r

        def post(url, json=None, headers=None, timeout=None):
            for u in json["urls"]:
                blobs.pop(u.split(".com/", 1)[1], None)
            return Resp({})
        self.enterContext(mock.patch.object(files.requests, "put", put))
        self.enterContext(mock.patch.object(files.requests, "get", get))
        self.enterContext(mock.patch.object(files.requests, "post", post))
        self.assertIn("/app/files", self.c.get("/app/plan").get_data(as_text=True))
        self.assertEqual(self.c.get("/app/files").status_code, 200)
        up = lambda name, body, hdr=True: self.c.post("/api/files", data={"file": (io.BytesIO(body), name)},
                                                      headers={"X-Upload": "1"} if hdr else {}, content_type="multipart/form-data")
        self.assertEqual(up("guide.pdf", b"%PDF", hdr=False).status_code, 415)  # cross-site forms can't upload
        self.assertIn("isn't allowed", up("run.exe", b"MZ").get_json()["error"])
        self.assertIn("over 4 MB", up("big.pdf", b"x" * (4 * 1024 * 1024 + 1)).get_json()["error"])
        f = up("My Guide!.pdf", b"%PDF-1").get_json()["file"]
        self.assertEqual(f["name"], "My-Guide-.pdf")
        self.assertEqual(f["url"], f"/f/{f['id']}/My-Guide-.pdf")
        # anyone with the link can open it (no login), a wrong name can't
        r = saas.app.test_client().get(f["url"])
        self.assertEqual((r.status_code, r.data, r.mimetype), (200, b"%PDF-1", "application/pdf"))
        self.assertEqual(saas.app.test_client().get(f"/f/{f['id']}/other.pdf").status_code, 404)
        self.assertEqual([x["id"] for x in self.c.get("/api/files").get_json()["files"]], [f["id"]])
        # delete: gone from the list, the store and the link
        self.assertTrue(self.c.delete(f"/api/files/{f['id']}", json={}).get_json()["ok"])
        self.assertEqual(self.c.get("/api/files").get_json()["files"], [])
        self.assertEqual(blobs, {})
        self.assertEqual(saas.app.test_client().get(f["url"]).status_code, 404)

    def test_youtube_demo(self):
        self.c.get("/demo")
        st = self.c.get("/api/youtube").get_json()
        self.assertEqual((st["channel"]["title"], len(st["items"])), ("Demo channel", 2))
        self.assertEqual(self.c.post("/api/youtube/token", json={}).status_code, 403)
        v = self.c.post("/api/youtube/videos/demo1/approve", json={}).get_json()["item"]
        self.assertEqual(v["status"], "scheduled")
        self.assertEqual(self.c.get("/app/youtube").status_code, 200)

    def test_sales_tracking_and_utm(self):
        self.login()
        self.assertEqual(self.c.post("/api/products", json={"name": "", "price": 1}).status_code, 400)
        self.assertEqual(self.c.post("/api/products", json={"name": "X", "price": "abc"}).status_code, 400)
        self.assertEqual(self.c.post("/api/products", json={"name": "X", "price": 9, "thanks_url": "javascript:alert(1)"}).status_code, 400)
        prods = self.c.post("/api/products", json={"name": "Prompt pack", "price": "₹149"}).get_json()["products"]
        self.c.post("/api/products", json={"name": "Course", "price": 999, "thanks_url": "https://me.com/thanks"})
        pid, pid2 = [p["id"] for p in self.c.get("/api/sales").get_json()["products"]]
        self.assertTrue(prods[0]["link"].endswith(f"/s/{pid}"))
        with mock.patch.object(engine, "PUBLIC_URL", "https://replyinbox.in"):
            self.put_rule("kw:GUIDE", keywords=["GUIDE"], require_follow=False, comment_reply="", dm="Buy https://shop.com/p", label="Prompts reel")
            self.hook(dm("GUIDE", sender="51"))
            code = __import__("re").search(r"/l/([0-9a-f]{10})", json.dumps(self.ig.messages()[-1])).group(1)
        self.c.get("/logout")
        buyer = saas.app.test_client()
        r = buyer.get(f"/l/{code}")
        self.assertIn("utm_campaign=prompts-reel", r.location)
        r = buyer.get(f"/s/{pid}")  # the payment page sends the buyer back here
        self.assertEqual(r.status_code, 200)
        self.assertIn("Payment received", r.get_data(as_text=True))
        buyer.get(f"/s/{pid}")  # a refresh isn't a second sale
        self.assertEqual(buyer.get(f"/s/{pid2}?order=ord_1").location, "https://me.com/thanks")
        buyer.get(f"/s/{pid2}?order=ord_1")
        saas.app.test_client().get(f"/s/{pid}")  # someone who never tapped a DM link
        self.assertEqual(buyer.get("/s/ffffffffffff").status_code, 404)
        self.login()
        s = self.c.get("/api/sales").get_json()
        self.assertEqual((s["sales"], s["revenue"]), (3, 149 + 999 + 149))
        self.assertEqual(s["by_rule"]["kw:GUIDE"], {"sales": 2, "revenue": 1148, "link_clicks": 1})
        self.assertEqual(s["daily"][-1]["revenue"], 1297)
        self.assertEqual(s["recent"][0]["key"], "")
        self.assertEqual(self.c.get("/api/rules/kw:GUIDE/insights").get_json()["last30"]["revenue"], 1148)
        # UTM off: links go out as they are; existing utm tags are never touched
        self.c.put("/api/utm", json={"on": False})
        self.assertEqual(saas.app.test_client().get(f"/l/{code}").location, "https://shop.com/p")
        self.assertEqual(engine.with_utm("https://a.com/?utm_source=yt", "x"), "https://a.com/?utm_source=yt")
        self.assertEqual(engine.campaign_of("18001234567890", {}), "reel-567890")
        self.c.delete(f"/api/products/{pid}", json={})
        self.assertEqual(saas.app.test_client().get(f"/s/{pid}").status_code, 404)
        self.assertEqual(self.c.get("/app/sales").status_code, 200)

    def test_health_alerts(self):
        import push
        self.login()
        notes = []
        with mock.patch.object(push, "notify", lambda acc, title, body, url="/app": notes.append(title) or 1):
            acc = store.load_account("1789")
            store.redis("DEL", store.account_key("1789", "counts"))
            self.put_rule("kw:A", keywords=["A"], require_follow=False, comment_reply="", dm="hi")
            acc["dm_limit"] = 5
            store.save_account(acc)
            for i in range(5):
                self.hook(dm("A", sender=f"6{i}", mid=f"h{i}"))
            self.assertEqual([n for n in notes if "DM" in n], ["80% of your DMs used ⚠️", "Monthly DM limit reached ⛔"])
            notes.clear()
            self.ig.dead = True
            store.redis("DEL", store.account_key("1789", "counts"))
            self.hook(dm("A", sender="69", mid="h9"))
            store.redis("DEL", store.account_key("1789", "counts"))
            self.hook(dm("A", sender="70", mid="h10"))
            self.assertEqual(notes.count("Instagram logged you out ⚠️"), 1)  # once a day, not on every failure
            self.ig.dead = False
            store.redis("DEL", store.account_key("1789", "token_dead"))
            notes.clear()
            acc = store.load_account("1789")
            for i in range(engine.REFUSED_ALERT):
                engine.add_retry(acc, f"cm{i}", {"key": "kw:A"})
            self.assertEqual(notes, ["Instagram is refusing DMs"])
            notes.clear()
            self.c.put("/api/notifications/prefs", json={"health": False, "lead": True, "handoff": True, "sale": True})
            store.redis("DEL", f"s:seen:1789:alert:refused")
            engine.add_retry(store.load_account("1789"), "cmx", {"key": "kw:A"})
            self.assertEqual(notes, [])
        self.assertIn("health", [a["action"] for a in self.c.get("/api/activity?all=1").get_json()])

    def test_pages_render(self):
        for path in ("/", "/privacy", "/terms", "/data-deletion"):
            self.assertEqual(self.c.get(path).status_code, 200, path)
        self.login()
        home = self.c.get("/")  # logged in: the landing page still shows, with a way back to the dashboard
        self.assertEqual(home.status_code, 200)
        self.assertIn('href="/app">Open dashboard', home.get_data(as_text=True))
        self.assertIn("@creator", self.c.get("/app").get_data(as_text=True))

    def course_setup(self):
        import shop
        import users
        self.login()
        self.enterContext(mock.patch.dict(os.environ, RAZORPAY_KEY_ID="rzp_test_k", RAZORPAY_KEY_SECRET="sek", RAZORPAY_WEBHOOK_SECRET="whs"))
        u = users.by_email("om@example.com")
        u["payout"] = {"account_id": "acc_L1", "product_id": "p", "status": "activated"}
        users.save(u)
        self.rzp_calls, self.mails = [], []

        def rzp(method, url, json=None, timeout=None, auth=None):
            self.rzp_calls.append((method, url.replace(shop.API, ""), json))
            return Resp({"id": f"order_C{len(self.rzp_calls)}"})
        self.enterContext(mock.patch.object(shop.requests, "request", rzp))
        self.enterContext(mock.patch.object(shop, "_mail", lambda to, subject, html, reply_to=None: self.mails.append((to, subject, html)) or True))
        cid = self.c.post("/api/courses", json={"title": "Reels Mastery"}).get_json()["id"]
        return cid

    def course_body(self, cid, **over):
        c = self.c.get(f"/api/courses/{cid}").get_json()["course"]
        c.update(status="published", price=999, slug="reels", desc="Learn **reels**.", benefits=["Hook formulas"],
                 faqs=[{"q": "Refunds?", "a": "7 days."}], show_enrolled=True,
                 modules=[{"id": "m1", "title": "Basics", "live": True, "unlock": "now", "lessons": [
                              {"id": "l1", "type": "video", "title": "Intro", "live": True, "free": True, "video": "https://youtu.be/abcdefgh123"},
                              {"id": "l2", "type": "quiz", "title": "Check", "live": True, "pass_pct": 50,
                               "questions": [{"q": "2+2?", "options": ["3", "4"], "answer": 1}, {"q": "Sky?", "options": ["blue", "green"], "answer": 0}]}]},
                          {"id": "m2", "title": "Advanced", "live": True, "unlock": "after_prev", "lessons": [
                              {"id": "l3", "type": "assignment", "title": "Make a reel", "live": True, "body": "Post one reel."},
                              {"id": "l4", "type": "text", "title": "Draft lesson", "live": False}]},
                          {"id": "m3", "title": "Bonus", "live": True, "unlock": "delay", "delay": 7, "lessons": [
                              {"id": "l5", "type": "text", "title": "Bonus tips", "live": True, "body": "Tips"}]}],
                 cert={"enabled": True, "signer": "Om"}, coupons=[{"code": "om10", "kind": "pct", "value": 10, "max": 5}])
        c.update(over)
        r = self.c.put(f"/api/courses/{cid}", json=c)
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()["course"]

    def test_course_editor_and_sales_page(self):
        cid = self.course_setup()
        self.assertEqual(self.c.get("/app/courses").status_code, 200)
        self.assertIn("Edit course", self.c.get(f"/app/courses/{cid}").get_data(as_text=True))
        anon = saas.app.test_client()
        c = self.c.get(f"/api/courses/{cid}").get_json()["course"]
        self.assertEqual(c["status"], "draft")
        self.assertEqual(anon.get(f"/creator/c/{c['slug']}").status_code, 404)  # drafts are private
        self.assertEqual(self.c.get(f"/creator/c/{c['slug']}").status_code, 200)  # but the owner sees them
        # validation
        bad = self.c.put(f"/api/courses/{cid}", json={**c, "discount": True, "price": 500, "sale_price": 600}).get_json()
        self.assertIn("lower", bad["error"])
        c = self.course_body(cid, discount=True, sale_price=499)
        self.assertEqual((c["slug"], c["price"], c["sale_price"]), ("reels", 999, 499))
        page = anon.get("/creator/c/reels").get_data(as_text=True)
        for s in ("Reels Mastery", "₹499", "₹999", "50% off", "Hook formulas", "Refunds?", "Free preview", "Certificate", "<b>reels</b>"):
            self.assertIn(s, page)
        self.assertNotIn("Draft lesson", page)
        # free preview lesson is public, paid ones are not
        self.assertIn("youtube-nocookie.com/embed/abcdefgh123", anon.get("/creator/c/reels/preview/l1").get_data(as_text=True))
        self.assertEqual(anon.get("/creator/c/reels/preview/l2").status_code, 404)
        self.assertEqual(anon.get(f"/learn/{cid}/l2").status_code, 302)
        # owner preview of the student views
        self.assertIn("Preview", self.c.get(f"/learn/{cid}").get_data(as_text=True))
        self.assertIn("Lesson 2/2", self.c.get(f"/learn/{cid}/l2").get_data(as_text=True))
        rows = self.c.get("/api/courses").get_json()
        self.assertEqual(rows["courses"][0]["lessons"], 4)
        self.assertGreaterEqual(rows["courses"][0]["views"], 1)  # visitors count, the owner doesn't
        # signed-out visitors can't use the editor API
        self.assertIn(anon.get(f"/api/courses/{cid}").status_code, (302, 401, 403, 404))

    def test_course_paid_enrol_and_learning(self):
        import courses
        cid = self.course_setup()
        self.course_body(cid)
        anon = saas.app.test_client()
        self.assertIn("coupon", anon.post("/creator/c/reels/order", json={"name": "Fan", "email": "fan@x.co", "coupon": "NOPE"}).get_json()["error"])
        o = anon.post("/creator/c/reels/order", json={"name": "Fan", "email": "Fan@X.co", "coupon": "om10"}).get_json()
        self.assertEqual(o["amount"], 89900)  # 10% off ₹999
        body = [x for x in self.rzp_calls if x[1] == "/v1/orders"][-1][2]
        self.assertEqual(body["transfers"][0]["account"], "acc_L1")
        self.assertEqual(body["transfers"][0]["amount"], 89900)  # no fee on sales
        sig = hmac.new(b"sek", f"{o['order_id']}|pay_c1".encode(), hashlib.sha256).hexdigest()
        self.assertEqual(anon.post("/creator/c/reels/paid", json={"order_id": o["order_id"], "payment_id": "pay_c1", "signature": "x"}).status_code, 400)
        nxt = anon.post("/creator/c/reels/paid", json={"order_id": o["order_id"], "payment_id": "pay_c1", "signature": sig}).get_json()["next"]
        self.assertEqual(nxt, f"/learn/{cid}")
        # the webhook for the same payment doesn't enrol twice
        wb = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_c1", "order_id": o["order_id"], "status": "captured", "amount": 89900}}}}).encode()
        anon.post("/billing/webhook", data=wb, headers={"X-Razorpay-Signature": hmac.new(b"whs", wb, hashlib.sha256).hexdigest()})
        c = courses.get(cid)
        self.assertEqual((c["sales"], c["revenue"], c["coupons"][0]["used"]), (1, 899, 1))
        self.assertTrue(any("You're in" in m[1] and "/learn/in/" in m[2] for m in self.mails))
        dash = anon.get(nxt).get_data(as_text=True)
        self.assertIn("Start course", dash)
        self.assertIn("Finish the previous module", dash)  # after_prev drip
        self.assertIn("Unlocks on", dash)  # delay drip
        self.assertEqual(anon.get(f"/learn/{cid}/l3").status_code, 302)  # locked
        self.assertEqual(anon.get(f"/learn/{cid}/l4").status_code, 404)  # draft
        self.assertIn("Mark as complete", anon.get(f"/learn/{cid}/l1").get_data(as_text=True))
        self.assertEqual(anon.post(f"/learn/{cid}/l1/done", json={}).get_json()["pct"], 25)
        # quiz: fail, then pass (passing completes it)
        self.assertFalse(anon.post(f"/learn/{cid}/l2/quiz", json={"answers": [0, 1]}).get_json()["result"]["passed"])
        r = anon.post(f"/learn/{cid}/l2/quiz", json={"answers": [1, 1]}).get_json()["result"]
        self.assertEqual((r["passed"], r["score"]), (True, 50))
        self.assertEqual(anon.post(f"/learn/{cid}/l3/work", json={"text": ""}).status_code, 400)
        self.assertEqual(anon.get(f"/learn/{cid}/l3").status_code, 200)  # module 2 unlocked now
        anon.post(f"/learn/{cid}/l3/work", json={"text": "My reel", "link": "https://instagram.com/reel/x"})
        # creator reviews the assignment
        st = self.c.get(f"/api/courses/{cid}/students").get_json()["students"]
        self.assertEqual((st[0]["email"], st[0]["work"][0]["text"]), ("fan@x.co", "My reel"))
        self.assertEqual(self.c.put(f"/api/courses/{cid}/review", json={"email": "fan@x.co", "lesson": "l3", "grade": "A", "feedback": "Great"}).status_code, 200)
        self.assertIn("Great", anon.get(f"/learn/{cid}/l3").get_data(as_text=True))
        self.assertIn("fan@x.co", self.c.get(f"/api/courses/{cid}/students.csv").get_data(as_text=True))
        # bonus module unlocks after 7 days; then 100% gives the certificate
        e = courses.enrollment(cid, "fan@x.co")
        e["at"] -= 8 * 86400
        store.set_json(f"s:enr:{cid}:fan@x.co", e)
        self.assertEqual(anon.post(f"/learn/{cid}/l5/done", json={}).get_json()["pct"], 100)
        dash = anon.get(f"/learn/{cid}").get_data(as_text=True)
        cert = re.search(r'/cert/([0-9a-f]{12})', dash).group(1)
        page = saas.app.test_client().get(f"/cert/{cert}").get_data(as_text=True)
        self.assertIn("Fan", page)
        self.assertIn("Reels Mastery", page)
        self.assertEqual(saas.app.test_client().get("/cert/000000000000").status_code, 404)
        # "My courses" needs a real sign-in (the emailed link), not just a purchase in this browser
        self.assertIn("Send code", anon.get("/learn").get_data(as_text=True))
        tok = courses.magic_link("fan@x.co", cid).rsplit("/", 1)[1]
        anon.get(f"/learn/in/{tok}")
        self.assertIn("100% complete", anon.get("/learn").get_data(as_text=True))

    def test_course_free_signin_and_validity(self):
        import courses
        cid = self.course_setup()
        self.course_body(cid, price_mode="pwyw", min_price=0, validity={"kind": "limited", "months": 1}, ask_phone=True)
        anon = saas.app.test_client()
        self.assertIn("mobile", anon.post("/creator/c/reels/order", json={"name": "A", "email": "a@x.co"}).get_json()["error"])
        r = anon.post("/creator/c/reels/order", json={"name": "A", "email": "a@x.co", "phone": "9876543210", "amount": 0}).get_json()
        self.assertEqual((r["free"], r["next"]), (True, f"/learn/{cid}"))
        self.assertEqual(anon.get(f"/learn/{cid}").status_code, 200)
        self.assertEqual(courses.enrollment(cid, "a@x.co")["phone"], "9876543210")
        # pay-what-you-want with an amount goes to Razorpay
        self.assertEqual(anon.post("/creator/c/reels/order", json={"name": "B", "email": "b@x.co", "phone": "9876543210", "amount": 200}).get_json()["amount"], 20000)
        # sign in on another device with an email code, and with the magic link
        other = saas.app.test_client()
        self.assertIn("Send code", other.get("/learn").get_data(as_text=True))
        other.post("/learn/start", json={"email": "a@x.co"})
        self.assertEqual(other.post("/learn/verify", json={"email": "a@x.co", "code": self.codes["a@x.co"]}).get_json()["next"], "/learn")
        self.assertIn("Reels Mastery", other.get("/learn").get_data(as_text=True))
        third = saas.app.test_client()
        tok = courses.magic_link("a@x.co", cid).rsplit("/", 1)[1]
        self.assertTrue(third.get(f"/learn/in/{tok}").location.endswith(f"/learn/{cid}"))
        self.assertEqual(third.get("/learn/in/bad-token-bad-token-bad").location, "/learn")
        # access ends after the validity period
        e = courses.enrollment(cid, "a@x.co")
        e["until"] = int(time.time()) - 10
        store.set_json(f"s:enr:{cid}:a@x.co", e)
        self.assertIn("has ended", anon.get(f"/learn/{cid}").get_data(as_text=True))
        self.assertEqual(anon.get(f"/learn/{cid}/l1").status_code, 302)
        self.assertEqual(anon.post(f"/learn/{cid}/l1/done", json={}).status_code, 403)
        # unpublishing stops new sales; deleting keeps students' access
        self.course_body(cid, status="unpublished")
        self.assertEqual(saas.app.test_client().get("/creator/c/reels").status_code, 404)
        self.assertEqual(self.c.delete(f"/api/courses/{cid}", json={}).status_code, 200)
        self.assertEqual(self.c.get("/api/courses").get_json()["courses"], [])

    def test_course_live_sessions_and_embeds(self):
        import courses
        self.assertEqual(courses.embed("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?rel=0&modestbranding=1")
        self.assertEqual(courses.embed("https://vimeo.com/123456"), "https://player.vimeo.com/video/123456")
        self.assertEqual(courses.embed("https://www.loom.com/share/abc123"), "https://www.loom.com/embed/abc123")
        self.assertEqual(courses.embed("https://evil.com/x"), "")
        cid = self.course_setup()
        today = time.strftime("%Y-%m-%d", time.gmtime(time.time() + saas.shop.IST))
        later = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 20 * 86400 + saas.shop.IST))
        self.assertIn("days", self.c.put(f"/api/courses/{cid}", json={**self.c.get(f"/api/courses/{cid}").get_json()["course"],
                                                                     "live": {"enabled": True}}).get_json().get("error", "days"))
        c = self.course_body(cid, live={"enabled": True, "link": "https://zoom.us/j/1", "days": [0, 1, 2, 3, 4, 5, 6], "start": "20:00", "end": "21:00",
                                        "from": today, "to": later, "title": "Weekly Q&A"})
        s = courses.sessions(c)
        self.assertEqual(len(s), 21)
        self.assertIn("Weekly Q&amp;A", self.c.get(f"/learn/{cid}").get_data(as_text=True))
        self.assertIn("21 live classes", saas.app.test_client().get("/creator/c/reels").get_data(as_text=True))

    def test_course_gst_bump_usd_and_extras(self):
        import courses
        import shop
        cid = self.course_setup()
        other = self.c.post("/api/courses", json={"title": "Hook Vault"}).get_json()["id"]
        self.assertIn("GSTIN", self.c.put(f"/api/courses/{cid}", json={**self.c.get(f"/api/courses/{cid}").get_json()["course"],
                                                                      "gst": {"enabled": True, "gstin": "BAD"}}).get_json()["error"])
        self.assertIn("Measurement", self.c.put(f"/api/courses/{cid}", json={**self.c.get(f"/api/courses/{cid}").get_json()["course"], "ga": "UA-1"}).get_json()["error"])
        opts = self.c.get(f"/api/courses/{cid}").get_json()["bump_options"]
        self.assertEqual([o["id"] for o in opts], [other])
        self.course_body(cid, gst={"enabled": True, "pct": 18, "gstin": "07ABCDE1234F1Z5", "name": "Om Media"},
                         bump={"enabled": True, "kind": "course", "id": other, "price": 199, "desc": "100 hooks"},
                         intl={"enabled": True, "usd": 29, "usd_sale": 19}, ga="g-ab12cd34ef",
                         community={"enabled": True, "kind": "whatsapp", "link": "https://chat.whatsapp.com/xyz"},
                         emails=[{"days": 1, "subject": "Day 1 {name}", "body": "Hi {name}, start {course}."},
                                 {"days": 5, "subject": "Stuck?", "body": "Finish it!", "unfinished": True}])
        anon = saas.app.test_client()
        page = anon.get("/creator/c/reels").get_data(as_text=True)
        for t in ("+ 18% GST", "Yes, add Hook Vault for ₹199", "$19", "G-AB12CD34EF", "Private WhatsApp group", 'data-cur="INR"'):
            self.assertIn(t, page)
        self.assertNotIn("chat.whatsapp.com", page)  # the invite is for students only
        self.assertIn('data-cur="USD"', anon.get("/creator/c/reels", headers={"x-vercel-ip-country": "US"}).get_data(as_text=True))
        # ₹999 + 18% GST + ₹199 bump, coupon 10% on the course only
        o = anon.post("/creator/c/reels/order", json={"name": "Fan", "email": "fan@x.co", "coupon": "OM10", "bump": True}).get_json()
        self.assertEqual(o["amount"], (899 + 162 + 199) * 100)
        sig = hmac.new(b"sek", f"{o['order_id']}|pay_g1".encode(), hashlib.sha256).hexdigest()
        anon.post("/creator/c/reels/paid", json={"order_id": o["order_id"], "payment_id": "pay_g1", "signature": sig})
        self.assertTrue(courses.enrollment(other, "fan@x.co"))  # the bump course
        self.assertEqual((courses.get(cid)["revenue"], courses.get(other)["revenue"]), (899 + 162, 199))
        welcome = [m[2] for m in self.mails if "Reels Mastery" in m[1]][0]
        for t in ("GST 18%", "₹162", "Hook Vault", "₹1,260", "07ABCDE1234F1Z5", "chat.whatsapp.com/xyz"):
            self.assertIn(t, welcome)
        self.assertIn("Join the WhatsApp group", anon.get(f"/learn/{cid}").get_data(as_text=True))
        # dollars: no GST, no bump, no transfer in the order; the share is transferred after capture
        o2 = anon.post("/creator/c/reels/order", json={"name": "Amy", "email": "amy@x.co", "currency": "USD", "bump": True}).get_json()
        self.assertEqual((o2["amount"], o2["currency"]), (1900, "USD"))
        body = [x for x in self.rzp_calls if x[1] == "/v1/orders"][-1][2]
        self.assertNotIn("transfers", body)
        n = len(self.rzp_calls)
        wb = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_u1", "order_id": o2["order_id"], "status": "captured", "amount": 1900}}}}).encode()
        anon.post("/billing/webhook", data=wb, headers={"X-Razorpay-Signature": hmac.new(b"whs", wb, hashlib.sha256).hexdigest()})
        self.assertTrue(courses.enrollment(cid, "amy@x.co"))
        tr = [x for x in self.rzp_calls[n:] if x[1] == "/v1/payments/pay_u1/transfers"]
        self.assertEqual(tr[0][2]["transfers"][0]["currency"], "INR")
        self.assertEqual(store.get_json(f"s:shoporder:{o2['order_id']}")["transfer"], "done")
        # automatic emails: day 1 once; day 5 only while unfinished; never weeks later
        e = courses.enrollment(cid, "fan@x.co")
        self.mails.clear()
        self.assertEqual(courses.send_sequences(now=e["at"] + 3600), 0)
        self.assertEqual(courses.send_sequences(now=e["at"] + 86400 + 60), 2)  # fan and amy
        self.assertEqual(courses.send_sequences(now=e["at"] + 86400 + 120), 0)
        self.assertIn("Day 1 Fan", [m[1] for m in self.mails])
        self.assertIn("Hi Fan, start Reels Mastery.", self.mails[0][2] + self.mails[1][2])
        self.assertEqual(courses.send_sequences(now=e["at"] + 40 * 86400), 0)

    def test_course_bump_product_and_video_upload(self):
        import courses
        import files
        import videos
        cid = self.course_setup()
        self.enterContext(mock.patch.dict(os.environ, BLOB_READ_WRITE_TOKEN="vercel_blob_rw_store9_secret"))
        blobs = {}

        def put(url, params=None, data=None, headers=None, timeout=None):
            blobs[params["pathname"]] = data
            return Resp({"url": f"https://store9.private.blob.vercel-storage.com/{params['pathname']}", "pathname": params["pathname"]})

        def get(url, headers=None, timeout=None):
            data = blobs.get(url.split(".com/", 1)[1], b"")
            m = re.match(r"bytes=(\d+)-(\d+)", (headers or {}).get("Range", ""))
            r = Resp({}, 206 if m else 200)
            r.content, r.headers = (data[int(m.group(1)):int(m.group(2)) + 1] if m else data), {"content-type": "application/octet-stream"}
            return r
        self.enterContext(mock.patch.object(files.requests, "put", put))
        self.enterContext(mock.patch.object(files.requests, "get", get))
        self.enterContext(mock.patch.object(videos.requests, "put", put))
        self.enterContext(mock.patch.object(videos.requests, "get", get))
        self.enterContext(mock.patch.object(videos, "CHUNK", 10))
        # a 25-byte "video" in pieces of 10
        self.assertIn("MP4", self.c.post("/api/courses/video", json={"name": "a.exe", "size": 5}).get_json()["error"])
        v = self.c.post("/api/courses/video", json={"name": "Lesson 1.mp4", "size": 25}).get_json()
        self.assertEqual(v["parts"], 3)
        data = bytes(range(25))
        self.assertEqual(self.c.post(f"/api/courses/video/{v['id']}/done", json={}).status_code, 400)  # pieces missing
        for n in range(3):
            r = self.c.put(f"/api/courses/video/{v['id']}/{n}", data=data[n * 10:(n + 1) * 10], headers={"X-Upload": "1"},
                           content_type="application/octet-stream")
            self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.c.put(f"/api/courses/video/{v['id']}/0", data=b"x", content_type="application/octet-stream").status_code, 415)
        self.assertEqual(self.c.post(f"/api/courses/video/{v['id']}/done", json={}).get_json()["name"], "Lesson-1.mp4")
        # a file product as the bump offer
        prod = self.c.put("/api/shop/products", json={"type": "locked", "title": "Hook list", "price": 99, "content": "Hook #1: stop scrolling"}).get_json()["product"]
        c = self.course_body(cid, bump={"enabled": True, "kind": "product", "id": prod["id"], "price": 49})
        c["modules"][0]["lessons"][0].update(video_file=v["id"], video_name="Lesson-1.mp4")
        self.c.put(f"/api/courses/{cid}", json=c)
        anon = saas.app.test_client()
        # free preview lesson streams the uploaded video in pieces
        self.assertIn(f"/learn/{cid}/l1/video", anon.get("/creator/c/reels/preview/l1").get_data(as_text=True))
        r = anon.get(f"/learn/{cid}/l1/video", headers={"Range": "bytes=0-"})
        self.assertEqual((r.status_code, r.data, r.headers["Content-Range"]), (206, data[:10], "bytes 0-9/25"))
        r = anon.get(f"/learn/{cid}/l1/video", headers={"Range": "bytes=12-30"})
        self.assertEqual((r.data, r.headers["Content-Range"]), (data[12:20], "bytes 12-19/25"))
        self.assertEqual(anon.get(f"/learn/{cid}/l1/video", headers={"Range": "bytes=99-"}).status_code, 416)
        self.assertEqual(anon.get(f"/learn/{cid}/l2/video").status_code, 404)  # paid lesson, not enrolled
        o = anon.post("/creator/c/reels/order", json={"name": "Fan", "email": "fan@x.co", "bump": True}).get_json()
        self.assertEqual(o["amount"], (999 + 49) * 100)
        sig = hmac.new(b"sek", f"{o['order_id']}|pay_b1".encode(), hashlib.sha256).hexdigest()
        anon.post("/creator/c/reels/paid", json={"order_id": o["order_id"], "payment_id": "pay_b1", "signature": sig})
        self.assertTrue(any("Hook list" in m[1] for m in self.mails))  # the product's access email
        self.assertEqual(self.c.get("/api/shop").get_json()["products"][0]["sales"], 1)

    def test_batch_a_devices_menus_assessments_feedback(self):
        import courses
        import shop
        cid = self.course_setup()
        # signed-in devices: a second sign-in shows up, can be signed out from here, and loses access at once
        other = saas.app.test_client()
        self.signin(other)
        devs = self.c.get("/api/security").get_json()["devices"]
        self.assertEqual((len(devs), sum(d["this"] for d in devs)), (2, 1))
        mine = next(d for d in devs if d["this"])
        self.assertEqual(self.c.post("/api/security/signout", json={"sid": mine["sid"]}).status_code, 400)
        theirs = next(d for d in devs if not d["this"])
        self.c.post("/api/security/signout", json={"sid": theirs["sid"]})
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertEqual(self.c.get("/api/me").status_code, 200)
        third = saas.app.test_client()
        self.signin(third)
        self.assertEqual(self.c.post("/api/security/signout", json={"all": True}).get_json()["ended"], 1)
        self.assertEqual(third.get("/app/courses").status_code, 302)
        # course menu: duplicate (draft copy), pause payments, unpublish, add to link in bio
        self.course_body(cid, emails=[{"days": 1, "subject": "Hi", "body": "Hello"}])
        dup = self.c.post(f"/api/courses/{cid}/duplicate", json={}).get_json()["id"]
        d = courses.get(dup)
        self.assertEqual((d["status"], d["title"], d.get("sales", 0), len(d["modules"])), ("draft", "Reels Mastery (copy)", 0, 3))
        self.assertNotEqual(d["slug"], "reels")
        self.c.put(f"/api/courses/{cid}/flags", json={"paused": True})
        anon = saas.app.test_client()
        self.assertIn("Enrolment is paused", anon.get("/creator/c/reels").get_data(as_text=True))
        self.assertIn("paused", anon.post("/creator/c/reels/order", json={"name": "A", "email": "a@x.co"}).get_json()["error"])
        self.c.put(f"/api/courses/{cid}/flags", json={"paused": False, "status": "unpublished"})
        self.assertEqual(anon.get("/creator/c/reels").status_code, 404)
        url = self.c.get("/api/courses").get_json()["courses"][-1]["url"]
        self.assertTrue(self.c.post("/api/page/add", json={"title": "Reels Mastery", "url": url, "price": "₹999"}).get_json()["added"])
        self.assertTrue(self.c.post("/api/page/add", json={"title": "x", "url": url}).get_json()["already"])
        self.assertEqual(self.c.post("/api/page/add", json={"title": "x", "url": "https://evil.com/x"}).status_code, 400)
        self.assertIn(url, json.dumps(self.c.get("/api/page").get_json()["page"]))
        # product duplicate is hidden until switched on
        prod = self.c.put("/api/shop/products", json={"type": "locked", "title": "VIP", "price": 49, "content": "secret"}).get_json()["product"]
        cp = self.c.post(f"/api/shop/products/{prod['id']}/duplicate", json={}).get_json()["product"]
        self.assertEqual((cp["title"], cp["enabled"], cp["sales"]), ("VIP (copy)", False, 0))
        self.assertEqual(len(self.c.get("/api/shop").get_json()["products"]), 2)
        # assessments across courses
        self.c.put(f"/api/courses/{cid}/flags", json={"status": "published"})
        courses.enroll({"id": "free_1", "course": cid, "email": "s@x.co", "name": "Sam", "price": 0})
        c = courses.get(cid)
        courses.mark(c, "s@x.co", "l1")
        ls = {l["id"]: l for _, l in courses.lessons(c)}
        courses.grade_quiz(c, "s@x.co", ls["l2"], [1, 0])
        courses.submit_work(c, "s@x.co", ls["l3"], "My answer", "")
        a = self.c.get("/api/courses/assessments").get_json()
        self.assertEqual((a["work"][0]["text"], a["work"][0]["title"], a["quizzes"][0]["score"]), ("My answer", "Make a reel", 100))
        self.assertIn("Assessments", self.c.get("/app/courses/assessments").get_data(as_text=True))
        # feature requests reach the owner page
        self.assertEqual(self.c.post("/api/feedback", json={"text": "hi"}).status_code, 400)
        self.assertEqual(self.c.post("/api/feedback", json={"kind": "feature", "text": "Please add Telegram memberships"}).status_code, 200)
        with mock.patch.object(saas, "OWNER_PASSWORD", "pw"):
            page = self.c.get("/owner", headers={"Authorization": "Basic " + base64.b64encode(b"o:pw").decode()}).get_data(as_text=True)
        self.assertIn("Please add Telegram memberships", page)
        # refer & earn: windows and people
        r = self.c.get("/api/refer").get_json()
        self.assertEqual((r["earned_today"], r["earned_week"], r["people"]), (0, 0, []))

    def test_batch_b_leads_carts_payments(self):
        import courses
        import leads
        import shop
        cid = self.course_setup()
        self.course_body(cid, ask_phone=True)
        acc = store.load_account("1789")
        anon = saas.app.test_client()
        # an Instagram contact (follower) and a link-page subscriber
        store.touch_contact("1789", "fan_one", "11", keyword="REELS", followed=True)
        store.touch_contact("1789", "", "web:sub@x.co", source="bio_page", email="sub@x.co")
        # a buyer (paid) and an abandoned checkout
        o = anon.post("/creator/c/reels/order", json={"name": "Buyer B", "email": "buy@x.co", "phone": "9876543210"}).get_json()
        sig = hmac.new(b"sek", f"{o['order_id']}|pay_l1".encode(), hashlib.sha256).hexdigest()
        anon.post("/creator/c/reels/paid", json={"order_id": o["order_id"], "payment_id": "pay_l1", "signature": sig})
        o2 = anon.post("/creator/c/reels/order", json={"name": "Cart C", "email": "cart@x.co", "phone": "9123456780"}).get_json()
        self.assertEqual(self.c.get("/api/leads?segment=carts").get_json()["total"], 0)  # too fresh to count
        rec = store.get_json(f"s:shoporder:{o2['order_id']}")
        rec["created"] -= 3600
        store.set_json(f"s:shoporder:{o2['order_id']}", rec)
        d = self.c.get("/api/leads").get_json()
        self.assertEqual({k: d["counts"][k] for k in ("all", "customers", "instagram", "followers", "subscribers", "carts")},
                         {"all": 4, "customers": 1, "instagram": 1, "followers": 1, "subscribers": 2, "carts": 1})
        b = next(p for p in d["leads"] if p["email"] == "buy@x.co")
        self.assertEqual((b["spent"], b["phone"], b["access"][0]["title"], sorted(b["sources"])), (999, "9876543210", "Reels Mastery", ["buyer", "student"]))
        self.assertEqual([p["email"] for p in self.c.get("/api/leads?segment=customers&min_spent=500").get_json()["leads"]], ["buy@x.co"])
        self.assertEqual(self.c.get("/api/leads?min_spent=5000").get_json()["total"], 0)
        self.assertEqual(self.c.get("/api/leads?q=fan_one").get_json()["leads"][0]["keyword"], "REELS")
        self.assertEqual(self.c.get("/api/leads?sort=spent").get_json()["leads"][0]["email"], "buy@x.co")
        # remind once
        cart = self.c.get("/api/leads?segment=carts").get_json()["leads"][0]["cart"]
        self.mails.clear()
        self.assertEqual(self.c.post(f"/api/leads/carts/{cart['id']}/remind", json={}).status_code, 200)
        self.assertTrue(any(m[0] == "cart@x.co" and "/creator/c/reels" in m[2] for m in self.mails))
        self.assertIn("already", self.c.post(f"/api/leads/carts/{cart['id']}/remind", json={}).get_json()["error"])
        # buying later clears the cart
        sig = hmac.new(b"sek", f"{o2['order_id']}|pay_l2".encode(), hashlib.sha256).hexdigest()
        anon.post("/creator/c/reels/paid", json={"order_id": o2["order_id"], "payment_id": "pay_l2", "signature": sig})
        self.assertEqual(self.c.get("/api/leads").get_json()["counts"]["carts"], 0)
        # CSV is formula-safe
        store.touch_contact("1789", "", "web:=x@x.co", source="bio_page", email="=cmd@x.co")
        self.assertIn("'=cmd@x.co", self.c.get("/api/leads.csv").get_data(as_text=True))
        # payments: earnings, period, product filter, payouts status
        p = self.c.get("/api/payments?period=7").get_json()
        self.assertEqual((p["count"], p["gross"], len(p["series"])), (2, 1998, 7))
        self.assertGreater(p["earned"], 0)
        self.assertEqual(self.c.get("/api/payments?period=7&item=Nope").get_json()["count"], 0)
        self.assertEqual(self.c.get("/api/payments?period=custom&from=2020-01-01&to=2020-01-02").get_json()["count"], 0)
        self.assertIn("Reels Mastery", self.c.get("/api/payments.csv?period=life").get_data(as_text=True))

        def rzp(method, url, json=None, timeout=None, auth=None):
            return Resp({"items": [{"id": "trf_1", "status": "processed", "settlement_status": "settled", "recipient_settlement_id": "setl_1"}]})
        with mock.patch.object(shop.requests, "request", rzp):
            po = self.c.get("/api/payments/payouts").get_json()["payouts"]
        self.assertEqual([x["status"] for x in po], ["completed", "completed"])
        self.assertEqual(store.get_json(f"s:shoporder:{o['order_id']}")["payout_status"], "completed")
        self.assertIn("Payments", self.c.get("/app/payments").get_data(as_text=True))
        self.assertIn("Abandoned carts", self.c.get("/app/leads").get_data(as_text=True))

    def test_batch_c_agents_assistant_home(self):
        import agents
        import assistant
        self.login()

        def block(**kw):
            b = mock.Mock(**{k: v for k, v in kw.items() if k != "name"})
            if "name" in kw:
                b.name = kw["name"]
            return b

        class Seq:
            """Fake Claude: returns queued responses (text JSON for agents, tool calls for the assistant)."""
            def __init__(self):
                self.queue, self.requests = [], []
                self.messages, self.beta = self, self

            def create(self, **kw):
                self.requests.append(kw)
                item = self.queue.pop(0)
                if isinstance(item, dict):
                    return mock.Mock(stop_reason="end_turn", content=[block(type="text", text=json.dumps(item))])
                return mock.Mock(stop_reason="tool_use" if any(getattr(b, "type", "") == "tool_use" for b in item) else "end_turn", content=item)
        fake = Seq()
        self.enterContext(mock.patch.object(ai_agent, "client", lambda: fake))
        # agents run on DMs even with the AI DM agent off
        self.assertEqual(self.c.put("/api/agents", json={"lead": {"enabled": True, "hot": "asks price"},
                                                          "brand": {"enabled": True, "min_budget": 5000, "auto_ask": True}}).status_code, 200)
        fake.queue += [{"is_brand_offer": True, "brand": "Boat", "offer": "2 reels for earbuds", "budget": "", "deliverables": "2 reels",
                        "timeline": "Dec", "fit": "good", "why": "Tech audience", "missing": ["budget"]},
                       {"temperature": "warm", "interest": "collab", "reason": "brand", "name": "Riya", "next_step": "Check rates"}]
        self.hook(dm("Hi, we are Boat and want a paid collab with you"))
        reqs = self.c.get("/api/agents").get_json()
        self.assertEqual((reqs["brands"][0]["brand"], reqs["brands"][0]["fit"], reqs["brands"][0]["asked"]), ("Boat", "good", True))
        self.assertIn("budget", self.ig.messages()[-1]["message"]["text"])  # the automatic ask
        self.assertEqual(reqs["leads"][0]["temperature"], "warm")
        self.assertEqual(ai_agent.get_thread("1789", "88")["status"], "you")  # the AI DM agent stays out
        self.assertEqual(self.c.put("/api/agents/brands/88", json={"status": "interested"}).get_json()["request"]["status"], "interested")
        # a normal DM without brand words: only the lead qualifier (at most every 10 minutes per chat)
        n = len(fake.requests)
        self.hook(dm("price kya hai?"))
        self.assertEqual(len(fake.requests), n)
        # home: alerts and today
        h = self.c.get("/api/home").get_json()
        self.assertIn("today", h)
        self.assertTrue(isinstance(h["alerts"], list))
        # assistant: looks things up on its own, asks before changing anything
        self.put_rule("555")
        fake.queue += [[block(type="tool_use", id="t1", name="list_automations", input={})],
                       [block(type="text", text="You have 1 automation. Pausing it:"), block(type="tool_use", id="t2", name="set_automation_enabled",
                                                                                              input={"automation_id": "555", "enabled": False})]]
        r = self.c.post("/api/assistant", json={"text": "pause my reel automation"}).get_json()
        self.assertEqual(r["pending"]["name"], "set_automation_enabled")
        self.assertTrue(store.load_rules("1789")["reels"]["555"].get("enabled", True))  # not yet
        sent = fake.requests[-1]["messages"]
        self.assertTrue(any(isinstance(m["content"], list) and m["content"][0].get("type") == "tool_result" for m in sent))  # the lookup ran
        fake.queue += [[block(type="text", text="Done, it's paused.")]]
        r = self.c.post("/api/assistant/decide", json={"approve": True}).get_json()
        self.assertIsNone(r["pending"])
        self.assertFalse(store.load_rules("1789")["reels"]["555"]["enabled"])
        self.assertEqual([m["role"] for m in r["shown"]], ["you", "ai", "action", "ai"])
        # declining by writing something new
        fake.queue += [[block(type="tool_use", id="t3", name="delete_automation", input={"automation_id": "555"})], [block(type="text", text="OK")]]
        self.assertTrue(self.c.post("/api/assistant", json={"text": "delete it"}).get_json()["pending"]["destructive"])
        self.c.post("/api/assistant", json={"text": "actually no"})
        self.assertIn("555", store.load_rules("1789")["reels"])
        # daily limit
        store.redis("SET", f"s:asstuse:1789:{assistant._day()}", 999)
        self.assertIn("today", self.c.post("/api/assistant", json={"text": "hi"}).get_json()["error"])
        self.assertEqual(self.c.post("/api/assistant/reset", json={}).get_json()["shown"], [])
        # a brand's very first DM while the welcome message is on: welcomed AND read by the agents, with a notification
        import push
        self.c.put("/api/welcome", json={"enabled": True, "text": "Hi {username}! Kya chahiye?"})
        fake.queue += [{"is_brand_offer": True, "brand": "Mamaearth", "offer": "1 reel", "budget": "₹20,000", "deliverables": "1 reel",
                        "timeline": "Jan", "fit": "good", "why": "Beauty audience", "missing": []},
                       {"temperature": "warm", "interest": "collab", "reason": "brand", "name": "", "next_step": "Reply"}]
        self.hook(dm("Hello! Mamaearth here, paid collab for 1 reel, budget 20k?", sender="93", mid="b1"))
        self.assertIn("Kya chahiye", json.dumps(self.ig.messages()[-1]))
        self.assertIn("Mamaearth", [b["brand"] for b in self.c.get("/api/agents").get_json()["brands"]])
        self.assertIn("Brand request", push.latest("1789")["title"])
        self.assertIn("Mamaearth here", ai_agent.messages("1789", "93")[-1]["text"])  # in the inbox too
        self.assertIn("Lead Qualifier", self.c.get("/app/agents").get_data(as_text=True))
        self.assertIn("What should we work on", self.c.get("/app").get_data(as_text=True))

    def test_batch_d_page_analytics_and_settings(self):
        self.login()
        page = self.c.put("/api/page", json={"name": "Om Kumar", "bio": "AI for creators", "items": [
            {"type": "link", "title": "Guide", "url": "https://x.com/g"}],
            "accent": "#ff5b3a", "layout": "two", "seo": {"title": "Om | AI tools", "description": "Free AI guides", "image": "javascript:x"}}).get_json()["page"]
        self.assertEqual((page["accent"], page["layout"], page["seo"]["image"]), ("#ff5b3a", "two", ""))
        self.assertEqual(self.c.put("/api/page", json={**page, "accent": "red"}).get_json()["page"]["accent"], "")
        page = self.c.put("/api/page", json={**page, "seo": {"title": "Om | AI tools", "description": "Free AI guides", "image": "https://img.example/og.png"}}).get_json()["page"]
        anon = saas.app.test_client()
        phone = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Instagram 300.0"
        html = anon.get("/creator", headers={"User-Agent": phone, "x-vercel-ip-country": "IN", "x-vercel-ip-city": "Bengaluru"}).get_data(as_text=True)
        for t in ("<title>Om | AI tools</title>", 'content="Free AI guides"', "https://img.example/og.png", "--rose:#ff5b3a", 'class="wrap two"'):
            self.assertIn(t, html)
        anon.get("/creator", headers={"User-Agent": phone, "x-vercel-ip-country": "IN", "x-vercel-ip-city": "Bengaluru"})  # same person again
        saas.app.test_client().get("/creator", headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120", "x-vercel-ip-country": "US"},
                                   environ_base={"REMOTE_ADDR": "9.9.9.9"})
        anon.get("/creator", headers={"User-Agent": "facebookexternalhit/1.1"})  # link preview bot
        self.c.get("/creator")  # the owner
        item = page["items"][0]["id"]
        self.assertEqual(anon.get(f"/creator/go/{item}?t=12", headers={"User-Agent": phone}).status_code, 302)
        anon.get(f"/creator/go/{item}?t=4", headers={"User-Agent": phone})
        r = self.c.get("/api/page/analytics?days=7").get_json()
        self.assertEqual((r["visits"], r["unique"], r["clicks"], r["ctr"], r["time_to_click"]), (3, 2, 2, 66.7, 8.0))
        self.assertEqual(dict(r["countries"]), {"IN": 2, "US": 1})
        self.assertEqual(dict(r["cities"])["Bengaluru, IN"], 2)
        self.assertEqual(dict(r["sources"]), {"instagram": 2, "direct": 1})
        self.assertEqual(dict(r["devices"]), {"mobile": 2, "desktop": 1})
        self.assertEqual(r["links"], [["Guide", 2]])
        self.assertEqual(len(r["series"]), 7)
        self.assertIn("Analytics", self.c.get("/app/links").get_data(as_text=True))

    def test_plan_locks_by_plan(self):
        import assistant
        import plans
        cid = self.course_setup()
        self.enterContext(mock.patch.object(plans, "LOCKS_ON", True))
        acc = store.load_account("1789")
        self.assertEqual(plans.plan_of(acc), "free")
        # Free: locked features answer 403 with the plan they need
        r = self.c.post("/api/mcp-key", json={})
        self.assertEqual((r.status_code, r.get_json()["upgrade"]), (403, "Pro"))
        self.assertEqual(self.c.get("/api/leads.csv").get_json()["upgrade"], "Creator")
        self.assertEqual(self.c.post("/api/courses/video", json={"name": "a.mp4", "size": 10}).get_json()["upgrade"], "Pro")
        self.assertEqual(self.c.put("/api/agents", json={"lead": {"enabled": True}}).get_json()["upgrade"], "Creator")
        self.assertEqual(self.c.post("/api/team", json={"name": "A", "role": "manager"}).status_code, 403)
        page = self.c.put("/api/page", json={"name": "x", "items": [], "accent": "#ff0000", "layout": "two", "hide_brand": True,
                                             "seo": {"title": "T"}}).get_json()["page"]
        self.assertEqual((page["accent"], page["layout"], page["hide_brand"], page["seo"]), ("", "single", False, {}))
        c = self.course_body(cid, intl={"enabled": True, "usd": 9}, ga="G-AB12CD34EF")
        self.assertEqual((c["intl"]["enabled"], c["ga"]), (False, ""))
        self.assertEqual(assistant.left(acc), 2)
        self.assertEqual(self.c.get("/api/me").get_json()["account"]["plan_view"]["needs"]["mcp"], "Pro")
        self.assertFalse(self.c.get("/api/me").get_json()["account"]["plan_view"]["has"]["mcp"])
        # the MCP endpoint itself refuses Free accounts that still hold an old key
        self.enterContext(mock.patch.object(plans, "LOCKS_ON", False))
        key = self.c.post("/api/mcp-key", json={}).get_json()["key"]
        plans.LOCKS_ON = True
        self.assertEqual(saas.app.test_client().post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                                     headers={"Authorization": f"Bearer {key}"}).status_code, 403)
        # Pro: all of it, with Pro's limits
        acc["plan"] = "pro"
        store.save_account(acc)
        self.assertEqual(self.c.post("/api/mcp-key", json={}).status_code, 200)
        self.assertEqual(self.c.get("/api/leads.csv").status_code, 200)
        page = self.c.put("/api/page", json={"name": "x", "items": [], "accent": "#ff0000", "hide_brand": True}).get_json()["page"]
        self.assertEqual((page["accent"], page["hide_brand"]), ("#ff0000", True))
        self.assertNotIn("Made with", saas.app.test_client().get("/creator").get_data(as_text=True))
        self.assertEqual(assistant.left(store.load_account("1789")), 25)
        self.assertEqual(plans.platform_fee({"plan": "pro"}, 100)["fee_pct"], 0.0)

    def test_security_hardening(self):
        import courses
        import files
        cid = self.course_setup()
        self.course_body(cid)
        free = self.c.post("/api/courses", json={"title": "Free mini course"}).get_json()["id"]
        c2 = self.c.get(f"/api/courses/{free}").get_json()["course"]
        self.c.put(f"/api/courses/{free}", json={**c2, "status": "published", "price_mode": "pwyw", "min_price": 0, "slug": "mini"})
        courses.enroll({"id": "o_v", "course": cid, "email": "victim@x.co", "name": "Victim", "price": 999})
        # enrolling in a free course with someone else's email opens only that course, never their paid ones
        attacker = saas.app.test_client()
        r = attacker.post("/creator/c/mini/order", json={"name": "A", "email": "victim@x.co", "amount": 0}).get_json()
        self.assertEqual(attacker.get(r["next"]).status_code, 200)
        self.assertEqual(attacker.get(f"/learn/{cid}").status_code, 302)
        self.assertNotIn("Reels Mastery", attacker.get("/learn").get_data(as_text=True))
        # a payment for one course can't unlock another
        o = attacker.post("/creator/c/reels/order", json={"name": "A", "email": "a@x.co"}).get_json()
        sig = hmac.new(b"sek", f"{o['order_id']}|pay_s1".encode(), hashlib.sha256).hexdigest()
        self.assertIn("something else", attacker.post("/creator/c/mini/paid", json={"order_id": o["order_id"], "payment_id": "pay_s1",
                                                                                      "signature": sig}).get_json()["error"])
        # uploaded files are served by their extension's type, never the uploader's claimed type
        self.assertEqual(files.type_for("x.png"), ("image/png", "inline"))
        self.assertEqual(files.type_for("x.json")[1], "attachment")
        self.assertEqual(files.type_for("evil.html"), ("application/octet-stream", "attachment"))
        # security headers on pages
        h = saas.app.test_client().get("/creator").headers
        for k in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Permissions-Policy"):
            self.assertIn(k, h)
        self.assertIn("frame-ancestors 'self'", h["Content-Security-Policy"])
        self.assertEqual(self.c.get("/api/me").headers["Cache-Control"], "private, no-store")
        # the owner page locks an IP after 10 wrong passwords
        bad = {"Authorization": "Basic " + base64.b64encode(b"o:wrong").decode()}
        good = {"Authorization": "Basic " + base64.b64encode(b"o:boss").decode()}
        guest = saas.app.test_client()
        for _ in range(10):
            guest.get("/owner", headers=bad)
        self.assertEqual(guest.get("/owner", headers=good).status_code, 401)
        # switching to an account the login doesn't own is refused
        self.assertEqual(self.c.post("/api/switch", json={"id": "999999"}).status_code, 403)
        # the Instagram login callback needs the state it started with (no state at all is refused too)
        fresh = saas.app.test_client()
        self.signin(fresh, "other@example.com")
        self.assertNotIn("/app", fresh.get("/auth/callback?code=abc").location or "")
        # image links can't break out of src="" or CSS url('')
        p = self.c.put("/api/page", json={"name": "x", "photo": "https://x.com/a.png');background:url('//evil", "items": [
            {"type": "product", "title": "P", "url": "https://x.com/p\"onmouseover=alert(1)", "image": "https://x.com/i.png\" onerror=x"}]}).get_json()["page"]
        self.assertEqual((p["photo"], p["items"]), ("", []))

    def test_mcp_v2_tools_launch_undo_and_agency(self):
        import courses
        cid0 = self.course_setup()
        key = self.c.post("/api/mcp-key", json={}).get_json()["key"]
        H = {"Authorization": f"Bearer {key}"}
        rpc = lambda method, params=None: self.c.post("/mcp", headers=H, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                                                               **({"params": params} if params is not None else {})}).get_json()

        def call(name, args):
            r = rpc("tools/call", {"name": name, "arguments": args})["result"]
            self.assertFalse(r.get("isError"), r)
            return r["structuredContent"]
        names = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
        for n in ("create_course", "save_product", "search_leads", "get_payments", "update_link_page", "launch_offer", "undo_last_change"):
            self.assertIn(n, names)
        # a course from an outline
        c = call("create_course", {"title": "Claude for Reels", "price_inr": 799, "description": "Make reels with AI",
                                   "benefits": ["Hooks"], "modules": [{"title": "Start", "lessons": [{"title": "Intro", "video": "https://youtu.be/abcdefgh123", "free_preview": True}]},
                                                                     {"title": "Check", "lessons": [{"title": "Quiz 1", "type": "quiz", "questions": [
                                                                         {"question": "2+2?", "options": ["3", "4"], "answer": 1}]}]}]})["created"]
        self.assertEqual((c["status"], c["modules"], c["lessons"], c["price_inr"]), ("draft", 2, 2, 799))
        lid = c["outline"][0]["lessons"][0]["lesson_id"]
        c2 = call("update_course", {"course_id": c["course_id"], "status": "published", "lesson_updates": [{"lesson_id": lid, "title": "Welcome"}]})["saved"]
        self.assertEqual((c2["status"], c2["outline"][0]["lessons"][0]["title"]), ("published", "Welcome"))
        self.assertEqual(call("add_coupon", {"course_id": c["course_id"], "code": "launch20", "value": 20})["coupons"][0]["code"], "LAUNCH20")
        # store
        p = call("save_product", {"type": "locked", "title": "Hook vault", "price_inr": 99, "locked_content": "Hook 1: stop"})["saved"]
        self.assertEqual(call("list_products", {})["products"][0]["product_id"], p["product_id"])
        self.assertTrue(rpc("tools/call", {"name": "save_product", "arguments": {"type": "file", "title": "PDF", "price_inr": 99}})["result"]["isError"])
        # launch in one go, then undo it
        before_rules = store.load_rules("1789").get("reels", {}).copy()
        r = call("launch_offer", {"product_id": p["product_id"], "keyword": "hooks", "reel_id": "777"})
        self.assertEqual((r["dm_keyword"], r["link_page"]), ("HOOKS", True))
        rules = store.load_rules("1789")["reels"]
        self.assertIn("777", rules)
        self.assertIn("kw:HOOKS", rules)
        self.assertIn(p["url"], rules["777"]["dm"])
        self.assertEqual(call("get_link_page", {})["items"][0]["title"], "Hook vault")
        self.assertEqual(call("list_changes", {})["changes"][0]["tool"], "launch_offer")
        call("undo_last_change", {})
        self.assertEqual(store.load_rules("1789").get("reels", {}), before_rules)
        self.assertNotIn("Hook vault", json.dumps(call("get_link_page", {})["items"]))
        # leads, payments, link page
        self.assertIn("segment_counts", call("search_leads", {"segment": "all"}))
        self.assertEqual(call("get_payments", {"period": "7"})["count"], 0)
        self.assertEqual(call("update_link_page", {"add_items": [{"title": "YouTube", "url": "https://youtube.com/@om"}]})["items"], 1)
        # Agency: one link for every account of the login
        self.ig.me = {"id": "asid9", "user_id": "9009", "username": "client.two", "name": "C2", "profile_picture_url": "", "followers_count": 9}
        self.connect_ig()
        u = users.by_email("om@example.com")
        u["plan"] = "agency"
        users.save(u)
        users.sync_plan(u)
        names = {t["name"]: t for t in rpc("tools/list")["result"]["tools"]}
        self.assertIn("list_accounts", names)
        self.assertIn("account", names["list_products"]["inputSchema"]["properties"])
        accs = [a["username"] for a in call("list_accounts", {})["accounts"]]
        self.assertEqual(sorted(accs), ["client.two", "creator"])
        other = call("save_product", {"account": "client.two", "type": "locked", "title": "Client pack", "price_inr": 49, "locked_content": "x"})
        self.assertEqual(other["account"], "client.two")
        self.assertEqual([x["title"] for x in call("list_products", {"account": "client.two"})["products"]], ["Client pack"])
        self.assertNotIn("Client pack", json.dumps(call("list_products", {})))
        self.assertEqual(len(call("all_accounts_report", {"period": "7"})["accounts"]), 2)



class CarouselTest(unittest.TestCase):
    """tools/carousels.py: every guide, comparison and feature becomes a postable carousel (no rendering here)."""

    @classmethod
    def setUpClass(cls):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
        import carousels
        cls.m = carousels
        cls.all = [(kind, slug, page, carousels.build(kind, slug, page)) for kind, slug, page in carousels.pages()]

    def test_every_page_gets_a_readable_carousel(self):
        import re
        import seo_content
        self.assertEqual(len(self.all), len(seo_content.GUIDES) + len(seo_content.COMPARE) + len(seo_content.FEATURES))
        for kind, slug, page, c in self.all:
            slides = c["slides"]
            self.assertTrue(6 <= len(slides) <= 8, (slug, len(slides)))
            self.assertEqual((slides[0]["kind"], slides[-1]["kind"]), ("hook", "cta"), slug)
            self.assertEqual(slides[-1]["keyword"], c["keyword"])
            source = json.dumps(page, ensure_ascii=False) + seo_content.CHECKED
            for i, s in enumerate(slides, 1):
                self.assertLessEqual(self.m.slide_words(s), 25, (slug, i))
                text = json.dumps(s, ensure_ascii=False)
                self.assertNotIn("{brand}", text)
                for num in re.findall(r"\d[\d,.]*\d|\d", " ".join(str(s.get(k, "")) for k in ("title", "accent", "sub", "body", "note", "cta"))):
                    self.assertIn(num, source, f"{slug} slide {i}: {num} is not in the page text")
                self.assertIn(f"{i}/{len(slides)}", self.m.slide_html(s, i, len(slides), ""))

    def test_keywords_and_automations_fit_the_rule_form(self):
        kws = [c["keyword"] for *_, c in self.all]
        self.assertEqual(len(kws), len(set(kws)), "comment keywords must be unique")
        for kind, slug, page, c in self.all:
            url = self.m.page_url(kind, slug, "https://replyinbox.in")
            a = self.m.automation(c, url)
            self.assertTrue(saas.valid_rule_key(a["key"]), a["key"])
            saved = saas.save_rule({"id": "carousel-test"}, a["key"], a["rule"])
            rule = saved["reels"][a["key"]]
            self.assertEqual({k: rule[k] for k in a["rule"]}, a["rule"], "save_rule must keep every field as written")
            self.assertEqual(rule["dm_button_url"], url)
            self.assertIn(url, rule["dm"])
            self.assertTrue(2 <= len(rule["comment_reply"].splitlines()) <= 3)
            self.assertEqual(rule["keywords"], [c["keyword"]])

    def test_caption(self):
        for kind, slug, page, c in self.all:
            text = self.m.caption_text(c, page)
            self.assertIn(f"Comment {c['keyword']}", text)
            tags = text.strip().splitlines()[-1].split()
            self.assertTrue(5 <= len(tags) <= 8 and all(t.startswith("#") for t in tags), (slug, tags))
            if kind == "compare":
                self.assertIn("checked", text)


class ComicTest(unittest.TestCase):
    """tools/comic.py: comic carousel specs and pose picking (no rendering here)."""

    def setUp(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
        import comic
        self.m = comic

    def test_sample_spec_is_valid(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "content", "comic")
        specs = [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.endswith(".json") and f != "poses.json"]
        self.assertTrue(specs)
        for p in specs:
            spec = json.load(open(p))
            self.assertEqual(self.m.validate(spec), [], p)
            self.assertIn(f"Comment {spec['keyword']}", self.m.caption(spec))

    def test_comic_facts_come_from_the_guides(self):
        """Every number on a @replyinbox comic slide (except single-digit step numbers) is in the page it came from."""
        import glob
        import re
        import seo_content
        for p in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "content", "comic", "replyinbox", "*.json")):
            spec = json.load(open(p))
            if spec.get("outdated"):  # a fact changed after the comic was made: flagged for the carousel chat to redo
                continue
            pages = {"guide": seo_content.GUIDES, "compare": seo_content.COMPARE, "feature": seo_content.FEATURES}
            src = json.dumps(pages[spec.get("kind", "guide")][spec["slug"]], ensure_ascii=False) + seo_content.CHECKED
            for k, s in enumerate(spec["slides"], 1):
                text = self.m.plain(" ".join([s.get("headline", ""), s.get("bubble", "")] + s.get("lines", []) + s.get("steps", [])
                                             + [" ".join(c) for c in s.get("chat", [])]))
                for n in re.findall(r"\d[\d,.]*\d|\d", text):
                    if len(n) > 1:
                        self.assertIn(n, src, f"{spec['slug']} slide {k}: {n}")

    def test_pose_picking_avoids_repeats_and_honours_override(self):
        index = {f"p{k}": {"src": "x", "emotion": "", "tags": [t]} for k, t in enumerate(["sad", "happy", "think"])}
        slides = [{"mood": ["happy"]}, {"mood": ["happy"]}, {"mood": ["think"]}, {"pose": "p1"}]
        poses = self.m.pick_poses(slides, index)
        self.assertEqual(poses[0], "p1")
        self.assertEqual(len(set(poses[:3])), 3)
        self.assertEqual(poses[3], "p1")


if __name__ == "__main__":
    unittest.main()


class FbGrantedPagesTest(unittest.TestCase):
    def test_pages_missing_from_me_accounts_load_from_granted_ids(self):
        def get(url, params=None, **kw):
            if url.endswith("/oauth/access_token"):
                return Resp({"access_token": "UT"})
            if url.endswith("/me"):
                return Resp({"id": "u1"})
            if url.endswith("/me/accounts"):
                return Resp({"data": []})
            if url.endswith("/debug_token"):
                return Resp({"data": {"granular_scopes": [{"scope": "pages_show_list", "target_ids": ["110"]},
                                                          {"scope": "pages_messaging", "target_ids": ["110"]}]}})
            if url.endswith("/110"):
                return Resp({"id": "110", "name": "Aiwithom", "access_token": "PT", "picture": {"data": {"url": "https://p/a.jpg"}}})
            raise AssertionError(url)
        with mock.patch.object(saas.requests, "get", get), saas.app.test_request_context("/auth/fb/callback"):
            pages = saas.fb_pages_for("code")
        self.assertEqual([(p["id"], p["name"], p["token"], p["fb_user"]) for p in pages], [("110", "Aiwithom", "PT", "u1")])


class ReadableErrorTest(unittest.TestCase):
    def test_meta_errors_become_plain_words(self):
        raw = ('button DM: 400: {"error":{"message":"Service temporarily unavailable","type":"OAuthException","is_transient":false,'
               '"code":2,"error_subcode":1545133,"error_user_title":"\\u0924\\u0941\\u092e","error_user_msg":"x"}}')
        self.assertEqual(store.readable_error(raw), ("not_sent", "Not sent: their Instagram settings don't accept DMs from you."))
        st, words = store.readable_error('plain DM: 400: {"error":{"message":"Bad","code":100,"is_transient":true}}')
        self.assertEqual(st, "error"); self.assertNotIn("{", words); self.assertIn("tried again", words)
        self.assertEqual(store.readable_error("timeout"), ("error", "timeout"))

    def test_settings_block_is_logged_as_not_sent(self):
        store.log_activity("rea1", "m", "aditi", "Group", "opening_dm", "error",
                           'button DM: 400: {"error":{"code":2,"error_subcode":1545133}}')
        a = store.recent_activity("rea1", 1)[0]
        self.assertEqual(a["status"], "not_sent"); self.assertNotIn("1545133", a["detail"]); self.assertIn("1545133", a["raw"])
