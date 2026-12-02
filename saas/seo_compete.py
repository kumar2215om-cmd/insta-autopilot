"""SEO batch E (Dec 2026): competitor research pages, written for searches other tools rank for today.

Research (Dec 2026): the pages ranking for "manychat alternatives", "linkdm alternatives", "chatfuel alternatives",
"how to cancel manychat", "best instagram dm automation tools india" and "<tool> vs <tool>" are almost all written by
one of the tools (SuperProfile, ReplyRush, InstantDM, CreatorFlow, Influish, Zorcha, LinkDM). We answer the same
questions with a plain table, dated facts and an honest "pick them if" line, which is what those pages lack.

Facts about other tools come from their pages, help centres or public reviews, checked in CHECKED. Keep them hedged
("about", "reported") and dated. "{brand}" is replaced with the brand name when rendering.
"""
from seo_deep import fig

CHECKED = "December 2026"

# One row per tool, reused by every table on these pages (keep in step with seo_content.COMPARE)
TOOLS = [
    # name, /vs page, free plan, entry paid price, how it's priced, AI
    ("{brand}", "", "1,000 DMs a month", "₹199 / $9 a month (Creator)", "Flat, unlimited DMs", "300 AI replies on Creator"),
    ("ManyChat", "manychat", "Up to about 1,000 contacts", "About $15–17 a month", "By active contacts", "Paid add-on / higher plans"),
    ("LinkDM", "linkdm", "About 1,000 DMs, with branding", "About $19 a month", "Flat, DM caps per plan", "Limited"),
    ("SuperProfile AutoDM", "superprofile", "Basic AutoDM", "About ₹499 a month", "Plan plus fee on sales", "Limited"),
    ("ReplyKaro", "replykaro", "About 1,000 DMs", "About ₹99 a month", "Flat", "Not a focus"),
    ("Zorcha", "zorcha", "Core features", "Reported from about ₹1,199 a month", "Plans plus credits", "AI credits"),
    ("InstantDM", "instantdm", "About 500 DMs", "About $9.99 a month", "Flat, DM caps", "Higher plans"),
    ("ReplyRush", "replyrush", "About 1,500 DMs", "About $10 a month", "By DM volume", "Paid plans"),
    ("CreatorFlow", "creatorflow", "About 500 DMs", "About $15 a month", "By DM volume", "Limited"),
    ("Inrō", "inro", "About 100 contacts", "About €12.99 a month", "By active contacts", "AI-first"),
    ("Chatfuel", "chatfuel", "No full free plan reported", "About $20 a month (Business)", "Plan plus AI credit wallet", "AI credits"),
    ("Influish", "influish", "Free plan", "About ₹499 a year (its own claim)", "Flat, yearly", "Higher plans (per its blog)"),
]


def tools_table(names=None, note=True):
    rows = [t for t in TOOLS if names is None or t[0] in names]
    def name(t):
        return '<a href="/vs/%s">%s</a>' % (t[1], t[0]) if t[1] else "<b>%s</b>" % t[0]
    body = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (name(t), *t[2:]) for t in rows)
    foot = (f"<p class=\"note\">Other tools' prices and limits from their pages and public reviews, checked {CHECKED}. "
            "Prices change: check each pricing page before you pay.</p>") if note else ""
    return ("<div class=\"scroll\"><table><thead><tr><th>Tool</th><th>Free plan</th><th>Paid from</th><th>How it's priced</th>"
            "<th>AI replies</th></tr></thead><tbody>" + body + "</tbody></table></div>" + foot)


CHECKLIST = ("<ol><li><b>Official Meta login.</b> Never give a tool your Instagram password. Good tools connect through "
             "Meta's login (\"Continue with Instagram\" or Facebook) and use Meta's API.</li>"
             "<li><b>What a viral reel costs.</b> Tools priced by contacts or DM volume get expensive exactly when a reel takes off. "
             "Work out the price at 10× your normal comments.</li>"
             "<li><b>Follow to unlock.</b> If you want followers from your reels, check which plan has the follow gate.</li>"
             "<li><b>Lead capture.</b> Can it ask for an email or WhatsApp number in the DM and export them?</li>"
             "<li><b>Follow-ups.</b> One reminder a few hours later often doubles clicks on a paid offer.</li>"
             "<li><b>AI for the questions after the link.</b> \"Price kya hai?\", \"Hindi mein hai?\": an AI agent that answers from "
             "your FAQ saves hours.</li>"
             "<li><b>Payment in your currency.</b> UPI and ₹ pricing matter if you're in India; no surprise forex charges.</li></ol>")

SWITCH = ("<ol><li>Write down your live automations: reel, keyword, DM text, link.</li>"
          "<li>Sign up for the new tool and connect Instagram with Meta's official login.</li>"
          "<li>Rebuild your top 3 automations first (the reels that still get comments).</li>"
          "<li>Turn the old automation <b>off</b> before turning the new one on, so nobody gets two DMs.</li>"
          "<li>Comment the keyword from a second account to test it.</li>"
          "<li>Cancel the old plan before its next billing date.</li></ol>"
          "<p>On {brand} this takes about 10 minutes for three automations. See <a href=\"/guides/how-to-auto-dm-instagram-comments\">"
          "how to auto DM people who comment</a>.</p>")

US_SHORT = ("<ul><li><b>Free:</b> 1,000 DMs a month, comment-to-DM on every reel and post, keyword DMs, 25 AI replies to try.</li>"
            "<li><b>Creator ₹199 / $9 a month:</b> unlimited DMs, follow to unlock, email and WhatsApp capture, story replies, follow-ups, "
            "broadcasts, choice menus, 300 AI replies, Lead Qualifier agent, sales per reel.</li>"
            "<li><b>Pro ₹599 / $19:</b> 3 Instagram accounts, 2,000 AI replies, Brand Collab agent, Connect Claude.</li>"
            "<li><b>Agency ₹2,000 / $59:</b> 10 accounts for teams that run clients' pages.</li></ul>"
            "<p>Yearly plans cost about 2 months less. All prices in <a href=\"/pricing\">pricing</a>.</p>")

# ---------------------------------------------------------------- guides

LINKDM_ALT = {
    "title": "LinkDM alternatives in 2026: 7 Instagram auto DM tools compared",
    "description": "The best LinkDM alternatives for Instagram comment-to-DM in 2026: free plans, prices in ₹ and $, follow gate and AI compared.",
    "answer": "The best LinkDM alternatives in 2026 are {brand} (AI replies and unlimited DMs from ₹199 / $9 a month), ManyChat (multi-channel "
              "flows), ReplyKaro (lowest price in India), InstantDM, CreatorFlow, ReplyRush and Inrō. LinkDM itself is a solid comment-to-DM "
              "tool with about 1,000 free DMs and Pro from about $19 a month; people usually switch for AI replies, lower ₹ pricing or sales tracking.",
    "sections": [
        ("Why creators look for a LinkDM alternative",
         "<p>LinkDM is one of the best-known comment-to-DM tools. It does the core job well: someone comments a keyword on your reel "
         "and gets your link in a DM. Its free plan sends about 1,000 DMs a month with LinkDM branding, and Pro starts around $19 a month "
         f"(checked {CHECKED}). So why do people look elsewhere? From what creators ask us, it's mostly four things:</p>"
         "<ul><li><b>Price in India.</b> $19 a month is about ₹1,600 plus forex charges. Many Indian creators want a plan in ₹ with UPI.</li>"
         "<li><b>AI replies.</b> After the link people ask questions: price, language, refunds. A keyword tool can't answer those.</li>"
         "<li><b>Selling, not just sending.</b> Creators who sell want to see which reel made money, not only how many DMs went out.</li>"
         "<li><b>Follow-ups.</b> A second message a few hours later is where most paid clicks come from.</li></ul>"),
        ("LinkDM alternatives at a glance", tools_table(["{brand}", "ManyChat", "LinkDM", "ReplyKaro", "InstantDM", "CreatorFlow", "ReplyRush", "Inrō"])),
        ("1. {brand}: best for creators who sell",
         "<p>{brand} does everything LinkDM's core plan does (comment-to-DM on any reel, all posts or the next post, story replies, "
         "follow to unlock) and adds an AI DM agent that answers follow-up questions from your FAQ in English, Hindi or Hinglish. "
         "You also get choice menus, a follow-up offer, broadcasts and a report that shows views, comments, DMs, followers and sales per reel.</p>"
         + US_SHORT
         + fig("auto-dm-list", "ReplyInbox Auto DM list with DMs sent, leads, followers gained and each automation's runs and clicks",
               "{brand}'s Auto DM list: every automation with its runs, clicks and followers.")),
        ("2. ManyChat: best for multi-channel bots",
         "<p>ManyChat has the most powerful flow builder and covers Instagram, Messenger, WhatsApp, TikTok and Telegram. The catch for "
         "creators is pricing by active contacts: a reel that brings 5,000 new commenters can move you into a higher tier. Pick it if you "
         "need one bot across many channels. See <a href=\"/vs/manychat\">{brand} vs ManyChat</a> and "
         "<a href=\"/guides/manychat-pricing-india\">ManyChat pricing in ₹</a>.</p>"),
        ("3. ReplyKaro: lowest price in India",
         "<p>ReplyKaro is an Indian tool with a free plan (about 1,000 DMs) and paid plans from about ₹99 a month. It covers basic "
         "comment-to-DM and story replies. It's the cheapest option if you only need a link sent; there's no AI agent or sales tracking. "
         "<a href=\"/vs/replykaro\">Full comparison</a>.</p>"),
        ("4. InstantDM, 5. CreatorFlow, 6. ReplyRush",
         "<p>All three are close to LinkDM in style. <b>InstantDM</b> has about 500 free DMs and paid plans from about $9.99. "
         "<b>CreatorFlow</b> has about 500 free DMs and Pro around $15 for about 5,000 DMs. <b>ReplyRush</b> has the biggest free DM count "
         "(about 1,500) and prices paid plans by volume, from about $10. Volume pricing is fine for small accounts, but check what a viral "
         "month would cost. Comparisons: <a href=\"/vs/instantdm\">InstantDM</a>, <a href=\"/vs/creatorflow\">CreatorFlow</a>, "
         "<a href=\"/vs/replyrush\">ReplyRush</a>.</p>"),
        ("7. Inrō: AI-first, priced by contacts",
         "<p>Inrō leads with an AI agent, priced by active contacts (free for about 100, Pro from about €12.99). Good AI, but contact "
         "pricing has the same viral-reel problem as ManyChat. <a href=\"/vs/inro\">{brand} vs Inrō</a>.</p>"),
        ("How to choose", CHECKLIST),
        ("How to switch from LinkDM without losing a single DM", SWITCH),
    ],
    "faq": [
        ("Is there a free LinkDM alternative?", "Yes. {brand}'s free plan sends 1,000 DMs a month with no card. ReplyKaro, InstantDM, ReplyRush and CreatorFlow also have free plans."),
        ("What is the cheapest LinkDM alternative in India?", "ReplyKaro, from about ₹99 a month, for basic comment-to-DM. {brand} is ₹199 with AI replies, follow-ups and sales tracking included."),
        ("Does LinkDM have AI replies?", f"Its core product is keyword comment-to-DM; AI answering isn't its focus (checked {CHECKED}). {{brand}} includes an AI DM agent on every plan."),
        ("Can I use LinkDM and {brand} together?", "Only on different reels. Two tools on the same reel send two DMs; turn one off first."),
    ],
}

ZORCHA_ALT = {
    "title": "Zorcha alternatives for Indian creators (2026): auto DM tools",
    "description": "Zorcha alternatives compared for Indian creators: ₹ pricing, free plans, follow gate, email capture and AI replies.",
    "answer": "Good Zorcha alternatives for Indian creators are {brand} (₹199 a month with email and WhatsApp capture, follow-ups and AI replies), "
              "ReplyKaro (about ₹99), SuperProfile AutoDM (store plus DMs, about ₹499), RapidDM and LinkDM. Zorcha keeps core automation "
              "free, with paid plans reported from about ₹1,199 a month and AI on credits.",
    "sections": [
        ("What Zorcha does well",
         "<p>Zorcha is an Indian Instagram DM automation tool with ₹ pricing and free core features. For a creator who only needs a link "
         "sent to commenters, that's a fair deal. Public pricing pages and reviews report paid plans from about ₹1,199 a month, with email "
         f"collection on a higher plan and AI usage on credits (checked {CHECKED}). Those last two are why creators compare it with other tools: "
         "collecting emails and answering DMs with AI are exactly what turns comments into sales.</p>"),
        ("Zorcha alternatives compared", tools_table(["{brand}", "Zorcha", "ReplyKaro", "SuperProfile AutoDM", "LinkDM", "InstantDM"])),
        ("{brand}: email and WhatsApp capture at ₹199",
         "<p>On {brand}'s Creator plan the DM can ask for an email or a WhatsApp number before sending the freebie. Numbers are checked "
         "(Indian numbers get +91), saved to Leads and exported as CSV or sent to a webhook. The same plan includes follow to unlock, "
         "story replies, a follow-up offer, broadcasts and 300 AI replies a month, so there are no separate credits to track.</p>"
         + fig("leads", "ReplyInbox Leads page listing emails and WhatsApp numbers collected from Instagram DMs with their source reel",
               "Leads collected in DMs, with the reel each one came from.")
         + US_SHORT),
        ("ReplyKaro, SuperProfile and RapidDM",
         "<p><b>ReplyKaro</b> is the low-price pick (about ₹99), for basic comment-to-DM. <b>SuperProfile</b> bundles a creator store, "
         "courses and payment pages with AutoDM, about ₹499 a month plus a fee on sales made through it. <b>RapidDM</b> is reported from "
         "about ₹499 with a follow gate and story replies. See <a href=\"/vs/replykaro\">ReplyKaro</a>, "
         "<a href=\"/vs/superprofile\">SuperProfile</a> and <a href=\"/vs/rapiddm\">RapidDM</a> comparisons.</p>"),
        ("What to check before you switch", CHECKLIST),
        ("Moving your automations", SWITCH),
        ("Which one is right for you",
         "<ul><li><b>Only need the link sent, lowest cost:</b> ReplyKaro or {brand}'s free plan.</li>"
         "<li><b>Want leads (email / WhatsApp) and follow-ups:</b> {brand} Creator.</li>"
         "<li><b>Want a store and course hosting in the same product:</b> SuperProfile.</li>"
         "<li><b>Happy with Zorcha's free features:</b> stay. Switching only pays off if you need what it locks.</li></ul>"),
    ],
    "faq": [
        ("Is Zorcha free?", f"Its core features are free; paid plans are reported from about ₹1,199 a month (checked {CHECKED})."),
        ("Which Zorcha alternative collects emails?", "{brand} collects emails and WhatsApp numbers in the DM on its ₹199 Creator plan."),
        ("Are these tools safe for my account?", "Tools that use Meta's official API and login are safe. Never share your Instagram password. See <a href=\"/guides/is-instagram-dm-automation-safe\">is DM automation safe</a>."),
    ],
}

CHATFUEL_ALT = {
    "title": "Chatfuel alternatives for Instagram DM automation (2026)",
    "description": "Chatfuel alternatives for Instagram creators: cheaper comment-to-DM tools with free plans, flat pricing and AI replies included.",
    "answer": "For Instagram creators, the main Chatfuel alternatives are {brand} (free plan, Creator ₹199 / $9 with 300 AI replies included), "
              "ManyChat, LinkDM, InstantDM and CreatorFlow. Chatfuel is a business chatbot platform; recent reviews report plans from about "
              "$20 a month (Business) and $100 (Agency) with AI paid from a credit wallet and no full free plan.",
    "sections": [
        ("Why Instagram creators leave Chatfuel",
         "<p>Chatfuel started as a Facebook Messenger bot builder and now covers Instagram, WhatsApp, Facebook and websites for businesses. "
         f"Reviews checked in October and November 2026 report Business from about $20 a month (about $18 billed yearly), Agency from about "
         "$100, AI usage paid from a prepaid credit wallet, and no full free plan; some September 2026 sources listed higher prices, so check "
         "Chatfuel's pricing page. For a creator who mainly wants \"comment GUIDE, get the link\", that's a lot of platform and a dollar bill "
         "that keeps changing with AI use.</p>"),
        ("Chatfuel alternatives compared", tools_table(["{brand}", "Chatfuel", "ManyChat", "LinkDM", "InstantDM", "CreatorFlow"])),
        ("{brand}: made for comment-to-DM, AI included",
         "<p>{brand} is built around the creator flow: reel comment, DM with a button, follow to unlock, email or WhatsApp, follow-up offer. "
         "The AI DM agent answers the questions after the link from your FAQ, in the person's language, and hands the chat to you when it "
         "should (a refund, an angry message, a brand deal). AI replies are part of the plan, not a wallet: 25 to try on Free, 300 on Creator, "
         "2,000 on Pro.</p>"
         + fig("ai-inbox", "ReplyInbox AI Inbox showing conversations the AI answered and ones handed to the creator",
               "The AI Inbox: answered by AI, and the chats that need you.")
         + US_SHORT),
        ("ManyChat, LinkDM, InstantDM, CreatorFlow",
         "<p><b>ManyChat</b> is the closest to Chatfuel in power (visual flows, many channels) and is priced by contacts. <b>LinkDM</b>, "
         "<b>InstantDM</b> and <b>CreatorFlow</b> are simpler Instagram-first tools with free plans and dollar pricing. If you're coming "
         "from Chatfuel because it was too much, any of these is easier; if you need WhatsApp too, ManyChat is the one.</p>"),
        ("Keep Chatfuel if",
         "<ul><li>You run bots for a business across WhatsApp, Facebook, Instagram and a website from one place.</li>"
         "<li>You need its integrations or agency features for many client businesses.</li></ul>"
         "<p>Otherwise, for an Instagram creator, a dedicated comment-to-DM tool is cheaper and quicker to set up.</p>"),
        ("Checklist", CHECKLIST),
        ("Switching", SWITCH),
    ],
    "faq": [
        ("Does Chatfuel have a free plan?", f"Reviews checked in {CHECKED} report no full free plan; some mention a limited free tier without AI. Check Chatfuel's pricing page."),
        ("What's a cheaper Chatfuel alternative for Instagram?", "{brand}: free for 1,000 DMs a month, then ₹199 / $9 a month with unlimited DMs and 300 AI replies."),
        ("Is AI extra on {brand}?", "No. AI replies are included in every plan (25 to try on Free, 300 on Creator, 2,000 on Pro); extra packs are optional."),
    ],
}

CANCEL_MANYCHAT = {
    "title": "How to cancel your ManyChat subscription (and what to use next)",
    "description": "Step by step: cancel ManyChat Pro on the web, in the App Store or Google Play, what happens to your automations, and cheaper alternatives.",
    "answer": "To cancel ManyChat Pro, open ManyChat on the web, go to Settings → Billing, click Cancel Subscription, pick a reason and confirm. "
              "Only the account Owner or an Admin sees Billing. If you paid through Apple or Google, cancel in that store's subscriptions page. "
              "Your Pro features stay until the end of the paid period.",
    "sections": [
        ("Cancel on the web (most accounts)",
         "<ol><li>Open ManyChat in a browser (not the phone app) and pick the right account at the top left.</li>"
         "<li>Go to <b>Settings → Billing</b>.</li><li>Click <b>Cancel Subscription</b>.</li>"
         "<li>Choose a reason, add a short note and confirm with <b>Cancel My Subscription</b>.</li></ol>"
         f"<p>These are the steps in ManyChat's help centre (checked {CHECKED}). If you change your mind before the period ends, the billing "
         "page shows a button to go back to Pro.</p>"),
        ("Don't see the Billing tab?",
         "<p>Only the account's Owner or an Admin can see Billing. Ask the Owner to cancel, or to give you Admin under "
         "<b>Settings → Team Members</b>. If you have several ManyChat accounts (one per Instagram page), each has its own subscription: "
         "cancel each one.</p>"),
        ("Paid through the App Store or Google Play",
         "<p>If you started Pro in the ManyChat phone app, the store bills you, so cancelling in ManyChat won't stop it. On iPhone: "
         "Settings → your name → Subscriptions → ManyChat → Cancel. On Android: Google Play → profile → Payments & subscriptions → "
         "Subscriptions → ManyChat → Cancel.</p>"),
        ("What happens after you cancel",
         "<ul><li>Pro stays on until the end of the period you paid for. Cancel a few days before the billing date to avoid another charge.</li>"
         "<li>After that the account drops to Free. Free has contact and feature limits, so some automations can stop working.</li>"
         "<li>Your contacts stay in ManyChat. Export them first if you want them elsewhere (Contacts → select all → export).</li></ul>"),
        ("Before you cancel: move your automations",
         "<p>The risk in cancelling is the reels that still get comments: if their automation stops, people comment and get nothing. "
         "Set up the replacement first, then cancel.</p>" + SWITCH),
        ("Why creators cancel ManyChat",
         "<p>ManyChat is priced by active contacts. Creators on Instagram collect contacts fast (every commenter is one), so a few good "
         "reels push the bill up even when sales don't move. Paid in dollars, that also means forex charges in India. See "
         "<a href=\"/guides/manychat-pricing-india\">ManyChat pricing in ₹</a>.</p>"),
        ("Cheaper ManyChat alternatives",
         tools_table(["{brand}", "ManyChat", "LinkDM", "ReplyKaro", "InstantDM", "Inrō"])
         + "<p>More options: <a href=\"/guides/manychat-alternatives\">ManyChat alternatives</a>.</p>"),
    ],
    "faq": [
        ("Can I cancel ManyChat from the phone app?", "Only if you paid through the App Store or Google Play, and then you cancel in that store. Web subscriptions are cancelled at Settings → Billing on the web."),
        ("Will I get a refund?", "ManyChat usually keeps Pro on until the period ends rather than refunding part of it. Ask its support if you were charged by mistake."),
        ("Do my automations stop right away?", "No, they keep running on Pro until the paid period ends; after that Free plan limits apply."),
        ("What's a cheaper alternative?", "{brand} is free for 1,000 DMs a month and ₹199 / $9 a month for unlimited DMs, with no per-contact pricing."),
    ],
}

BEST_INDIA = {
    "title": "Best Instagram DM automation tools in India (2026): prices in ₹",
    "description": "The best Instagram auto DM tools for Indian creators in 2026, compared in ₹: free plans, UPI, Hinglish AI replies, follow gate and lead capture.",
    "answer": "The best Instagram DM automation tools in India in 2026 are {brand} (₹199 a month, AI replies in Hinglish, UPI), ReplyKaro "
              "(cheapest, about ₹99), SuperProfile AutoDM (store plus DMs, about ₹499), Zorcha (free core features), RapidDM, Influish and "
              "global tools such as ManyChat and LinkDM paid in dollars.",
    "sections": [
        ("What Indian creators need from an auto DM tool",
         "<p>Indian creators' needs are a little different from the US blogs most comparisons are written for:</p>"
         "<ul><li><b>₹ pricing with UPI.</b> A $19 plan is ₹1,600+ plus forex charges on many cards.</li>"
         "<li><b>Hinglish.</b> Your audience comments \"link bhejo\" and asks \"Hindi mein hai?\". Keywords should catch variants, and AI "
         "replies should answer in the same mix.</li>"
         "<li><b>WhatsApp numbers.</b> In India a WhatsApp number is often worth more than an email.</li>"
         "<li><b>Viral spikes.</b> A reel can get 20,000 comments in a day. Per-contact or per-DM pricing punishes that.</li></ul>"),
        ("Indian and global tools compared in ₹", tools_table(["{brand}", "ReplyKaro", "SuperProfile AutoDM", "Zorcha", "Influish", "ManyChat", "LinkDM", "InstantDM"])),
        ("{brand}",
         "<p>Made in India for Instagram creators, coaches and small brands. Free plan with 1,000 DMs a month; Creator at ₹199 adds "
         "unlimited DMs, follow to unlock, email and WhatsApp capture, story replies, follow-ups, broadcasts and an AI agent that replies "
         "in English, Hindi or Hinglish. Pay with UPI, cards or netbanking.</p>"
         + fig("reel-report", "ReplyInbox reel report showing views, comments, keyword uses, DMs sent and follows per reel",
               "The reel report: which reel brought followers and sales.") + US_SHORT),
        ("ReplyKaro and Influish: the budget picks",
         "<p><b>ReplyKaro</b> starts around ₹99 a month with a free plan of about 1,000 DMs, for basic comment-to-DM and story replies. "
         "<b>Influish</b> markets itself as the cheapest, at about ₹499 a year by its own blog; we couldn't confirm its feature limits by "
         f"plan when we checked ({CHECKED}). Both suit creators who only need a link sent. <a href=\"/vs/replykaro\">ReplyKaro comparison</a>, "
         "<a href=\"/vs/influish\">Influish comparison</a>.</p>"),
        ("SuperProfile, Zorcha, RapidDM",
         "<p><b>SuperProfile</b> is a creator store with AutoDM included, about ₹499 a month plus a fee on sales through it. "
         "<b>Zorcha</b> keeps core features free; paid plans are reported from about ₹1,199. <b>RapidDM</b> is reported from about ₹499 "
         "with a follow gate. Comparisons: <a href=\"/vs/superprofile\">SuperProfile</a>, <a href=\"/vs/zorcha\">Zorcha</a>, "
         "<a href=\"/vs/rapiddm\">RapidDM</a>.</p>"),
        ("ManyChat and LinkDM from India",
         "<p>Both work well from India but bill in dollars: ManyChat by contacts (from about $15–17), LinkDM from about $19. Worth it if "
         "you need ManyChat's multi-channel flows; otherwise an Indian tool does the same Instagram job for less. "
         "<a href=\"/guides/manychat-pricing-india\">ManyChat pricing in ₹</a>.</p>"),
        ("How to pick in 2 minutes",
         "<ul><li><b>Just the link, lowest price:</b> ReplyKaro, or {brand} Free.</li>"
         "<li><b>Followers + leads + sales from reels:</b> {brand} Creator.</li>"
         "<li><b>Need a store and courses in the same tool:</b> SuperProfile.</li>"
         "<li><b>Many channels incl. WhatsApp bots:</b> ManyChat.</li></ul>" + CHECKLIST),
    ],
    "faq": [
        ("Which Instagram auto DM tool is free in India?", "{brand}, ReplyKaro, Zorcha and LinkDM all have free plans. {brand}'s free plan has 1,000 DMs a month with no card."),
        ("Which tool replies in Hinglish?", "{brand}'s AI agent replies in the language the person writes in, including Hinglish and Hindi."),
        ("Can I pay with UPI?", "Yes on {brand} (Razorpay: UPI, cards, netbanking). Most Indian tools accept UPI; dollar tools usually need a card."),
        ("Is it safe for my account?", "Yes, if the tool uses Meta's official API and login. Never give any tool your password."),
    ],
}

MANYCHAT_VS_LINKDM = {
    "title": "ManyChat vs LinkDM (2026): which is better for Instagram?",
    "description": "ManyChat vs LinkDM compared for Instagram: pricing by contacts vs DMs, free plans, follow gate, flows and AI, plus a cheaper third option.",
    "answer": "LinkDM is simpler and cheaper for Instagram-only creators (about 1,000 free DMs, Pro from about $19 with flat pricing). ManyChat is "
              "more powerful (visual flows, WhatsApp, TikTok, Telegram) but priced by active contacts, so viral reels raise the bill. If you "
              "want comment-to-DM plus AI replies at ₹199 / $9, {brand} is a third option.",
    "sections": [
        ("The short answer",
         "<ul><li><b>Pick LinkDM</b> if Instagram is your only channel and you want comment-to-DM working in five minutes.</li>"
         "<li><b>Pick ManyChat</b> if you need complex flows or the same bot on WhatsApp, Messenger and TikTok.</li>"
         "<li><b>Pick {brand}</b> if you want LinkDM's simplicity plus an AI agent, follow-ups and sales per reel, priced in ₹.</li></ul>"),
        ("Side by side",
         "<div class=\"scroll\"><table><thead><tr><th></th><th>ManyChat</th><th>LinkDM</th><th>{brand}</th></tr></thead><tbody>"
         "<tr><td>Free plan</td><td>Up to about 1,000 contacts</td><td>About 1,000 DMs, with branding</td><td>1,000 DMs a month</td></tr>"
         "<tr><td>Paid from</td><td>About $15–17, rises with contacts</td><td>About $19</td><td>₹199 / $9, unlimited DMs</td></tr>"
         "<tr><td>Channels</td><td>Instagram, Messenger, WhatsApp, TikTok, Telegram</td><td>Instagram (and Facebook)</td><td>Instagram</td></tr>"
         "<tr><td>Builder</td><td>Visual flow builder</td><td>Simple form</td><td>Simple 4-step builder</td></tr>"
         "<tr><td>Follow to unlock</td><td>Yes, built with conditions</td><td>On Pro</td><td>Creator and up</td></tr>"
         "<tr><td>AI replies</td><td>Paid add-on / higher plans</td><td>Limited</td><td>Included (300 on Creator)</td></tr>"
         "<tr><td>Sales per reel</td><td>Via integrations</td><td>No</td><td>Yes</td></tr>"
         "</tbody></table></div>"
         f"<p class=\"note\">ManyChat and LinkDM details from their pages and public reviews, checked {CHECKED}.</p>"),
        ("Pricing: contacts vs DMs",
         "<p>This is the biggest difference. ManyChat counts <b>active contacts</b>: everyone who has messaged your account. On "
         "Instagram every commenter who gets your DM becomes a contact, so a reel that gets 8,000 comments can move you two price tiers "
         "in a week. LinkDM charges a flat monthly price with DM caps per plan, which is easier to predict. {brand} is flat with no DM cap "
         "on paid plans.</p>"),
        ("Features creators actually use",
         "<p>Most creators use four things: keyword comment-to-DM on a reel, a button with the link, follow to unlock, and story replies. "
         "Both tools do these. ManyChat goes much further (conditions, tags, sequences, integrations) but takes longer to set up. "
         "LinkDM keeps it to a form. Neither answers free-text questions well out of the box, which is where an AI agent helps.</p>"
         + fig("wizard-keyword", "Automation editor step choosing a keyword, once per person, and comment replies",
               "{brand}'s builder: keyword, DM, button, done.")),
        ("What it costs as you grow",
         "<p>Here's how the three price models play out for a creator whose reels bring in new commenters every month. ManyChat's "
         "numbers move with active contacts, LinkDM's with the plan's DM cap, {brand}'s don't move on paid plans.</p>"
         "<div class=\"scroll\"><table><thead><tr><th>Commenters a month</th><th>ManyChat</th><th>LinkDM</th><th>{brand}</th></tr></thead><tbody>"
         "<tr><td>500</td><td>Free or entry Pro</td><td>Free plan</td><td>Free plan</td></tr>"
         "<tr><td>5,000</td><td>A higher contact tier</td><td>Pro, about $19</td><td>Creator, ₹199 / $9</td></tr>"
         "<tr><td>50,000 (a viral month)</td><td>Several tiers higher; contacts stay counted</td><td>Pro or a higher DM cap</td><td>Creator, ₹199 / $9</td></tr>"
         "</tbody></table></div>"
         "<p>ManyChat lets you delete inactive contacts to lower the count, but that's manual work every month. With flat pricing you "
         "can post a reel that goes viral without checking your bill first.</p>"),
        ("Moving between them",
         "<p>Whichever way you switch, the rule is the same: build the new automation on the reels that still get comments, turn the "
         "old one off, test with a second account, then cancel. Keep the same keyword so the reel's caption and pinned comment still work. If you're leaving ManyChat, export your contacts first; see "
         "<a href=\"/guides/how-to-cancel-manychat-subscription\">how to cancel ManyChat</a>.</p>"),
        ("Ease of setup",
         "<p>LinkDM: about 5 minutes for the first automation. ManyChat: 15–30 minutes the first time, faster once you have templates. "
         "{brand}: about 5 minutes, with a template per goal (freebie, followers, leads, sale).</p>"),
        ("Our verdict",
         "<p>For most Instagram creators, ManyChat is more tool than needed and its contact pricing hurts on viral reels. LinkDM is "
         "the simpler pick. If you also want the questions after the link answered and to see which reel sold, try {brand} free: "
         "<a href=\"/vs/manychat\">{brand} vs ManyChat</a>, <a href=\"/vs/linkdm\">{brand} vs LinkDM</a>.</p>"),
    ],
    "faq": [
        ("Is LinkDM cheaper than ManyChat?", "Usually, for Instagram-only creators with a growing audience, because LinkDM doesn't price by contacts."),
        ("Can I move from ManyChat to LinkDM or {brand}?", "Yes. Rebuild your live automations, turn the old ones off, then cancel. See <a href=\"/guides/how-to-cancel-manychat-subscription\">how to cancel ManyChat</a>."),
        ("Which has better AI?", "ManyChat sells AI on higher plans; LinkDM's focus is keyword automation. {brand} includes an AI DM agent on every plan."),
    ],
}

NEW_GUIDES = {
    "linkdm-alternatives": LINKDM_ALT,
    "zorcha-alternatives": ZORCHA_ALT,
    "chatfuel-alternatives": CHATFUEL_ALT,
    "how-to-cancel-manychat-subscription": CANCEL_MANYCHAT,
    "best-instagram-dm-automation-tools-india": BEST_INDIA,
    "manychat-vs-linkdm": MANYCHAT_VS_LINKDM,
}

# ---------------------------------------------------------------- comparisons: /vs/<slug>

CHATFUEL = {
    "name": "Chatfuel",
    "title": "Chatfuel alternative for Instagram creators",
    "description": "{brand} vs Chatfuel for Instagram: pricing, free plan, AI credits, comment-to-DM and follow gate compared.",
    "answer": "Chatfuel is a chatbot platform for businesses across Instagram, WhatsApp, Facebook and websites; recent reviews report plans "
              "from about $20 a month with AI paid from a credit wallet and no full free plan. {brand} is built for Instagram creators: "
              "free for 1,000 DMs, Creator at ₹199 / $9 with unlimited DMs and 300 AI replies included.",
    "them": ["Business chatbot platform, many channels", "Business plan reported from about $20 a month, Agency about $100",
             "AI paid from a prepaid credit wallet", "No full free plan reported"],
    "us": ["Free plan with 1,000 DMs a month", "Creator ₹199 / $9: unlimited DMs, 300 AI replies included",
           "Follow to unlock, email and WhatsApp capture", "Sales per reel", "₹ pricing with UPI"],
    "choose_them": "you run business bots across WhatsApp, Facebook, Instagram and a website from one place.",
    "choose_us": "you're an Instagram creator who wants comment-to-DM, followers and leads with AI included at a flat price.",
    "sections": [
        ("Two different products",
         "<p>Chatfuel grew out of Facebook Messenger bots and today serves businesses: support, lead generation and sales across "
         "several channels, with a flow builder and AI agents. {brand} does one thing deeply: Instagram comments and DMs for creators, "
         "coaches and small brands. If you compare them on Instagram comment-to-DM, {brand} has more creator features for less money; "
         "on multi-channel business bots, Chatfuel does more.</p>"),
        ("Pricing",
         "<div class=\"scroll\"><table><thead><tr><th></th><th>Chatfuel</th><th>{brand}</th></tr></thead><tbody>"
         "<tr><td>Free</td><td>No full free plan reported</td><td>1,000 DMs a month, 25 AI replies to try</td></tr>"
         "<tr><td>Entry plan</td><td>Business, about $20 a month (about $18 yearly)</td><td>Creator, ₹199 / $9 a month</td></tr>"
         "<tr><td>AI</td><td>Prepaid credit wallet</td><td>Included: 300 replies on Creator, 2,000 on Pro</td></tr>"
         "<tr><td>Several accounts</td><td>Agency, about $100 a month</td><td>Pro ₹599 (3), Agency ₹2,000 (10)</td></tr>"
         "</tbody></table></div>"
         f"<p class=\"note\">Chatfuel figures from public reviews of its pricing page, checked {CHECKED}; some earlier sources list higher "
         "prices, so confirm on Chatfuel's site.</p>"),
        ("Instagram features side by side",
         "<div class=\"scroll\"><table><thead><tr><th>Feature</th><th>Chatfuel</th><th>{brand}</th></tr></thead><tbody>"
         "<tr><td>Comment-to-DM on a reel</td><td>Yes, built in the flow builder</td><td>Yes, any reel, all posts or the next post</td></tr>"
         "<tr><td>Follow to unlock</td><td>Possible with conditions</td><td>One switch (Creator+)</td></tr>"
         "<tr><td>Email / WhatsApp capture</td><td>Yes, in flows</td><td>Yes, checked and exported</td></tr>"
         "<tr><td>AI answers in Hinglish</td><td>AI agents on credits</td><td>Yes, from your FAQ, with hand-off rules</td></tr>"
         "<tr><td>Which reel sold</td><td>Via integrations</td><td>Built-in reel report and sales tracking</td></tr>"
         "<tr><td>Setup time</td><td>Longer: a flow builder</td><td>About 5 minutes</td></tr>"
         "</tbody></table></div>"
         + fig("wizard-follow-email", "Automation step asking the person to follow and share their email before getting the link",
               "Follow to unlock plus email capture in one step.")),
        ("The same automation in both",
         "<p>Take a common creator setup: comment PDF on a reel, get a DM asking you to follow, then the PDF link, and a reminder "
         "3 hours later if you didn't tap. In Chatfuel you build this as a flow: an Instagram comment trigger, a message block, a condition "
         "on follow status, a delay block and a second message, and you test each branch. In {brand} you pick the reel, type PDF, write the "
         "DM, switch on Follow to unlock and Follow-up, and save. Both work; one is a builder for any bot, the other a form for this exact "
         "job. If you hand automations to a team member or a VA, the form is also easier to keep right.</p>"),
        ("Moving from Chatfuel",
         "<p>List your live Instagram flows, rebuild the ones on reels that still get comments, switch the Chatfuel ones off, test with "
         "a second account, then cancel. Your Chatfuel contacts stay there; export them if you need the list.</p>"),
        ("Who should pick which",
         "<p>A D2C brand with a support team, a website chat and WhatsApp campaigns will get more from Chatfuel's breadth. A creator whose "
         "reels say \"comment GUIDE\" will get set up faster and pay less on {brand}, and the AI is part of the plan rather than a "
         "balance to top up. More options: <a href=\"/guides/chatfuel-alternatives\">Chatfuel alternatives</a>.</p>"),
    ],
    "faq_extra": [
        ("Is Chatfuel good for Instagram?", "Yes for businesses that want bots on several channels. For creators doing comment-to-DM, simpler tools are cheaper."),
        ("Does {brand} support WhatsApp bots?", "{brand} collects WhatsApp numbers from Instagram DMs; it doesn't run WhatsApp chatbots."),
    ],
}

INFLUISH = {
    "name": "Influish",
    "title": "Influish alternative",
    "description": "{brand} vs Influish: Instagram DM automation price in ₹, free plan, AI replies, follow gate and lead capture compared.",
    "answer": "Influish markets itself as the cheapest Instagram DM automation in India, about ₹499 a year by its own blog, with a free plan "
              "and AI on higher plans. {brand} is ₹199 a month (₹1,999 a year) with unlimited DMs, follow to unlock, email and WhatsApp "
              "capture, follow-ups and 300 AI replies included, plus a free plan with 1,000 DMs.",
    "them": ["Very low yearly price (about ₹499 a year, by its own blog)", "Free plan", "AI features on higher plans (per its blog)",
             "Indian pricing"],
    "us": ["Free plan with 1,000 DMs a month", "Creator ₹199: unlimited DMs, 300 AI replies", "Follow to unlock, email and WhatsApp capture",
           "Follow-ups, broadcasts, menus", "Reel report and sales per automation"],
    "choose_them": "you only need a basic link sent and the lowest yearly price matters most.",
    "choose_us": "you want followers, leads and sales from your reels, with AI replies and reporting included.",
    "sections": [
        ("Price: cheapest vs most included",
         "<p>Influish's pitch is price: its blog says DM automation for about ₹499 a year (about ₹41 a month). That's hard to beat if "
         f"all you need is a link in a DM. We couldn't confirm its plan-by-plan limits for the follow gate or AI when we checked ({CHECKED}), "
         "so check its pricing page for what each plan includes. {brand} costs more (₹199 a month or ₹1,999 a year) and includes the "
         "features that make reels pay: follow to unlock, lead capture, a follow-up offer, an AI agent and sales per reel.</p>"),
        ("Side by side",
         "<div class=\"scroll\"><table><thead><tr><th></th><th>Influish</th><th>{brand}</th></tr></thead><tbody>"
         "<tr><td>Free plan</td><td>Yes</td><td>Yes, 1,000 DMs a month</td></tr>"
         "<tr><td>Paid price</td><td>About ₹499 a year (its own blog)</td><td>₹199 a month / ₹1,999 a year</td></tr>"
         "<tr><td>Follow to unlock</td><td>Not confirmed by plan</td><td>Yes (Creator+)</td></tr>"
         "<tr><td>Email / WhatsApp capture</td><td>Not confirmed by plan</td><td>Yes (Creator+)</td></tr>"
         "<tr><td>AI replies</td><td>On higher plans (per its blog)</td><td>Included: 300 a month on Creator</td></tr>"
         "<tr><td>Sales per reel</td><td>Not found</td><td>Yes</td></tr>"
         "</tbody></table></div>"
         f"<p class=\"note\">Influish details from its own site and blog, checked {CHECKED}.</p>"),
        ("What the extra ₹ buys you",
         "<p>Say a reel gets 2,000 comments. A basic tool sends 2,000 links. With a follow gate, a chunk of those people follow you first; "
         "with email or WhatsApp capture you keep a list you can sell to later; a follow-up 3 hours later recovers people who didn't open "
         "the link; and the AI answers the 50 people who ask \"price kya hai?\". On a ₹999 product, one extra sale pays for five months of Creator.</p>"
         + fig("sales", "ReplyInbox Sales page showing revenue and orders per automation and reel", "Sales per automation and reel.")),
        ("Free plans compared",
         "<p>Both have a free plan, so you can try before paying. {brand}'s free plan sends 1,000 DMs a month with comment-to-DM on every "
         "reel and post, keyword DMs, Live comment replies and 25 AI replies to see how the agent answers. Check Influish's free plan "
         "limits on its site. A good test: run the same keyword on two similar reels, one per tool, for a week, and compare DMs delivered, "
         "link taps and follows.</p>"),
        ("Setup and support",
         "<p>{brand} connects with Instagram's official login, sets up an automation in about 5 minutes with templates per goal "
         "(freebie, followers, leads, sale) and has a phone app with alerts when the AI hands a chat to you. Whatever you pick, make sure "
         "it uses Meta's official login and never asks for your password.</p>"),
        ("Which to pick",
         "<p>Pick Influish if you just want the cheapest link-sender for the year. Pick {brand} if your reels are a funnel (followers, "
         "leads, sales). You can start {brand} free and upgrade only if the reel report shows it's worth it. See also "
         "<a href=\"/guides/best-instagram-dm-automation-tools-india\">best tools in India</a>.</p>"),
    ],
    "faq_extra": [
        ("Is Influish really ₹499 a year?", f"That's the price its own blog advertises (checked {CHECKED}). Check its pricing page for current limits."),
        ("Is {brand} cheaper yearly?", "Creator is ₹1,999 a year (about 2 months free vs monthly), with unlimited DMs and AI replies included."),
    ],
}

NEW_COMPARE = {"chatfuel": CHATFUEL, "influish": INFLUISH}

# Target keywords per page, for the /owner SEO tracker (the search terms each page is written to rank for)
TARGETS = {
    "/guides/linkdm-alternatives": ["linkdm alternatives", "linkdm alternative"],
    "/guides/zorcha-alternatives": ["zorcha alternatives", "zorcha alternative"],
    "/guides/chatfuel-alternatives": ["chatfuel alternatives", "chatfuel alternative instagram"],
    "/guides/how-to-cancel-manychat-subscription": ["how to cancel manychat subscription", "cancel manychat"],
    "/guides/best-instagram-dm-automation-tools-india": ["best instagram dm automation tools india", "instagram auto dm tool india"],
    "/guides/manychat-vs-linkdm": ["manychat vs linkdm", "linkdm vs manychat"],
    "/vs/chatfuel": ["chatfuel vs", "chatfuel instagram"],
    "/vs/influish": ["influish alternative", "influish"],
}
