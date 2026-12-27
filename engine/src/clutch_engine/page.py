"""The page model shared by all three tiers, and the rules that decide when to escalate."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from functools import cached_property
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from scrapling.parser import Selector


class Tier(str, Enum):
    HTTP = "http"
    BROWSER = "browser"
    STEERED = "steered"


class Verdict(str, Enum):
    OK = "ok"
    CHALLENGE = "challenge"
    LOGIN = "login"
    TWO_FACTOR = "two_factor"
    BLOCKED = "blocked"
    RATE_LIMITED = "rate_limited"
    JS_SHELL = "js_shell"

    @property
    def needs_human(self) -> bool:
        return self in (Verdict.CHALLENGE, Verdict.LOGIN, Verdict.TWO_FACTOR, Verdict.BLOCKED)


@dataclass
class Page:
    url: str
    status: int
    text: str
    tier: Tier
    content_type: str = "text/html"
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def is_html(self) -> bool:
        return "html" in self.content_type or not self.content_type

    @cached_property
    def dom(self) -> Selector:
        from scrapling.parser import Selector

        return Selector(content=self.text or "<html></html>", url=self.url)

    @cached_property
    def visible_text(self) -> str:
        body = self.dom.css("body").first or self.dom
        text = body.get_all_text(strip=True, ignore_tags=("script", "style", "noscript", "template", "svg", "iframe"))
        return " ".join(str(text).split())


_CF_INTERSTITIAL = re.compile(r"_cf_chl_opt|cType: '(?:non-interactive|managed|interactive)'|/cdn-cgi/challenge-platform/h/")
_CHALLENGE_TITLE = re.compile(
    r"^(just a moment|attention required|one more step|checking your browser|verify(ing)? (that )?you are (a )?human"
    r"|are you (a )?(human|robot)|robot check|security check|access to this page has been denied|pardon our interruption)",
    re.IGNORECASE,
)
_CAPTCHA_SELECTOR = (
    'script[src*="challenges.cloudflare.com/turnstile"], .cf-turnstile, iframe[src*="hcaptcha.com"], .h-captcha,'
    ' iframe[src*="recaptcha/api2/bframe"], .g-recaptcha, script[src*="captcha-delivery.com"],'
    ' iframe[src*="captcha-delivery.com"], #px-captcha, script[src*="arkoselabs.com"], iframe[src*="arkoselabs.com"]'
)
_HUMAN_CHECK = re.compile(r"\bi('m| am) (human|not a robot)\b|\bnot a robot\b", re.IGNORECASE)
_LOGIN_PATH = re.compile(
    r"(^|/)(log-?in|sign-?in|sign_in|sso|saml2?|oauth2?|authorize|authenticate|auth|session/new|wp-login\.php)(/|$|\.)",
    re.IGNORECASE,
)
_IDP_HOSTS = re.compile(
    r"(^|\.)(accounts\.google\.com|login\.microsoftonline\.com|login\.live\.com|appleid\.apple\.com|idmsa\.apple\.com|account\.apple\.com|okta\.com"
    r"|oktapreview\.com|onelogin\.com|auth0\.com|duosecurity\.com|pingidentity\.com|pingone\.(com|eu)|jumpcloud\.com)$"
)
_OTP_FIELD = re.compile(r"(^|[_\-\[\].])(otp|totp|mfa|2fa|tfa|one[_-]?time|verification[_-]?code|security[_-]?code)", re.I)
_OTP_TEXT = re.compile(
    r"two[- ]?(factor|step)|2fa|multi[- ]?factor|verification code|authenticat(or|ion) (app|code)|one[- ]time (code|pass)"
    r"|security code|\d-digit code|enter the code",
    re.IGNORECASE,
)
_APP_ROOTS = "#root, #app, #__next, #__nuxt, #___gatsby, #svelte, app-root, [data-reactroot], [ng-app], [data-server-rendered]"


def _is_human_check(form: Selector) -> bool:
    """A form that asks for nothing but "I am human", such as Amazon's checkpoint page. The same
    words next to an email field are only protecting that form."""
    kinds = {str(e.attrib.get("type", "text")).lower() for e in form.css("input")}
    asks_more = kinds - {"checkbox", "submit", "button", "hidden", "image"} or form.css("textarea, select")
    return not asks_more and bool(_HUMAN_CHECK.search(str(form.get_all_text(separator=" "))))


def _fields(page: Page) -> list[dict[str, str]]:
    return [dict(e.attrib) for e in page.dom.css("input") if e.attrib.get("type", "text").lower() != "hidden"]


def classify(page: Page, requested_url: str) -> Verdict:
    """Decide whether this page is the content the caller asked for."""
    headers = {key.lower(): value for key, value in page.headers.items()}
    if headers.get("cf-mitigated", "").lower() == "challenge":
        return Verdict.CHALLENGE
    if page.is_html:
        verdict = _classify_html(page, requested_url)
        if verdict is not Verdict.OK:
            return verdict
    if page.status == 401:
        return Verdict.LOGIN
    if page.status == 429:
        return Verdict.RATE_LIMITED
    if page.status == 403:
        return Verdict.BLOCKED
    return Verdict.OK


def _classify_html(page: Page, requested_url: str) -> Verdict:
    dom, size = page.dom, len(page.visible_text)
    title = str(dom.css("title::text").get() or "").strip()

    # A captcha widget on a page full of content is usually just protecting a comment form.
    if size < 1500 and (_CF_INTERSTITIAL.search(page.text) or _CHALLENGE_TITLE.match(title)):
        return Verdict.CHALLENGE

    if any(_is_human_check(form) for form in dom.css("form")):
        return Verdict.CHALLENGE

    fields = _fields(page)
    passwords = [f for f in fields if f.get("type", "").lower() == "password"]
    if size < 3000:
        otp = any(
            f.get("autocomplete", "").lower() == "one-time-code" or _OTP_FIELD.search(f"{f.get('name', '')}.{f.get('id', '')}")
            for f in fields
        )
        if otp and (_OTP_TEXT.search(page.visible_text) or not passwords):
            return Verdict.TWO_FACTOR

    now, asked = urlsplit(page.url), urlsplit(requested_url)
    if now.hostname != asked.hostname and _IDP_HOSTS.search(now.hostname or ""):
        return Verdict.LOGIN
    on_login_path = bool(_LOGIN_PATH.search(now.path))
    if on_login_path and size < 1500 and any(_IDP_HOSTS.search(urlsplit(f.attrib.get("src", "")).hostname or "") for f in dom.css("iframe")):
        return Verdict.LOGIN  # the sign-in form is in a frame, as on App Store Connect
    if passwords and (on_login_path or size < 1500):
        return Verdict.LOGIN
    if fields and on_login_path and not _LOGIN_PATH.search(asked.path):
        return Verdict.LOGIN  # email-first sign-in reached through a redirect

    if size < 600 and dom.css(_CAPTCHA_SELECTOR):
        return Verdict.CHALLENGE

    if page.tier is Tier.HTTP and size < 250 and page.status < 400:
        noscript = " ".join(str(t) for t in dom.css("noscript ::text").getall())
        inline_script = sum(len(str(t)) for t in dom.css("script:not([src])::text").getall())
        if (
            dom.css(_APP_ROOTS)
            or "javascript" in noscript.lower()
            or (size < 40 and dom.css("script"))
            or inline_script > max(1500, size * 10)  # the content is still data inside a script
        ):
            return Verdict.JS_SHELL
    return Verdict.OK
