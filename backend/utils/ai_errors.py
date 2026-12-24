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


# OpenRouter sets credit aside for every request still in progress. Several writers at once,
# each allowed a very long reply, can reserve more than the balance, and it then refuses the
# next request with a 402 whose reason is "in_flight_budget_exhausted" and whose hint is to
# retry once the others finish. The account is NOT empty: waiting fixes it.
_TIED_UP = re.compile(r"in[_\s-]?flight", re.I)

CREDIT_TIED_UP = ("The AI account's credit was held by other work in progress, so this couldn't start. "
                  "Try again in a minute. If it keeps happening, the account is nearly out of credit.")


def _chain(error: BaseException | str | None):
    seen = 0
    while error is not None and seen < 5:
        yield str(error)
        error = getattr(error, "__cause__", None) or getattr(error, "__context__", None) \
            if isinstance(error, BaseException) else None
        seen += 1


def credit_tied_up(error: BaseException | str | None) -> bool:
    """True when the AI account has credit but it is reserved by requests still in progress.
    Worth waiting and trying again, unlike an empty account."""
    return any(_TIED_UP.search(text) for text in _chain(error))


def out_of_credits(error: BaseException | str | None) -> bool:
    """True when an error (or its causes) says the AI account has no credits left, which no
    retry can fix. Credit that is only tied up by work in progress is not this."""
    if credit_tied_up(error):
        return False
    return any(_CREDITS.search(text) for text in _chain(error))


def credit_sentence(error: BaseException | str | None) -> str | None:
    """The plain sentence for a credit problem, or None when the error is something else."""
    if credit_tied_up(error):
        return CREDIT_TIED_UP
    return OUT_OF_CREDITS if out_of_credits(error) else None
