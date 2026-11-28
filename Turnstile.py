import logging
import time

from seleniumbase import SB

log = logging.getLogger("captcha")

TURNSTILE_SELECTORS = (
    '[name*="cf-turnstile"]',
    ".cf-turnstile",
    'iframe[src*="challenges.cloudflare.com"]',
)

INVISIBLE_RECAPTCHA_SELECTORS = (
    ".grecaptcha-badge",                      # badge shown by invisible v2 / v3
    '.g-recaptcha[data-size="invisible"]',
    'iframe[src*="recaptcha/api2/anchor"]',
    'iframe[title="reCAPTCHA"]',
    'script[src*="recaptcha/api.js"]',
    'script[src*="recaptcha/enterprise.js"]',
)

HCAPTCHA_SELECTORS = (
    ".h-captcha",
    '[name="h-captcha-response"]',
    'iframe[src*="hcaptcha.com"]',
    'script[src*="hcaptcha.com/1/api.js"]',
)


def _check_page(url: str, selectors: tuple, label: str, **sb_kwargs):
    """Load the page and report which of the selectors are present.
    Always returns (status, detail, duration), never None."""
    started = time.perf_counter()
    try:
        with SB(uc=False, test=False, **sb_kwargs) as sb:
            sb.activate_cdp_mode()
            sb.goto(url)
            sb.sleep(2)
            found = [s for s in selectors if sb.is_element_present(s)]
        if found:
            status = "verified"
            detail = f"Page loaded; {label} detected via {found[0]}"
        else:
            status = "no_captcha_found"
            detail = f"Page loaded; no {label} found"
    except Exception as error:
        status, detail = "failed", f"{type(error).__name__}: {error}"
    duration = time.perf_counter() - started
    log.info("%s check url=%s status=%s detail=%s", label, url, status, detail)
    return status, detail, duration


def turnsile_solver(url: str):
    """Loads the page and reports whether a Turnstile is present. Does not solve it."""
    return _check_page(url, TURNSTILE_SELECTORS, "Turnstile", locale="en")


def solveinvisible(url: str):
    """Loads the page and reports whether an invisible reCAPTCHA is present. Does not solve it."""
    return _check_page(url, INVISIBLE_RECAPTCHA_SELECTORS, "invisible reCAPTCHA")


def check_hcaptcha(url: str):
    """Loads the page and reports whether an hCaptcha is present. Does not solve it."""
    return _check_page(url, HCAPTCHA_SELECTORS, "hCaptcha")