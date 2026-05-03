import os
import re
import time
import uuid
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any


TEAM_NAME = os.getenv("TEAM_NAME", "Rachit Solo")
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "rachit@example.com")
BOT_VERSION = "0.1.0"
START_TIME = time.time()


STATE: dict[str, dict[str, dict[str, Any]]] = {
    "category": {},
    "merchant": {},
    "customer": {},
    "trigger": {},
}
VERSIONS: dict[str, dict[str, int]] = {
    "category": {},
    "merchant": {},
    "customer": {},
    "trigger": {},
}
CONVERSATIONS: dict[str, dict[str, Any]] = {}
SENT_SUPPRESSIONS: set[str] = set()


AUTO_REPLY_PATTERNS = [
    "automated response",
    "auto reply",
    "auto-reply",
    "thank you for contacting",
    "we will get back",
    "our team will contact",
    "our team will get back",
    "this is an automated assistant",
    "this is an automated message",
]
POSITIVE_PATTERNS = [
    "yes",
    "haan",
    "ha",
    "ok",
    "okay",
    "sure",
    "send",
    "go ahead",
    "let's do it",
    "lets do it",
    "please do",
]
STOP_PATTERNS = [
    "stop",
    "unsubscribe",
    "not interested",
    "dont message",
    "don't message",
    "no thanks",
    "no thank you",
    "mat bhejo",
]
HOSTILE_PATTERNS = [
    "idiot",
    "stupid",
    "bakwas",
    "shut up",
    "spam",
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def contains_any(text: str, patterns: list[str]) -> bool:
    haystack = normalize_text(text)
    return any(p in haystack for p in patterns)


def get_category_for_merchant(merchant: dict[str, Any]) -> dict[str, Any] | None:
    return STATE["category"].get(merchant.get("category_slug"))


def format_pct(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{round(value * 100)}%"


def get_owner_name(merchant: dict[str, Any]) -> str:
    identity = merchant.get("identity", {})
    return identity.get("owner_first_name") or identity.get("name") or "there"


def choose_salutation(category: dict[str, Any], merchant: dict[str, Any], customer: dict[str, Any] | None = None) -> str:
    if customer:
        return customer.get("identity", {}).get("name", "there")

    voice = category.get("voice", {})
    first_name = get_owner_name(merchant)
    for example in voice.get("salutation_examples", []):
        if "{first_name}" in example:
            return example.replace("{first_name}", first_name)
    return first_name


def pick_digest_item(category: dict[str, Any], trigger: dict[str, Any]) -> dict[str, Any] | None:
    digest = category.get("digest", [])
    item_id = trigger.get("payload", {}).get("top_item_id")
    if item_id:
        for item in digest:
            if item.get("id") == item_id:
                return item
    return digest[0] if digest else None


def choose_active_offer(merchant: dict[str, Any], category: dict[str, Any]) -> str | None:
    for offer in merchant.get("offers", []):
        if offer.get("status") == "active":
            return offer.get("title")
    catalog = category.get("offer_catalog", [])
    if catalog:
        return catalog[0].get("title")
    return None


def review_theme_snippet(merchant: dict[str, Any]) -> str | None:
    themes = merchant.get("review_themes", [])
    if not themes:
        return None
    top = themes[0]
    theme = top.get("theme", "service")
    count = top.get("occurrences_30d")
    if count:
        return f"{theme} came up {count} times in recent reviews"
    return f"recent reviews mention {theme}"


def maybe_hinglish(category: dict[str, Any], merchant: dict[str, Any], message: str) -> str:
    languages = merchant.get("identity", {}).get("languages", [])
    code_mix = category.get("voice", {}).get("code_mix", "")
    if "hi" not in languages and "hindi" not in code_mix:
        return message
    return message.replace("Quick one:", "Quick one:").replace("Want me to?", "Chalega?")


def compose_research_digest(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    item = pick_digest_item(category, trigger)
    salutation = choose_salutation(category, merchant)
    high_risk = merchant.get("customer_aggregate", {}).get("high_risk_adult_count")
    if item:
        source = item.get("source", "this week's digest")
        summary = item.get("summary", item.get("title", "A useful update landed"))
        actionable = item.get("actionable", "I can draft the next step for you")
        hook = f"{salutation}, quick one: {summary}"
        if high_risk:
            hook += f" You currently have {high_risk} high-risk adults in your base,"
        body = f"{hook} so this is not generic. If useful, I can draft a short WhatsApp/action note based on {source}. Chalega?"
        rationale = f"Research digest trigger tied to merchant-specific cohort and a concrete next step: {actionable}."
        return body, rationale

    body = f"{salutation}, quick one: a category-relevant research digest landed. I can pull the key point and draft the merchant-facing next step for you. Chalega?"
    rationale = "Research trigger without a matched digest item; kept it truthful and action-oriented."
    return body, rationale


def compose_compliance(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    item = pick_digest_item(category, trigger)
    deadline = trigger.get("payload", {}).get("deadline_iso")
    if item:
        title = item.get("title", "A compliance update landed")
        deadline_text = f" before {deadline[:10]}" if deadline else ""
        body = f"{salutation}, heads up: {title}.{deadline_text} I can turn this into a 3-point checklist for your team so nothing gets missed. Want that?"
        rationale = "Compliance trigger with deadline framing and a low-effort checklist CTA."
        return body, rationale

    body = f"{salutation}, heads up: a compliance-related update is active for your category. I can summarize the exact action items for your team in 3 bullets. Want that?"
    rationale = "Generic compliance fallback with no fabricated details."
    return body, rationale


def compose_reminder(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any], customer: dict[str, Any]) -> tuple[str, str]:
    customer_name = choose_salutation(category, merchant, customer)
    merchant_name = merchant.get("identity", {}).get("name", "the clinic")
    kind = trigger.get("kind")
    services = customer.get("relationship", {}).get("services_received", [])
    service = services[-1].replace("_", " ") if services else "visit"
    preferred_slots = customer.get("preferences", {}).get("preferred_slots")

    if kind == "appointment_tomorrow":
        body = f"Hi {customer_name}, gentle reminder from {merchant_name}: your appointment is due tomorrow. If you need a different time, reply here and we can help with a better slot."
        rationale = "Appointment reminder using the customer-facing trigger with a simple reschedule CTA."
        return body, rationale

    if kind == "customer_lapsed_hard":
        days_since = trigger.get("payload", {}).get("days_since_last_visit")
        previous_focus = trigger.get("payload", {}).get("previous_focus", service)
        body = f"Hi {customer_name}, it’s been {days_since} days since your last visit at {merchant_name}. Since you were focused on {previous_focus.replace('_', ' ')}, we can help you restart gently from where you left off if that helps."
        rationale = "Hard-lapse winback trigger using the exact inactivity window and prior customer goal."
        return body, rationale

    if kind in {"recall_due", "trial_followup", "chronic_refill_due", "customer_lapsed_soft"}:
        slot_line = f" {preferred_slots.replace('_', ' ')} slots are usually easiest to arrange." if preferred_slots else ""
        body = f"Hi {customer_name}, this is a quick follow-up from {merchant_name}. You were last in touch for {service}.{slot_line} If you'd like, we can help with the next step here."
        rationale = f"Customer-facing {kind} trigger with a gentle, non-pushy follow-up."
        return body, rationale

    body = f"Hi {customer_name}, quick note from {merchant_name}: there’s a timely follow-up pending on your side. Reply here if you want help with the next step."
    rationale = "Generic customer-facing fallback."
    return body, rationale


def compose_perf(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    perf = merchant.get("performance", {})
    views = perf.get("views")
    calls = perf.get("calls")
    ctr = format_pct(perf.get("ctr"))
    delta = perf.get("delta_7d", {})
    kind = trigger.get("kind")

    if kind == "perf_spike":
        body = f"{salutation}, nice signal: you’re at {views} views and {calls} calls in the last {perf.get('window_days', 30)} days. This looks like a good window to push one specific offer before momentum cools. Want me to draft it?"
        rationale = "Performance spike trigger converted into a momentum-based CTA."
        return body, rationale

    body = f"{salutation}, quick check: you're at {views} views, {calls} calls and {ctr or 'current CTR available'} right now. Recent movement looks softer than usual, so I can draft one concrete fix-first message instead of a generic promo. Want that?"
    if delta:
        rationale = f"Performance dip trigger referencing current merchant metrics and recent deltas: {delta}."
    else:
        rationale = "Performance dip trigger using available merchant metrics."
    return body, rationale


def compose_competitor(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    locality = merchant.get("identity", {}).get("locality", "your area")
    offer = choose_active_offer(merchant, category)
    offer_line = f" Your active {offer} hook could be a strong defensive angle." if offer else ""
    body = f"{salutation}, quick one: a fresh competitor signal showed up around {locality}.{offer_line} I can draft a sharper listing/update message so existing demand finds you first. Want me to?"
    rationale = "Competitor trigger framed as practical defense, not fear-based hype."
    return body, rationale


def compose_active_planning(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    topic = trigger.get("payload", {}).get("intent_topic", "the idea").replace("_", " ")
    last_message = trigger.get("payload", {}).get("merchant_last_message")
    category_slug = merchant.get("category_slug")

    if category_slug == "restaurants" and "thali" in topic:
        body = f"{salutation}, you already said yes to the corporate bulk thali idea, so I’d move straight to structure: 3 price slabs, veg/non-veg split, and a weekday lunch CTA. Want me to draft that exact package text?"
        rationale = "Active planning intent detected; skipped re-qualification and moved directly to a concrete restaurant package draft."
        return body, rationale

    if category_slug == "gyms" and "kids yoga" in topic:
        body = f"{salutation}, for the kids yoga summer camp I’d keep it simple: 4-week batch, age split, parent-friendly timing, and one trial-class hook. Want me to draft the exact WhatsApp copy and program outline?"
        rationale = "Active planning intent for kids yoga translated into an immediately usable program structure."
        return body, rationale

    message_line = f" Last message was: '{last_message[:70]}...' " if last_message else " "
    body = f"{salutation}, you’ve already shown intent on {topic}.{message_line}I can move straight to the exact draft/structure instead of asking another qualifier. Want me to?"
    rationale = "Active planning intent should transition directly into action."
    return body, rationale


def compose_category_seasonal(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    payload = trigger.get("payload", {})
    trends = payload.get("trends", [])
    if trends:
        clean_trends = ", ".join(t.replace("_", " ") for t in trends[:3])
        body = f"{salutation}, summer demand has shifted: {clean_trends}. This is more of a shelf-mix opportunity than a generic promo. Want me to draft one practical stock/display nudge you can use this week?"
        rationale = "Seasonal category trigger uses concrete demand shifts from the payload and reframes toward practical action."
        return body, rationale

    season = payload.get("season", "this season").replace("_", " ")
    body = f"{salutation}, demand is shifting in {season}. I can turn that into one category-specific action for your business instead of a broad seasonal promo. Want it?"
    rationale = "Seasonal trigger fallback using the explicit season from payload."
    return body, rationale


def compose_cde(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    item = pick_digest_item(category, {"payload": {"top_item_id": trigger.get("payload", {}).get("digest_item_id")}})
    credits = trigger.get("payload", {}).get("credits")
    fee = trigger.get("payload", {}).get("fee", "").replace("_", " ")
    if item:
        title = item.get("title", "A CDE session is live")
        date = item.get("date", "")
        date_text = date[:10] if date else "soon"
        fee_text = f", {fee}" if fee else ""
        body = f"{salutation}, small heads up: {title} is on {date_text} with {credits or 0} CDE credits{fee_text}. If useful, I can pull the 2 points most relevant to your clinic so you don’t have to sift through it."
        rationale = "CDE opportunity trigger tied to a real digest item, event date, and credits."
        return body, rationale

    body = f"{salutation}, a category-relevant CDE opportunity is active right now. I can summarize the most relevant takeaways for your practice in 2 bullets. Want that?"
    rationale = "Fallback CDE opportunity message without invented details."
    return body, rationale


def compose_gbp_unverified(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    payload = trigger.get("payload", {})
    uplift = format_pct(payload.get("estimated_uplift_pct"))
    verification_path = payload.get("verification_path", "standard verification").replace("_", " ")
    body = f"{salutation}, your Google Business Profile is still unverified, which usually slows down updates and trust. Estimated upside here is around {uplift or 'meaningful'} once fixed. If you want, I can break the {verification_path} path into 3 simple steps."
    rationale = "GBP unverified trigger uses the explicit verification state, likely upside, and verification path."
    return body, rationale


def compose_festival(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    seasonal = category.get("seasonal_beats", [])
    note = seasonal[0].get("note") if seasonal else "seasonal demand usually shifts during this window"
    offer = choose_active_offer(merchant, category)
    offer_line = f" {offer} could be the lead hook." if offer else ""
    if trigger.get("kind") == "ipl_match_today":
        payload = trigger.get("payload", {})
        match = payload.get("match", "today's match")
        venue = payload.get("venue", "the local stadium")
        body = f"{salutation}, {match} is on tonight at {venue}, so this is a timing play, not a generic weekend promo.{offer_line} I can draft one match-night hook built around fast ordering / group orders. Want it?"
        rationale = "IPL trigger tied to same-day event timing and restaurant demand behavior."
        return body, rationale

    body = f"{salutation}, festive window is opening and {note}.{offer_line} I can draft one timely WhatsApp/listing idea that fits your category and current demand. Want it?"
    rationale = "Festival trigger tied to category seasonality and a concrete offer hook."
    return body, rationale


def compose_curious(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    locality = merchant.get("identity", {}).get("locality", "your area")
    trend = category.get("trend_signals", [])
    if trend:
        top = trend[0]
        query = top.get("query", "local demand")
        delta = format_pct(top.get("delta_yoy"))
        body = f"{salutation}, quick curiosity check: searches around '{query}' are up {delta or 'meaningfully'} in/around {locality}. Want the exact angle I’d test first for your listing?"
        rationale = "Curiosity trigger using a category trend signal and a lightweight CTA."
        return body, rationale

    body = f"{salutation}, quick curiosity check: there’s a local demand pattern worth testing for your category this week. Want the exact idea first, not a generic promo?"
    rationale = "Curious-ask fallback with a single clear CTA."
    return body, rationale


def compose_review_theme(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    snippet = review_theme_snippet(merchant) or "a repeat customer theme is emerging"
    body = f"{salutation}, quick heads up: {snippet}. I can draft one simple response/improvement message you can use before it affects more reviews. Want me to?"
    rationale = "Review-theme trigger converted into a practical merchant action."
    return body, rationale


def compose_dormant_or_renewal(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    sub = merchant.get("subscription", {})
    kind = trigger.get("kind")
    if kind == "renewal_due":
        days_remaining = sub.get("days_remaining")
        day_line = f" You have {days_remaining} days remaining." if days_remaining is not None else ""
        body = f"{salutation}, quick nudge:{day_line} before renewal I can summarize the highest-signal wins still left on your profile so the decision is easier. Want that?"
        rationale = "Renewal trigger framed as value recap instead of pressure."
        return body, rationale

    history = merchant.get("conversation_history", [])
    last_intent = history[-1].get("body") if history else None
    intent_line = f" Last time you mentioned: '{last_intent[:70]}...' " if last_intent else " "
    body = f"{salutation}, picking this back up.{intent_line}I can restart with one concrete next step instead of a full re-explainer. Want me to?"
    rationale = "Dormancy trigger leverages prior conversation history for a soft restart."
    return body, rationale


def compose_generic(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any]) -> tuple[str, str]:
    salutation = choose_salutation(category, merchant)
    body = f"{salutation}, quick one: a relevant update is active for your business right now. I can turn it into one specific action message for you instead of a generic suggestion. Want me to?"
    rationale = f"Generic fallback for trigger kind {trigger.get('kind')}."
    return body, rationale


def compose_message(category: dict[str, Any], merchant: dict[str, Any], trigger: dict[str, Any], customer: dict[str, Any] | None = None) -> dict[str, Any]:
    kind = trigger.get("kind")
    if trigger.get("scope") == "customer" and customer:
        body, rationale = compose_reminder(category, merchant, trigger, customer)
        cta = "open_ended"
        send_as = "merchant_on_behalf"
    elif kind == "research_digest":
        body, rationale = compose_research_digest(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind in {"regulation_change", "supply_alert"}:
        body, rationale = compose_compliance(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind in {"perf_dip", "seasonal_perf_dip", "perf_spike", "milestone_reached"}:
        body, rationale = compose_perf(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind == "competitor_opened":
        body, rationale = compose_competitor(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind == "active_planning_intent":
        body, rationale = compose_active_planning(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind == "category_seasonal":
        body, rationale = compose_category_seasonal(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind == "cde_opportunity":
        body, rationale = compose_cde(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind == "gbp_unverified":
        body, rationale = compose_gbp_unverified(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind in {"festival_upcoming", "ipl_match_today"}:
        body, rationale = compose_festival(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind == "curious_ask_due":
        body, rationale = compose_curious(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind == "review_theme_emerged":
        body, rationale = compose_review_theme(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    elif kind in {"dormant_with_vera", "renewal_due", "bridal_followup"}:
        body, rationale = compose_dormant_or_renewal(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"
    else:
        body, rationale = compose_generic(category, merchant, trigger)
        cta = "open_ended"
        send_as = "vera"

    return {
        "body": maybe_hinglish(category, merchant, body),
        "cta": cta,
        "send_as": send_as,
        "suppression_key": trigger.get("suppression_key", f"sup:{trigger.get('id', uuid.uuid4().hex)}"),
        "rationale": rationale,
    }


def build_template_name(trigger: dict[str, Any]) -> str:
    scope = trigger.get("scope", "merchant")
    kind = trigger.get("kind", "generic")
    return f"vera_{scope}_{kind}_v1".replace("-", "_")


def build_template_params(merchant: dict[str, Any], trigger: dict[str, Any], customer: dict[str, Any] | None = None) -> list[str]:
    params = [get_owner_name(merchant), trigger.get("kind", "update")]
    if customer:
        params.append(customer.get("identity", {}).get("name", "customer"))
    return params


def should_send_trigger(trigger: dict[str, Any]) -> bool:
    suppression_key = trigger.get("suppression_key")
    if suppression_key and suppression_key in SENT_SUPPRESSIONS:
        return False
    return True


def detect_reply_mode(message: str) -> str:
    text = normalize_text(message)
    if contains_any(text, AUTO_REPLY_PATTERNS):
        return "auto_reply"
    if contains_any(text, STOP_PATTERNS):
        return "stop"
    if contains_any(text, HOSTILE_PATTERNS):
        return "hostile"
    if "?" in text:
        return "question"
    if contains_any(text, POSITIVE_PATTERNS):
        return "positive"
    return "neutral"


def handle_reply(conversation: dict[str, Any], message: str) -> dict[str, Any]:
    mode = detect_reply_mode(message)
    auto_reply_count = conversation.get("auto_reply_count", 0)

    if mode == "auto_reply":
        auto_reply_count += 1
        conversation["auto_reply_count"] = auto_reply_count
        if auto_reply_count >= 2:
            return {
                "action": "end",
                "rationale": "Repeated auto-reply detected; ending gracefully to avoid wasting turns.",
            }
        return {
            "action": "send",
            "body": "Samajh gaya. If this reaches the owner/manager, I can keep it simple and send just the exact next step here.",
            "cta": "open_ended",
            "rationale": "Possible auto-reply detected; making one last concise routing attempt.",
        }

    if mode == "stop":
        return {
            "action": "end",
            "rationale": "Merchant/customer explicitly opted out or declined.",
        }

    if mode == "hostile":
        return {
            "action": "end",
            "rationale": "Conversation turned hostile/off-mission; ending politely.",
        }

    if mode == "positive":
        return {
            "action": "send",
            "body": "Perfect. I’ll keep it practical and send the exact draft/next step here so you can review quickly.",
            "cta": "open_ended",
            "rationale": "Positive intent detected; moving straight to action instead of re-qualifying.",
        }

    if mode == "question":
        trigger = conversation.get("trigger", {})
        kind = trigger.get("kind", "update").replace("_", " ")
        return {
            "action": "send",
            "body": f"Short version: this is about the current {kind} signal tied to your business. I can keep it to one exact recommendation if that’s easier.",
            "cta": "open_ended",
            "rationale": "Direct answer to a clarifying question while keeping momentum.",
        }

    return {
        "action": "wait",
        "wait_seconds": 1800,
        "rationale": "No clear intent detected; backing off instead of forcing the conversation.",
    }


def healthz() -> dict[str, Any]:
    return {
        "status": "ok",
        "uptime_seconds": int(time.time() - START_TIME),
        "contexts_loaded": {scope: len(items) for scope, items in STATE.items()},
    }


def metadata() -> dict[str, Any]:
    return {
        "team_name": TEAM_NAME,
        "team_members": ["Rachit Agarwal"],
        "model": "deterministic-rules-v1",
        "approach": "Standard-library Python HTTP bot with in-memory context store, deterministic trigger templates, and lightweight reply-state handling",
        "contact_email": CONTACT_EMAIL,
        "version": BOT_VERSION,
        "submitted_at": utc_now_iso(),
    }


def receive_context(req: dict[str, Any]) -> dict[str, Any]:
    scope = req.get("scope")
    context_id = req.get("context_id")
    version = req.get("version")
    payload = req.get("payload")

    if scope not in STATE:
        return {"accepted": False, "reason": "invalid_scope", "details": scope}
    if not isinstance(context_id, str) or not isinstance(version, int) or not isinstance(payload, dict):
        return {"accepted": False, "reason": "malformed_request"}

    current_version = VERSIONS[scope].get(context_id)
    if current_version is not None and current_version > version:
        return {
            "accepted": False,
            "reason": "stale_version",
            "current_version": current_version,
        }

    if current_version == version:
        return {
            "accepted": True,
            "ack_id": f"ack_{context_id}_{version}",
            "stored_at": utc_now_iso(),
        }

    STATE[scope][context_id] = payload
    VERSIONS[scope][context_id] = version
    return {
        "accepted": True,
        "ack_id": f"ack_{context_id}_{version}",
        "stored_at": utc_now_iso(),
    }


def tick(req: dict[str, Any]) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    trigger_ids = req.get("available_triggers", [])
    if not isinstance(trigger_ids, list):
        return {"actions": []}

    for trigger_id in trigger_ids:
        trigger = STATE["trigger"].get(trigger_id)
        if not trigger or not should_send_trigger(trigger):
            continue

        merchant = STATE["merchant"].get(trigger.get("merchant_id"))
        if not merchant:
            continue
        category = get_category_for_merchant(merchant)
        if not category:
            continue

        customer = None
        customer_id = trigger.get("customer_id")
        if customer_id:
            customer = STATE["customer"].get(customer_id)

        composed = compose_message(category, merchant, trigger, customer)
        conversation_id = f"conv_{uuid.uuid4().hex[:12]}"
        CONVERSATIONS[conversation_id] = {
            "conversation_id": conversation_id,
            "merchant_id": trigger.get("merchant_id"),
            "customer_id": customer_id,
            "trigger": trigger,
            "last_body": composed["body"],
            "auto_reply_count": 0,
        }

        SENT_SUPPRESSIONS.add(composed["suppression_key"])
        actions.append(
            {
                "conversation_id": conversation_id,
                "merchant_id": trigger.get("merchant_id"),
                "customer_id": customer_id,
                "send_as": composed["send_as"],
                "trigger_id": trigger_id,
                "template_name": build_template_name(trigger),
                "template_params": build_template_params(merchant, trigger, customer),
                "body": composed["body"],
                "cta": composed["cta"],
                "suppression_key": composed["suppression_key"],
                "rationale": composed["rationale"],
            }
        )

    return {"actions": actions[:20]}


def reply(req: dict[str, Any]) -> dict[str, Any]:
    conversation_id = req.get("conversation_id")
    message = req.get("message", "")
    conversation = CONVERSATIONS.get(conversation_id)
    if not conversation:
        return {
            "action": "end",
            "rationale": "Unknown conversation_id; ending safely.",
        }

    result = handle_reply(conversation, str(message))
    if result.get("action") == "send":
        conversation["last_body"] = result.get("body")
    return result


class VeraHandler(BaseHTTPRequestHandler):
    def _send_text(self, body: str, status: int = 200, content_type: str = "text/plain; charset=utf-8") -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/":
            self._send_text(
                "magicpin Vera bot is running.\n\n"
                "Try:\n"
                "GET /v1/healthz\n"
                "GET /v1/metadata\n"
                "POST /v1/context\n"
                "POST /v1/tick\n"
                "POST /v1/reply\n"
            )
            return
        if self.path == "/v1/healthz":
            self._send_json(healthz())
            return
        if self.path == "/v1/metadata":
            self._send_json(metadata())
            return
        self._send_json(
            {
                "error": "not_found",
                "hint": "Use /v1/healthz or /v1/metadata in the browser. The judge uses /v1/* endpoints."
            },
            status=404,
        )

    def do_POST(self) -> None:
        try:
            data = self._read_json()
        except json.JSONDecodeError:
            self._send_json({"accepted": False, "reason": "invalid_json"}, status=400)
            return

        if self.path == "/v1/context":
            result = receive_context(data)
            status = 200 if result.get("accepted", True) else 400 if result.get("reason") == "invalid_scope" else 409 if result.get("reason") == "stale_version" else 200
            self._send_json(result, status=status)
            return
        if self.path == "/v1/tick":
            self._send_json(tick(data))
            return
        if self.path == "/v1/reply":
            self._send_json(reply(data))
            return
        self._send_json({"error": "not_found"}, status=404)

    def log_message(self, format: str, *args: Any) -> None:
        return


def run_server() -> None:
    port = int(os.getenv("PORT", "8080"))
    server = HTTPServer(("0.0.0.0", port), VeraHandler)
    print(f"Serving on http://0.0.0.0:{port}")
    server.serve_forever()


if __name__ == "__main__":
    run_server()
