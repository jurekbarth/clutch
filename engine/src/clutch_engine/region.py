"""View a site as a visitor from another country.

A region sets the language, time zone and reported location. Many shops ignore all three and go by
the IP address, which stays the user's own. For Amazon, Clutch therefore also uses the site's own
currency setting and "Deliver to" box. Elsewhere the user can pick the country once in a steering
window. Regional sessions are stored apart, so the user's own view of a site never changes.
"""

from __future__ import annotations

import logging
import re
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .errors import ClutchError
from .page import Page

log = logging.getLogger("clutch.region")


@dataclass(frozen=True)
class Country:
    name: str
    language: str
    timezone: str
    latitude: float
    longitude: float
    postcode: str  # of a central public place. Empty if Amazon does not ask for one there
    amazon: str | None = None
    currency: str = "EUR"


COUNTRIES = {
    "AT": Country("Austria", "de-AT", "Europe/Vienna", 48.2082, 16.3738, "1010"),
    "AU": Country("Australia", "en-AU", "Australia/Sydney", -33.8688, 151.2093, "2000", "amazon.com.au", "AUD"),
    "BE": Country("Belgium", "nl-BE", "Europe/Brussels", 50.8503, 4.3517, "", "amazon.com.be"),
    "CA": Country("Canada", "en-CA", "America/Toronto", 43.6532, -79.3832, "M5H 2N2", "amazon.ca", "CAD"),
    "CH": Country("Switzerland", "de-CH", "Europe/Zurich", 47.3769, 8.5417, "8001", None, "CHF"),
    "CZ": Country("Czechia", "cs-CZ", "Europe/Prague", 50.0755, 14.4378, "110 00", None, "CZK"),
    "DE": Country("Germany", "de-DE", "Europe/Berlin", 52.5200, 13.4050, "10117", "amazon.de"),
    "DK": Country("Denmark", "da-DK", "Europe/Copenhagen", 55.6761, 12.5683, "1550", None, "DKK"),
    "ES": Country("Spain", "es-ES", "Europe/Madrid", 40.4168, -3.7038, "28013", "amazon.es"),
    "FI": Country("Finland", "fi-FI", "Europe/Helsinki", 60.1699, 24.9384, "00100"),
    "FR": Country("France", "fr-FR", "Europe/Paris", 48.8566, 2.3522, "75001", "amazon.fr"),
    "GB": Country("United Kingdom", "en-GB", "Europe/London", 51.5074, -0.1278, "SW1A 1AA", "amazon.co.uk", "GBP"),
    "IE": Country("Ireland", "en-IE", "Europe/Dublin", 53.3498, -6.2603, "D02 AF30", "amazon.ie"),
    "IT": Country("Italy", "it-IT", "Europe/Rome", 41.9028, 12.4964, "00186", "amazon.it"),
    "JP": Country("Japan", "ja-JP", "Asia/Tokyo", 35.6762, 139.6503, "100-0001", "amazon.co.jp", "JPY"),
    "NL": Country("Netherlands", "nl-NL", "Europe/Amsterdam", 52.3676, 4.9041, "", "amazon.nl"),
    "NO": Country("Norway", "nb-NO", "Europe/Oslo", 59.9139, 10.7522, "0151", None, "NOK"),
    "PL": Country("Poland", "pl-PL", "Europe/Warsaw", 52.2297, 21.0122, "00-001", "amazon.pl", "PLN"),
    "PT": Country("Portugal", "pt-PT", "Europe/Lisbon", 38.7223, -9.1393, "1100-148"),
    "SE": Country("Sweden", "sv-SE", "Europe/Stockholm", 59.3293, 18.0686, "111 29", "amazon.se", "SEK"),
    "US": Country("United States", "en-US", "America/New_York", 40.7128, -74.0060, "10001", "amazon.com", "USD"),
}
_ALIASES = {"UK": "GB"}


@dataclass(frozen=True)
class Region:
    code: str | None
    country: Country | None
    language: str

    @classmethod
    def parse(cls, country: str | None, language: str | None) -> Region | None:
        if not country and not language:
            return None
        code = _ALIASES.get((country or "").strip().upper(), (country or "").strip().upper()) or None
        if code and code not in COUNTRIES:
            raise ClutchError(f"Unknown country {country!r}. Supported: {', '.join(COUNTRIES)}.", "UNKNOWN_COUNTRY")
        if language and not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?", language):
            raise ClutchError('language must look like "en" or "fr-CA".', "INVALID_LANGUAGE")
        found = COUNTRIES[code] if code else None
        return cls(code, found, language or (found.language if found else ""))

    @property
    def profile(self) -> str:
        """Keeps this view's session apart from the user's own: `gb`, `gb_fr` or `_fr`."""
        custom = not self.country or self.language != self.country.language
        return (self.code or "").lower() + (f"_{self.language.lower()}" if custom else "")

    @property
    def label(self) -> str:
        return f"{self.country.name}, {self.language}" if self.country else self.language

    @property
    def accept_language(self) -> str:
        base = self.language.split("-")[0]
        parts = [self.language] + ([base] if base != self.language else []) + (["en"] if base != "en" else [])
        return ",".join(part if i == 0 else f"{part};q={1 - i / 10:.1f}" for i, part in enumerate(parts))

    def session_options(self) -> dict[str, Any]:
        """For the browser session's constructor."""
        return {"locale": self.language, **({"timezone_id": self.country.timezone} if self.country else {})}

    def context_options(self) -> dict[str, Any]:
        """The location a page gets if it asks for one."""
        if not self.country:
            return {}
        return {
            "geolocation": {"latitude": self.country.latitude, "longitude": self.country.longitude},
            "permissions": ["geolocation"],
        }

    # --- Amazon ---

    def _on_amazon(self, url: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        home = self.country.amazon if self.country else None
        return bool(home) and (host == home or host.endswith(f".{home}"))

    def initial_cookies(self, url: str) -> list[dict[str, Any]]:
        if not self._on_amazon(url):
            return []
        assert self.country and self.country.amazon
        cookie = {"domain": f".{self.country.amazon}", "path": "/", "expires": -1, "httpOnly": False, "secure": True, "sameSite": "Lax"}
        return [{**cookie, "name": "i18n-prefs", "value": self.country.currency}]

    def is_unlocalized(self, page: Page) -> bool:
        """True if an Amazon page still shows a delivery address outside the chosen place."""
        if not self._on_amazon(page.url) or not page.is_html:
            return False
        assert self.country
        if not self.country.postcode:
            return False
        shown = " ".join(str(t) for t in page.dom.css("#glow-ingress-line2::text").getall())
        # Pages without the "Deliver to" box, such as help pages, have nothing to localize.
        # Ireland shows only the first part of the postcode.
        wanted = _squash(re.split(r"[ -]", self.country.postcode)[0])
        return bool(shown.strip()) and wanted not in _squash(shown)

    @staticmethod
    async def _open_dialog(page: Any, box: Any) -> None:
        """Amazon ignores clicks until its scripts are ready, and a cookie banner may cover the link."""
        link = page.locator("#nav-global-location-popover-link").first
        for attempt in range(4):
            with suppress(Exception):
                await link.click(timeout=1500)
            if attempt:
                with suppress(Exception):
                    await link.dispatch_event("click", timeout=1000)
            with suppress(Exception):
                await box.wait_for(timeout=2500)
                return
        raise TimeoutError

    async def localize(self, page: Any) -> bool:
        """Enter the postcode in Amazon's "Deliver to" box, as a visitor would."""
        assert self.country
        single, first, with_city = "#GLUXZipUpdateInput", "#GLUXZipUpdateInput_0", "#GLUXPostalCodeWithCity_PostalCodeInput"
        try:
            box = page.locator(f"{single}, {first}, {with_city}").filter(visible=True).first
            await self._open_dialog(page, box)
            apply = page.locator("#GLUXZipUpdate input")
            kind = await box.get_attribute("id")
            if f"#{kind}" == with_city:  # Australia: the postcode fills a list of places
                await box.press_sequentially(self.country.postcode, delay=50)
                places = page.locator("#GLUXPostalCodeWithCity_DropdownList")
                await places.locator("option:nth-child(2)").wait_for(state="attached", timeout=8000)
                await places.select_option(index=1, force=True)
                apply = page.locator("#GLUXPostalCodeWithCityApplyButton input")
            elif f"#{kind}" == first:  # two boxes, for example in Canada and Japan
                for index, part in enumerate(re.split(r"[ -]", self.country.postcode)):
                    await page.locator(f"#GLUXZipUpdateInput_{index}").filter(visible=True).first.fill(part)
            else:
                await box.fill(self.country.postcode)
            for attempt in range(3):
                try:
                    async with page.expect_response(lambda r: "address-change" in r.url, timeout=4000):
                        await apply.first.click(timeout=2000)
                    break
                except Exception:
                    if attempt == 2:
                        raise
            await page.wait_for_timeout(500)
            return True
        except Exception as error:
            log.info("Could not set the delivery place on %s: %s", self.country.amazon, str(error).splitlines()[0][:80] if str(error) else type(error).__name__)
            return False


def _squash(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())
