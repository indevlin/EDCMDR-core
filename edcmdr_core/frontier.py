"""When to remind a player about their Frontier sign-in.

Frontier asks for a fresh sign-in about every SIGNIN_DAYS days: the refresh token
stops working and the player must sign in again. ED Commanders keeps squadron
membership current from that sign-in (MEMBERSHIP_DAYS without one and it lapses),
so hosts warn WARN_DAYS before and keep saying so once it has ended.
"""
import time

SIGNIN_DAYS = 30
WARN_DAYS = 5
MEMBERSHIP_DAYS = 45
DAY = 86400


def signin_notice(signed_in: float | None, expired_at: float | None, now: float | None = None) -> str | None:
    """The reminder to show, or None. signed_in: when the player last signed in (None when unknown);
    expired_at: when Frontier ended the sign-in (None while it holds)."""
    now = time.time() if now is None else now
    if expired_at:
        return "Your Frontier sign-in has ended. Sign in again to keep Frontier data and squadron access."
    if not signed_in:
        return None
    left = signed_in + SIGNIN_DAYS * DAY - now
    if left > WARN_DAYS * DAY:
        return None
    days = max(0, int(left // DAY))
    when = "today" if days == 0 else ("in 1 day" if days == 1 else f"in about {days} days")
    return f"Your Frontier sign-in ends {when}. Sign in again before then to keep Frontier data and squadron access."
