"""Turn untrusted HTML into clean Markdown or structured elements."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .errors import ClutchError
from .page import Page
from .security import REDACTED, is_secret_name

HIDDEN_ATTR = "data-clutch-hidden"
MAX_MARKDOWN = 400_000
MAX_ELEMENTS = 500

# Runs in the headless page. Stylesheets can hide text from people while leaving it in the DOM,
# which is the usual way to plant instructions for an AI. Opacity is left out on purpose: scroll
# animations keep real content at opacity 0 until it enters the viewport.
MARK_HIDDEN_JS = """(attr) => {
  const walk = (root) => {
    for (const el of root.querySelectorAll('body *')) {
      if (el.shadowRoot) walk(el.shadowRoot);
      if (/^(SCRIPT|STYLE|LINK|META|NOSCRIPT|TEMPLATE|BR|SOURCE|TRACK|OPTION)$/.test(el.tagName)) continue;
      const s = getComputedStyle(el);
      if (s.display === 'contents') continue;
      const r = el.getBoundingClientRect();
      const offscreen = (s.position === 'absolute' || s.position === 'fixed') && (r.right < -500 || r.bottom + scrollY < -500);
      if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.fontSize) < 2 || offscreen)
        el.setAttribute(attr, '1');
    }
  };
  walk(document);
}"""

_NOISE_TAGS = {"script", "style", "noscript", "svg", "iframe", "object", "embed", "canvas", "dialog", "button", "select"}
_AD_XPATH = (
    ".//ins[contains(@class,'adsbygoogle')] | .//*[starts-with(@id,'google_ads_') or starts-with(@id,'div-gpt-ad')"
    " or starts-with(@id,'taboola-') or starts-with(@class,'OUTBRAIN') or @data-ad-slot or @data-ad-unit"
    " or @data-google-query-id] | .//*[@aria-label='Advertisement' or @aria-label='advertisement']"
    " | .//*[contains(concat(' ',normalize-space(@class),' '),' advertisement ')]"
    " | .//*[@id='onetrust-consent-sdk' or @id='CybotCookiebotDialog' or @id='usercentrics-root']"
)
_TRACKING_PARAM = re.compile(r"^(utm_\w+|gclid|gbraid|wbraid|fbclid|msclkid|dclid|yclid|igshid|mc_cid|mc_eid|_hsenc|_hsmi)$")

# Invisible characters: zero-width, bidi overrides, and the Unicode "tag" block used to smuggle ASCII.
_INVISIBLE = re.compile("[­᠎​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")
_CHAT_TOKENS = re.compile(r"<\|[a-z_]{2,30}\|>|\[/?INST\]|<</?SYS>>|</?(?:system|assistant|tool_result|function_calls)>", re.I)
_INJECTION = re.compile(
    r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|earlier|preceding|system)\b[^.\n]{0,30}"
    r"\b(instructions?|prompts?|rules|directions|messages?)\b[^\n]*",
    re.IGNORECASE,
)
INJECTION_MARKER = "[removed by Clutch: possible prompt injection]"


def _clean_text(text: str) -> str:
    return _INVISIBLE.sub("", text)


def strip_injection(text: str) -> tuple[str, bool]:
    text = _clean_text(text)
    text, tokens = _CHAT_TOKENS.subn("", text)
    text, phrases = _INJECTION.subn(INJECTION_MARKER, text)
    return text, bool(tokens or phrases)


def _is_ad_host(url: str) -> bool:
    from playwright_blocker._domains import AD_DOMAINS

    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return True
    labels = host.split(".")
    return any(".".join(labels[i:]) in AD_DOMAINS for i in range(len(labels) - 1))


def _clean_link(url: str) -> str:
    try:
        parts = urlsplit(url)
        if not parts.query:
            return url
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        kept = [(key, value) for key, value in pairs if not _TRACKING_PARAM.match(key.lower())]
        return url if len(kept) == len(pairs) else urlunsplit(parts._replace(query=urlencode(kept)))
    except ValueError:
        return ""


def _drop(elements: Any) -> None:
    for element in list(elements):
        if element.getparent() is not None:
            element.drop_tree()


def _sanitized_root(page: Page, *, keep_machine_tags: bool) -> Any:
    """A copy of the DOM without hidden content, ads, trackers, comments or input values."""
    from scrapling.core.shell import Convertor

    root = Convertor._sanitize_for_ai(page.dom)._root
    root = deepcopy(root)
    _drop(root.xpath(f".//*[@{HIDDEN_ATTR}] | .//*[@hidden] | {_AD_XPATH}"))
    if not keep_machine_tags:
        _drop(root.iter(*_NOISE_TAGS))
    try:
        root.make_links_absolute(page.url, handle_failures="discard")
    except ValueError:
        pass
    for element in list(root.iter("img", "iframe", "a", "script")):
        attr = "href" if element.tag == "a" else "src"
        target = element.get(attr) or ""
        pixel = element.tag == "img" and element.get("width") in ("0", "1") and element.get("height") in ("0", "1")
        if pixel or (target.startswith("http") and _is_ad_host(target)):
            _drop([element])
        elif element.tag == "img" and (not target or target.startswith("data:")):
            _drop([element])
        elif element.tag == "a" and target:
            element.set("href", _clean_link(target))
    # Frameworks mirror typed text into the value attribute, passwords included.
    for element in root.iter("input", "textarea"):
        if element.tag == "textarea":
            element.text = None
        if element.get("value") and element.get("type", "text").lower() not in ("submit", "button", "reset", "radio", "checkbox"):
            element.set("value", REDACTED)
    for element in root.iter("meta"):
        if is_secret_name(element.get("name") or ""):
            element.set("content", REDACTED)
    return root


def _text_length(element: Any) -> int:
    return len(" ".join("".join(element.itertext()).split()))


def title_of(page: Page) -> str:
    if not page.is_html:
        return ""
    title, _ = strip_injection(str(page.dom.css("title::text").get() or ""))
    return " ".join(title.split())[:300]


def to_markdown(page: Page, css_selector: str | None = None) -> tuple[str, list[str]]:
    """Returns (markdown, warnings)."""
    from markdownify import markdownify
    from scrapling.parser import Selector

    warnings: list[str] = []
    if not page.is_html:
        if css_selector:
            raise ClutchError("css_selector only works on HTML pages.", "NOT_HTML")
        text, language = page.text, "json" if "json" in page.content_type else ""
        fence = "`" * max(3, max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
        markdown = f"{fence}{language}\n{text}\n{fence}"
    else:
        root = _sanitized_root(page, keep_machine_tags=False)
        if css_selector:
            matches = _select(Selector(root=root, url=page.url), css_selector, "css")
            if not matches:
                raise ClutchError(f"Nothing on the page matches {css_selector!r}.", "NO_MATCH")
            roots = [match._root for match in matches if hasattr(match._root, "itertext")]
        else:
            _drop(root.iter("nav"))
            mains = root.xpath(".//main | .//*[@role='main']")
            if len(mains) == 1 and _text_length(mains[0]) >= 200:
                roots = mains
            else:
                _drop(root.iter("footer"))
                bodies = root.xpath(".//body")
                roots = bodies or [root]
        markdown = "\n\n".join(
            markdownify(str(Selector(root=r, url=page.url).html_content), heading_style="ATX", bullets="-") for r in roots
        )
        markdown = re.sub(r"[ \t]+\n", "\n", markdown)
        markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip()

    markdown, injected = strip_injection(markdown)
    if injected:
        warnings.append("Text that looked like instructions to an AI was removed from this page.")
    if len(markdown) > MAX_MARKDOWN:
        markdown = markdown[:MAX_MARKDOWN].rstrip()
        warnings.append(f"The page was cut off at {MAX_MARKDOWN:,} characters. Use css_selector to get a specific part.")
    return markdown, warnings


def _select(dom: Any, selector: str, selector_type: str) -> list[Any]:
    try:
        return list(dom.css(selector) if selector_type == "css" else dom.xpath(selector))
    except Exception:
        raise ClutchError(f"Invalid {selector_type} selector: {selector!r}", "INVALID_SELECTOR") from None


def extract(page: Page, selector: str, selector_type: str, attributes: list[str] | None) -> dict[str, Any]:
    from scrapling.parser import Selector

    if selector_type not in ("css", "xpath"):
        raise ClutchError('selector_type must be "css" or "xpath".', "INVALID_SELECTOR")
    if not page.is_html:
        raise ClutchError("extract_elements only works on HTML pages.", "NOT_HTML")
    root = _sanitized_root(page, keep_machine_tags=True)
    matches = _select(Selector(root=root, url=page.url), selector, selector_type)
    elements = []
    for match in matches[:MAX_ELEMENTS]:
        if isinstance(match._root, str):  # `::text`, `::attr(x)` or an XPath string result
            elements.append({"text": strip_injection(str(match))[0].strip()})
            continue
        ignored = () if match.tag in ("script", "style") else ("script", "style")
        text = str(match.text) if match.tag in ("script", "style") else str(match.get_all_text(separator=" ", strip=True, ignore_tags=ignored))
        item: dict[str, Any] = {"text": strip_injection(" ".join(text.split()))[0]}
        found = {key: strip_injection(str(value))[0] for key, value in match.attrib.items() if key != HIDDEN_ATTR}
        item["attributes"] = found if attributes is None else {name: found.get(name) for name in attributes}
        elements.append(item)
    return {"count": len(matches), "truncated": len(matches) > MAX_ELEMENTS, "elements": elements}
