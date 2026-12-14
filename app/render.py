"""What a nudge says, in the owner's language.

One place decides the wording, so a Hindi reminder and an English one carry the
same facts: which document, which vehicle, the date, and how long is left.
"""

from datetime import date

DOC_LABEL = {
    "insurance": {"hi": "बीमा", "en": "insurance"},
    "puc": {"hi": "प्रदूषण प्रमाण पत्र (PUC)", "en": "PUC certificate"},
    "fitness": {"hi": "फिटनेस प्रमाण पत्र", "en": "fitness certificate"},
    "road_tax": {"hi": "रोड टैक्स", "en": "road tax"},
    "licence": {"hi": "ड्राइविंग लाइसेंस", "en": "driving licence"},
}

SUPPORTED = ("hi", "en")


def normalize_language(language: str | None) -> str:
    code = (language or "").strip().lower()
    return "hi" if code.startswith("hi") else "en"


def _label(doc_type: str, language: str) -> str:
    return DOC_LABEL.get(doc_type, {}).get(language, doc_type.replace("_", " "))


def _expiry_phrase(days_remaining: int, valid_until: date, language: str) -> str:
    if days_remaining < 0:
        if language == "hi":
            return f"{valid_until} को खत्म हो चुका है, {abs(days_remaining)} दिन पहले।"
        return f"expired on {valid_until}, {abs(days_remaining)} days ago."
    if days_remaining == 0:
        return "आज खत्म हो रहा है।" if language == "hi" else "expires today."
    if language == "hi":
        return f"{valid_until} को खत्म हो रहा है, {days_remaining} दिन बाकी हैं।"
    return f"expires on {valid_until}, {days_remaining} days left."


def render_nudge(
    *,
    doc_type: str,
    reg_number: str | None,
    valid_until: date,
    today: date,
    owner_name: str | None,
    language: str | None,
) -> tuple[str, str, str]:
    """Return (language used, notification title, message text)."""
    lang = normalize_language(language)
    days = (valid_until - today).days
    label = _label(doc_type, lang)
    name = (owner_name or "").strip() or ("जी" if lang == "hi" else "there")
    expiry = _expiry_phrase(days, valid_until, lang)

    if lang == "hi":
        subject = f"{label} ({reg_number})" if reg_number else label
        title = f"{label} की वैधता"
        text = (
            f"नमस्ते {name},\n"
            f"आपका {subject} {expiry}\n"
            f"समय पर नवीनीकरण करवा लें, वरना चालान हो सकता है।\n"
            f"रिमाइंडर बंद करने के लिए STOP लिखकर भेजें।"
        )
        return lang, title, text

    subject = f"{label} for {reg_number}" if reg_number else label
    title = f"{label} expiry"
    text = (
        f"Hi {name},\n"
        f"your {subject} {expiry}\n"
        f"Please renew it in time to avoid a fine.\n"
        f"Reply STOP to stop reminders."
    )
    return lang, title, text
