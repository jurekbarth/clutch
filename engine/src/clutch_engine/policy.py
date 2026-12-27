"""Decides what a step on a page may do without the user.

LOOK     runs by itself: opening menus and tabs, paging, filters, search, ordinary links.
CHANGE   needs the user's approval: typing, choosing, saving, and anything that is unclear.
HANDOVER is done by the user in a visible window: buying, sending, publishing, deleting, passwords.

The rules look at the element, never at what the AI says about it. They read labels, so a site that
names its "Buy" button "Show more" could fool them. The realistic danger is an AI that was talked
into pressing an honestly labelled button, and that is what they stop.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any
from urllib.parse import urlsplit


class Level(IntEnum):
    LOOK = 1
    CHANGE = 2
    HANDOVER = 3


# Runs on the element a step points at. Climbs out of shadow roots, and describes the control
# around the element too, because a click on the text inside a button presses the button.
DESCRIBE_JS = """(el) => {
  const up = (e, sel) => { while (e) { const hit = e.closest?.(sel); if (hit) return hit; e = e.getRootNode?.().host } return null };
  const words = (e, n = 300) => e ? [e.getAttribute('aria-label'), e.title, e.tagName === 'INPUT' && /^(submit|button|reset|image)$/.test(e.type) ? (e.value || e.alt || e.type) : '', e.innerText]
    .filter(Boolean).join(' ').replace(/\\s+/g, ' ').trim().slice(0, n) : '';
  const control = up(el, 'button, a[href], summary, input, select, textarea, [role=button], [role=link], [role=tab], [role=menuitem], [role=option], [role=switch], [role=checkbox], [role=radio], [contenteditable=true]') || el;
  const form = control.form || up(control, 'form');
  const dialog = up(control, 'dialog, [role=dialog], [role=alertdialog], [aria-modal=true]');
  const submit = form && [...form.elements].find(e => (e.tagName === 'BUTTON' && (e.type === 'submit')) || (e.tagName === 'INPUT' && /^(submit|image)$/.test(e.type)));
  const filter = up(control, '[role=search], [class*=filter i], [id*=filter i], [aria-label*=filter i], [class*=facet i], [class*=refine i], [class*=sort i], [id*=sort i], [aria-label*=sort i]');
  let near = control;
  for (let i = 0; i < 4 && near.parentElement && (near.parentElement.innerText || '').length < 600; i++) near = near.parentElement;
  const labels = control.labels ? [...control.labels].map(l => l.innerText).join(' ') : '';
  return {
    tag: control.tagName.toLowerCase(), role: control.getAttribute('role') || '', type: (control.getAttribute('type') || '').toLowerCase(),
    text: [words(el), control === el ? '' : words(control)].filter(Boolean).join(' '), label: labels.replace(/\\s+/g, ' ').trim().slice(0, 200),
    href: control.tagName === 'A' ? control.href : '', field: [control.name, control.id, control.autocomplete, control.placeholder].filter(Boolean).join(' ').slice(0, 200),
    opens: control.hasAttribute('aria-expanded') || control.hasAttribute('aria-haspopup') || control.tagName === 'SUMMARY',
    editable: control.isContentEditable === true, inFilter: !!filter,
    form: form ? { method: (form.getAttribute('method') || '').toLowerCase(), submit: words(submit), search: form.getAttribute('role') === 'search' || !!form.querySelector('input[type=search]') } : null,
    dialog: words(dialog, 600), near: words(near, 600),
  };
}"""

SENSITIVE_FIELDS = (
    'input[type=password], input[autocomplete="one-time-code"], input[autocomplete^="cc-"], input[autocomplete*=" cc-"],'
    ' input[autocomplete="current-password"], input[autocomplete="new-password"]'
)
_SENSITIVE_FIELD = re.compile(
    r"password|passwort|passcode|one-time-code|\b(otp|totp|mfa|2fa|cvv|cvc|csc|pin|iban)\b|\bcc-|card.?(number|no)|kartennummer"
    r"|security.?code|verification.?code|social.?security|\bssn\b",
    re.IGNORECASE,
)

# English and German in full, plus the most common words in French, Spanish, Italian and Dutch.
_SERIOUS = (
    r"buy|pay|purchase|(place|submit|complete|confirm) (your |the |my )?order|order now|check ?out|book now|reserve|bid|donate|subscribe"
    r"|send|submit|publish|post|reply|share|tweet|release|distribute|promote|launch|go live|deploy"
    r"|delete|remove|erase|destroy|discard|archive|expire|revoke|reject|decline|withdraw|terminate|deactivate|disable|close account"
    r"|cancel .+|transfer|sign (the|this|contract|agreement)|agree|accept|approve|authori[sz]e|confirm|grant|invite|unsubscribe|merge|reset"
    r"|add for review|start (a )?(free )?trial"
    r"|kaufen|bezahlen|zahlen|zahlungspflichtig.*|(jetzt |kostenpflichtig )?bestellen|zur kasse|buchen|reservieren|spenden|abonnieren"
    r"|senden|absenden|abschicken|einreichen|veröffentlichen|posten|antworten|teilen|freigeben|löschen|entfernen|verwerfen|archivieren"
    r"|kündigen|stornieren|widerrufen|ablehnen|deaktivieren|übertragen|überweisen|zustimmen|akzeptieren|genehmigen|bestätigen|einladen|zurücksetzen"
    r"|acheter|payer|commander|envoyer|publier|supprimer|confirmer|accepter|comprar|pagar|enviar|publicar|eliminar|borrar|confirmar|aceptar"
    r"|acquista|paga|ordina|invia|pubblica|elimina|conferma|accetta|kopen|betalen|bestellen|verzenden|verstuur|verwijderen|bevestigen"
)
_SERIOUS_ANYWHERE = re.compile(rf"\b({_SERIOUS})\b", re.IGNORECASE)
_SERIOUS_START = re.compile(rf"^\W*({_SERIOUS})\b", re.IGNORECASE)
_SERIOUS_URL = re.compile(r"(delete|remove|unsubscribe|cancel|confirm|revoke|purchase|checkout/buy|log-?out|sign-?out)\b", re.IGNORECASE)
_VAGUE = re.compile(r"^\W*(ok(ay)?|yes|ja|continue|weiter|proceed|fortfahren|got it|done|fertig|i understand|oui|sí|sì)\W*$", re.IGNORECASE)

_HARMLESS = re.compile(
    r"^\W*("
    r"((show|see|view|load|read|display) .*|(show|see|view|load|read)|more|less|details?|expand|collapse|close|dismiss|not now|back|previous|prev|next( page)?"
    r"|filters?|sort( by)?.*|search|find|refresh|reload|menu|open menu|options|edit|(clear|remove|reset|apply|delete) (all )?(the )?filters?|page \d+|\d+|[‹›«»<>×✕]|zoom.*)"
    r"|((mehr|weniger|alle|alles) ?(anzeigen|laden|ansehen|lesen)?|(anzeigen|ansehen|laden)|details|aufklappen|zuklappen|einklappen|ausklappen|schließen"
    r"|zurück|vorherige( seite)?|nächste( seite)?|filtern?|sortieren.*|suchen?|aktualisieren|menü|bearbeiten|filter (löschen|zurücksetzen|anwenden)|seite \d+)"
    r")\W*$",
    re.IGNORECASE,
)
_COOKIES = re.compile(r"cookie|consent|einwilligung|datenschutz|tracking", re.IGNORECASE)
_COOKIE_CHOICE = re.compile(
    r"^\W*((accept|reject|decline|allow|refuse|deny|agree)( to)?( all| only)?( necessary| essential| optional)?( cookies?)?( & close| and close)?"
    r"|(only|use) (necessary|essential)( cookies)?|continue without accepting"
    r"|(alle )?(cookies )?(akzeptieren|ablehnen|zulassen)|alle (akzeptieren|ablehnen)|nur (notwendige|erforderliche|essenzielle).*|zustimmen|einverstanden)\W*$",
    re.IGNORECASE,
)

TYPING = {"fill"}
CHOOSING = {"select", "check", "uncheck"}
PASSIVE = {"hover", "scroll", "wait_for", "back", "goto"}
PASSIVE_KEYS = {"Escape", "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "PageUp", "PageDown", "Home", "End"}
PRESSING_KEYS = {"Enter", "Space"}


@dataclass
class Target:
    """The element behind a snapshot ref."""

    role: str = ""
    name: str = ""  # accessible name, as in the snapshot
    info: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        """Every label the control has. A dangerous word in any of them counts."""
        parts = dict.fromkeys(p for p in (self.name, self.info.get("text", ""), self.info.get("label", "")) if p)
        return " ".join(parts)

    @property
    def shown_name(self) -> str:
        return (self.name or self.info.get("label") or self.info.get("text") or self.info.get("field") or self.role or "element")[:120]

    @property
    def is_sensitive_field(self) -> bool:
        info = self.info
        if info.get("type") == "password":
            return True
        is_field = info.get("tag") in ("input", "textarea") or info.get("editable") or self.role == "textbox"
        return bool(is_field and _SENSITIVE_FIELD.search(f"{info.get('field', '')} {self.name} {info.get('label', '')}"))


def judge(action: str, target: Target | None, value: str | None = None) -> Level:
    if action == "hand_over":
        return Level.HANDOVER
    if action in PASSIVE or (action == "press" and value in PASSIVE_KEYS):
        return Level.LOOK
    if target is None:
        return Level.CHANGE
    if target.is_sensitive_field:
        return Level.HANDOVER
    if action in TYPING or action in CHOOSING:
        return Level.LOOK if _is_lookup(target) else Level.CHANGE
    if action == "press" and _is_text_field(target):
        return _judge_submit(target)
    return _judge_click(target)


def _is_text_field(target: Target) -> bool:
    if target.info.get("tag") == "input":
        return target.info.get("type") not in ("submit", "button", "reset", "image", "checkbox", "radio")
    return target.info.get("tag") == "textarea" or bool(target.info.get("editable"))


def _is_lookup(target: Target) -> bool:
    """A search box, or a filter or sort control."""
    info = target.info
    form = info.get("form") or {}
    if target.role == "searchbox" or info.get("type") == "search" or form.get("search") or form.get("method") == "get":
        return True
    return bool(info.get("inFilter")) and form.get("method") != "post"


def _judge_submit(target: Target) -> Level:
    """Enter in a text field presses the form's button."""
    if _is_lookup(target):
        return Level.LOOK
    submit = (target.info.get("form") or {}).get("submit", "")
    return Level.HANDOVER if _SERIOUS_ANYWHERE.search(submit) else Level.CHANGE


def _is_harmless(label: str) -> bool:
    """"Show all" is harmless, "Show and delete" is not. "Clear filters" may say clear or delete."""
    return bool(_HARMLESS.match(label)) and (not _SERIOUS_ANYWHERE.search(label) or bool(re.search("filter", label, re.IGNORECASE)))


def _judge_click(target: Target) -> Level:
    info, text = target.info, target.text
    dialog = info.get("dialog", "")
    labels = [label for label in (target.name, info.get("text", "")) if label]

    if labels and all(_is_harmless(label) for label in labels):
        form = info.get("form") or {}
        # "Next" in a wizard sends what was entered so far.
        sends = form.get("method") == "post" and info.get("type") != "button" and info.get("tag") != "a"
        return Level.CHANGE if sends else Level.LOOK
    if labels and all(_COOKIE_CHOICE.match(label) for label in labels) and _COOKIES.search(f"{text} {dialog} {info.get('near', '')}"):
        return Level.LOOK
    if re.fullmatch(r"\W*(cancel|abbrechen|annuler|cancelar|annulla|annuleren)\W*", target.name or info.get("text", ""), re.IGNORECASE):
        return Level.LOOK if dialog or info.get("form") else Level.HANDOVER

    href = info.get("href", "")
    if info.get("tag") == "a" and href.startswith(("http://", "https://")):
        # Links are named after what they lead to ("Orders", "Delete an app: help"), so only a
        # leading verb counts.
        parts = urlsplit(href)
        if _SERIOUS_START.search(target.name or text) or _SERIOUS_URL.search(f"{parts.path}?{parts.query}"):
            return Level.HANDOVER
        return Level.LOOK

    if _SERIOUS_ANYWHERE.search(text):
        return Level.HANDOVER
    if dialog and _VAGUE.match(target.name or info.get("text", "")) and _SERIOUS_ANYWHERE.search(dialog):
        return Level.HANDOVER  # "OK" under "Delete this app?"
    if "tab" in (target.role, info.get("role")) or info.get("opens"):
        return Level.LOOK
    if _is_lookup(target):
        return Level.LOOK
    return Level.CHANGE
