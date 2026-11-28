import logging
import re
import time
from typing import Callable, Dict, Optional, Tuple

from url_review import create_browser, review_url
from Turnstile import turnsile_solver,solveinvisible,check_hcaptcha

# (status, detail, duration_seconds), same shape review_url returns
ReviewResult = Tuple[str, str, float]
Handler = Callable[[object, str], ReviewResult]

log = logging.getLogger("captcha")

_REGISTRY: Dict[str, Handler] = {}
# Types whose handler opens its own browser session: close ours afterwards
# so the next row (of any type) starts with a fresh browser.
_RESET_AFTER: set = set()


def normalize_type(value: Optional[str]) -> str:
    """'reCAPTCHA v2' -> 'recaptchav2', '"""
    return re.sub(r"[^a-z0-9]", "", (value or "").casefold())


def register(*names: str, reset_after: bool = False):
    def decorator(func: Handler) -> Handler:
        for name in names:
            key = normalize_type(name)
            _REGISTRY[key] = func
            if reset_after:
                _RESET_AFTER.add(key)
        return func

    return decorator


def _tag(result: ReviewResult, captcha_type: str) -> ReviewResult:
    status, detail, duration = result
    return status, f"[{captcha_type}] {detail}", duration


@register("recaptcha v2", "recaptcha", "recaptchav2", "invisible recaptcha")
def handle_recaptcha_v2(browser, url: str) -> ReviewResult:
    # Add reCAPTCHA v2-specific detection here (e.g. iframe[src*='recaptcha'])
    return _tag(review_url(browser, url), "recaptcha_v2")


@register("recaptcha v3", "recaptchav3")
def handle_recaptcha_v3(browser, url: str) -> ReviewResult:
    # v3 is invisible; detect the script tag / badge instead of a widget
    return _tag(review_url(browser, url), "recaptcha_v3")


@register("hcaptcha")
def handle_hcaptcha(browser, url: str) -> ReviewResult:
    return _tag(check_hcaptcha(url), "hcaptcha")


@register("turnstile", "cloudflare turnstile", reset_after=True)
def handle_turnstile(browser, url: str) -> ReviewResult:
    return _tag(turnsile_solver(url), "turnstile")

@register("invisible turnstile", "invisible turnstile", reset_after=True)
def handle_invisible_turnstile(browser, url: str) -> ReviewResult:
    return _tag(solveinvisible(url), "invisible turnstile")


@register("image", "image captcha", "text captcha")
def handle_image_captcha(browser, url: str) -> ReviewResult:
    return _tag(review_url(browser, url), "image")


@register("none", "", "no captcha")
def handle_no_captcha(browser, url: str) -> ReviewResult:
    return review_url(browser, url)


def handle_unknown(browser, url: str, raw_type: str) -> ReviewResult:
    status, detail, duration = review_url(browser, url)
    return status, f"[unknown type '{raw_type}'] {detail}", duration


def is_browser_alive(browser) -> bool:
    """True if the browser/driver still answers. Works with DrissionPage- and Selenium-style objects."""
    if browser is None:
        return False
    probes = (lambda b: b.url, lambda b: b.title, lambda b: b.current_url)
    for probe in probes:
        try:
            probe(browser)
            return True
        except AttributeError:
            continue  # this API doesn't have that attribute, try the next probe
        except Exception:
            return False  # disconnected / session closed
    return True  # no probe available, assume alive


class BrowserSession:
    """Owns the browser and reopens it whenever it has been closed."""

    def __init__(self) -> None:
        self.browser = None
        self.restarts = 0

    def ensure(self):
        if not is_browser_alive(self.browser):
            if self.browser is not None:
                self.restarts += 1
                self._quiet_close()
            self.browser = create_browser()
        return self.browser

    def _quiet_close(self) -> None:
        # DrissionPage: quit() closes the whole browser, close() only the tab.
        closer = getattr(self.browser, "quit", None) or getattr(self.browser, "close", None)
        try:
            if closer:
                closer()
        except Exception:
            pass
        self.browser = None

    def close(self) -> None:
        if self.browser is not None:
            self._quiet_close()


def _coerce_result(result, started: float) -> ReviewResult:
    """Always return (status, detail, duration), even if a handler returned None or something odd."""
    elapsed = time.perf_counter() - started
    if result is None:
        return "no_result", "Handler returned None (no result)", elapsed
    try:
        status, detail, duration = result
        return status, detail, duration
    except (TypeError, ValueError):
        return "no_result", f"Handler returned an unexpected value: {result!r}", elapsed


def dispatch(session: BrowserSession, url: str, captcha_type: Optional[str]) -> ReviewResult:
    key = normalize_type(captcha_type)
    handler = _REGISTRY.get(key)
    handler_name = getattr(handler, "__name__", "handle_unknown")
    if handler is None:
        raw = captcha_type or ""
        handler = lambda b, u: handle_unknown(b, u, raw)
    log.info("DISPATCH url=%s type=%r key=%r handler=%s reset_after=%s",
             url, captcha_type, key, handler_name, key in _RESET_AFTER)

    for attempt in (1, 2):
        browser = session.ensure()  # reopens the browser if it was closed
        started = time.perf_counter()
        log.info("  attempt=%d browser_alive=%s restarts=%d", attempt,
                 is_browser_alive(browser), session.restarts)
        try:
            raw_result = handler(browser, url)
            log.info("  handler returned type=%s value=%r", type(raw_result).__name__, raw_result)
            result = _coerce_result(raw_result, started)
        except Exception as error:
            alive = is_browser_alive(browser)
            log.exception("  handler raised %s: %s (browser_alive=%s)",
                          type(error).__name__, error, alive)
            # Browser died mid-call: loop once more with a fresh browser.
            if attempt == 2 or alive:
                raise
            log.warning("  browser is dead, retrying with a new browser")
            continue
        if key in _RESET_AFTER:
            # e.g. Turnstile: it used its own browser session, so close ours.
            # The next dispatch() call opens a brand-new browser via session.ensure().
            log.info("  reset_after: closing session, next row gets a new browser")
            session.close()
            log.info("  FINAL %r", result)
            return result
        # Retry once if the browser closed under us (failed or empty result).
        if attempt == 1 and result[0] in ("failed", "no_result") and not is_browser_alive(browser):
            log.warning("  status=%s and browser is dead, retrying with a new browser", result[0])
            continue
        log.info("  FINAL %r", result)
        return result
    return result