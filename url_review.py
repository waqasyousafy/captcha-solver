import re
import time
from typing import Tuple
from urllib.parse import urlparse
from seleniumbase import SB
from DrissionPage import ChromiumOptions, ChromiumPage
from RecaptchaSolver import RecaptchaSolver

CHROME_ARGUMENTS = [
    "-no-first-run",
    "-force-color-profile=srgb",
    "-metrics-recording-only",
    "-password-store=basic",
    "-use-mock-keychain",
    "-export-tagged-pdf",
    "-no-default-browser-check",
    "-disable-background-mode",
    "-enable-features=NetworkService,NetworkServiceInProcess",
    "-disable-features=FlashDeprecationWarning",
    "-deny-permission-prompts",
    "-disable-gpu",
    "-accept-lang=en-US",
    "--disable-usage-stats",
    "--disable-crash-reporter",
    "--no-sandbox"
]

CAPTCHA_PATTERNS = {
    "reCAPTCHA": re.compile(
        r"google\.com/recaptcha|gstatic\.com/recaptcha|"
        r"g-recaptcha-response", re.I
    ),
    "hCaptcha": re.compile(
        r"hcaptcha\.com|h-captcha-response", re.I
    ),
    "Cloudflare Turnstile": re.compile(
        r"challenges\.cloudflare\.com|cf-turnstile", re.I
    ),
}


def create_browser() -> ChromiumPage:
    options = ChromiumOptions().auto_port()

    for argument in CHROME_ARGUMENTS:
        options.set_argument(argument)

    return ChromiumPage(addr_or_opts=options)


def detect_captcha(driver: ChromiumPage):
    html = driver.html or ""

    return [
        provider
        for provider, pattern in CAPTCHA_PATTERNS.items()
        if pattern.search(html)
    ]


def review_url(driver, url):
    started = time.perf_counter()

    try:
        driver.get(url)
        time.sleep(3)

        providers = detect_captcha(driver)

        if providers:
            print(f"CAPTCHA detected: {', '.join(providers)}")
            # Confirm verification was accepted

            print("CAPTCHA detected: after")
            recaptchaSolver = RecaptchaSolver(driver)
            print("CAPTCHA detected: after 1")
            t0 = time.time()
            print("CAPTCHA detected: after 2")
            recaptchaSolver.solveCaptcha()
            print("CAPTCHA detected: after 3")
            print(f"Time to solve the captcha: {time.time()-t0:.2f} seconds")
            # driver.ele("#recaptcha-demo-submit").click()
            # driver.close()

            return (
            "verified",
            "Page loaded;  CAPTCHA detected",
            time.perf_counter() - started,
        )



        print("CAPTCHA detected: before sucess return")
        return (
            "failed",
            "Page loaded; no CAPTCHA detected",
            time.perf_counter() - started,
        )

    except Exception as error:
        print(f"CAPTCHA detected: failed {type(error).__name__}: {error}")
        return (
            "failed",
            f"{type(error).__name__}: {error}",
            time.perf_counter() - started,
        )