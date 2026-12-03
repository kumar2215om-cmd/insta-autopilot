"""Monthly sales limit per plan (plans.PLANS[...]["sales_month"]: Free 10, Creator 50, Pro and Agency no limit).

Store and course sales count together, per Instagram account and calendar month (UTC). Bump add-ons don't count.
- 80%: the dashboard shows a heads-up and the owner gets one email.
- 100%: 3 grace days (banner + email); buyers can still pay.
- After the grace days: product and course pages show "not on sale" (new checkouts are refused) until the creator
  upgrades or the month resets. An order already created is always delivered: nobody is blocked mid-payment.
"""
import time
from datetime import datetime, timezone

import plans
import store

GRACE_DAYS = 3
WARN_AT = 0.8


def month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def used(acc_id):
    return int(store.counts(acc_id).get(f"sales:{month()}", 0) or 0)


def _grace_key(acc_id):
    return store.account_key(acc_id, f"salecap:{month()}")


def state(acc):
    """{used, limit, status: ok|warn|grace|closed, grace_until, plan}. limit 0 = no limit."""
    limit = plans.limit(acc, "sales_month")
    n = used(acc["id"])
    out = {"used": n, "limit": limit, "status": "ok", "grace_until": None, "plan": plans.PLANS[plans.plan_of(acc)]["name"],
           "next": "Creator" if plans.plan_of(acc) == "free" else "Pro"}
    if not limit:
        return out
    if n >= limit:
        until = int(store.redis("GET", _grace_key(acc["id"])) or 0) or int(time.time() + GRACE_DAYS * 86400)
        out["grace_until"] = until
        out["status"] = "grace" if until > time.time() else "closed"
    elif n >= limit * WARN_AT:
        out["status"] = "warn"
    return out


def open_for_sale(acc):
    return state(acc)["status"] != "closed"


def record(acc_id):
    """Counts one sale (call from the order's delivery) and starts the grace period / sends the email when a line is crossed."""
    store.count(acc_id, f"sales:{month()}")
    acc = store.load_account(acc_id)
    if not acc:
        return
    st = state(acc)
    if st["status"] == "grace" and store.redis("SET", _grace_key(acc_id), st["grace_until"], "NX", "EX", 40 * 86400):
        _email(acc, st, "full")
    elif st["status"] == "warn" and store.redis("SET", store.account_key(acc_id, f"salewarn:{month()}"), 1, "NX", "EX", 40 * 86400):
        _email(acc, st, "warn")


def _email(acc, st, kind):
    import shop
    import users
    owner = users.owner_of(acc)
    to = (owner or {}).get("email")
    if not to:
        return
    who = f"@{acc.get('username')}" if acc.get("username") else "your account"
    if kind == "warn":
        subject = f"{st['used']} of {st['limit']} sales this month 🎉"
        body = (f"<p>Nice, {who} has made <b>{st['used']} of the {st['limit']} sales</b> the {st['plan']} plan includes this month.</p>"
                f"<p>To keep selling without a limit, move to {st['next']}.</p>")
    else:
        days = max(1, round((st["grace_until"] - time.time()) / 86400))
        subject = f"You've reached {st['limit']} sales this month"
        body = (f"<p>{who} has reached the <b>{st['limit']} sales</b> included in the {st['plan']} plan this month. "
                f"Your pages keep selling for <b>{days} more days</b>, then they show \"not on sale\" until next month.</p>"
                f"<p>Upgrade to {st['next']} to keep selling without a break.</p>")
    try:
        shop._mail(to, subject, body + shop._button(f"{shop._site()}/app/billing", f"Upgrade to {st['next']}"))
    except Exception as e:
        print(f"sales cap email failed for {acc.get('id')}: {e}")
