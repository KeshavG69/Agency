"""Tell a person plainly when the AI service is out of credits, instead of "Try again".

OpenRouter refuses with 402 (no credits / in-flight budget) or 403 (the key's own spend limit);
Anthropic, called directly, refuses with a 400 that says the credit balance is too low.
Retrying can't fix either: someone has to add credits or raise the limit. The sentence here is
ours, so it is safe to show in the browser (never the raw error: it names keys and accounts).
"""
from __future__ import annotations

import re

_CREDITS = re.compile(
    r"exceed your available credits|insufficient credits|key limit exceeded|spend limit|"
    r"in_flight_budget|requires more credits|out of credits|\b402\b|payment required|"
    # Anthropic, called directly: a 400 whose text is "Your credit balance is too low to access
    # the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits."
    r"credit balance is too low|purchase credits|billing_error", re.I)

OUT_OF_CREDITS = ("The AI service has run out of credits, so this couldn't finish. Ask your admin "
                  "to add credits to the AI account (or raise the key's limit), then try again.")


def out_of_credits(error: BaseException | str | None) -> bool:
    """True when an error (or its causes) says the AI account has no credits left."""
    seen = 0
    while error is not None and seen < 5:
        if _CREDITS.search(str(error)):
            return True
        error = getattr(error, "__cause__", None) or getattr(error, "__context__", None) \
            if isinstance(error, BaseException) else None
        seen += 1
    return False
