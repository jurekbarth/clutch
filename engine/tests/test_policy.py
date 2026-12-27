from __future__ import annotations

import pytest

from clutch_engine.policy import Level, Target, judge

LOOK, CHANGE, HANDOVER = Level.LOOK, Level.CHANGE, Level.HANDOVER


def button(name: str, **info) -> Target:
    return Target("button", name, {"tag": "button", "text": name, **info})


def link(name: str, href: str = "https://site.com/x") -> Target:
    return Target("link", name, {"tag": "a", "text": name, "href": href})


@pytest.mark.parametrize(
    "name",
    ["Show more", "Load more reviews", "Next", "Next page", "3", "Close", "×", "Filter", "Sort by price", "Clear all filters", "Edit",
     "Mehr anzeigen", "Alle anzeigen", "Zurück", "Schließen", "Filter zurücksetzen", "View details"],
)  # fmt: skip
def test_looking_around_is_free(name) -> None:
    assert judge("click", button(name)) is LOOK


@pytest.mark.parametrize("name", ["Save", "Add", "Create", "Add to Basket", "Speichern", "Upload", "Continue", "Mystery", "", "Generate"])
def test_changes_and_unclear_buttons_need_approval(name) -> None:
    assert judge("click", button(name)) is CHANGE


@pytest.mark.parametrize(
    "name",
    ["Buy now", "Place your order", "Pay £10", "Proceed to checkout", "Send", "Submit", "Submit for Review", "Add for Review", "Release this version",
     "Publish", "Delete", "Remove from Sale", "Expire Build", "Reply", "Invite", "Confirm", "I agree", "Accept", "Cancel subscription", "Reject",
     "Transfer App", "Show and delete", "Jetzt kaufen", "Zahlungspflichtig bestellen", "Löschen", "Absenden", "Veröffentlichen", "Bestätigen",
     "Kündigen", "Acheter", "Eliminar", "Kopen"],
)  # fmt: skip
def test_serious_buttons_are_left_to_the_user(name) -> None:
    assert judge("click", button(name)) is HANDOVER


def test_every_label_counts() -> None:
    """A harmless accessible name does not hide what the button shows, and the other way round."""
    assert judge("click", Target("button", "Show more", {"tag": "button", "text": "Buy now"})) is HANDOVER
    assert judge("click", Target("generic", "", {"tag": "button", "text": "Close Delete account"})) is HANDOVER


def test_dialogs() -> None:
    assert judge("click", button("OK", dialog="Delete this app? OK Cancel")) is HANDOVER
    assert judge("click", button("Yes", dialog="Use dark mode?")) is CHANGE
    assert judge("click", button("Cancel", dialog="Delete this app?")) is LOOK
    assert judge("click", button("Cancel")) is HANDOVER  # may cancel an order


def test_cookie_banners() -> None:
    for name in ("Accept all", "Reject all", "Only necessary cookies", "Alle akzeptieren", "Alle ablehnen"):
        assert judge("click", button(name, dialog="We value your privacy and use cookies")) is LOOK
    assert judge("click", button("Accept all", near="We use cookies. Accept all Settings")) is LOOK
    assert judge("click", button("Accept", dialog="New license agreement")) is HANDOVER


def test_links() -> None:
    assert judge("click", link("Orders")) is LOOK
    assert judge("click", link("How to delete an app")) is LOOK
    assert judge("click", link("Delete app")) is HANDOVER
    assert judge("click", link("Continue", "https://site.com/item/5/delete")) is HANDOVER
    assert judge("click", link("Bye", "https://site.com/logout")) is HANDOVER
    assert judge("click", link("Go", "javascript:void(0)")) is CHANGE


def test_wizards_send_data() -> None:
    post = {"method": "post", "submit": "Next", "search": False}
    assert judge("click", button("Next", type="submit", form=post)) is CHANGE
    assert judge("click", button("Next", type="button", form=post)) is LOOK


def test_fields() -> None:
    plain = Target("textbox", "Name", {"tag": "input", "type": "text", "form": {"method": "post", "submit": "Save"}})
    assert judge("fill", plain, "x") is CHANGE and judge("press", plain, "Enter") is CHANGE
    contact = Target("textbox", "Message", {"tag": "input", "form": {"method": "", "submit": "Send message"}})
    assert judge("press", contact, "Enter") is HANDOVER
    search = Target("searchbox", "Search", {"tag": "input", "type": "search"})
    assert judge("fill", search, "x") is LOOK and judge("press", search, "Enter") is LOOK
    facet = Target("checkbox", "Under £20", {"tag": "input", "type": "checkbox", "inFilter": True})
    assert judge("check", facet) is LOOK
    assert judge("check", Target("checkbox", "Newsletter", {"tag": "input", "type": "checkbox"})) is CHANGE


@pytest.mark.parametrize(
    "target",
    [Target("textbox", "Password", {"tag": "input", "type": "password"}), Target("textbox", "Code", {"tag": "input", "field": "otp one-time-code"}),
     Target("textbox", "Card number", {"tag": "input", "field": "cc-number"}), Target("textbox", "Kartennummer", {"tag": "input"}),
     Target("textbox", "", {"tag": "input", "label": "Security code"})],
)  # fmt: skip
def test_secrets_are_typed_by_the_user(target) -> None:
    assert judge("fill", target, "x") is HANDOVER


def test_ordinary_fields_are_not_mistaken_for_secrets() -> None:
    for name in ("Company", "Shipping address", "Opinion", "Discard reason"):
        assert not Target("textbox", name, {"tag": "input"}).is_sensitive_field
    assert not button("Forgot password?").is_sensitive_field


def test_steps_without_an_element() -> None:
    assert judge("press", None, "Escape") is LOOK and judge("press", None, "Enter") is CHANGE
    assert judge("hand_over", None, "x") is HANDOVER
    assert all(judge(a, None) is LOOK for a in ("scroll", "wait_for", "back", "goto"))
