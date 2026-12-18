"""The service mode's menu and texts (E6, E8): data only, no logic.

The director walks this menu and the WLAN submenu below it; the app names
an action's outcome by its entry's label. The hotspot entry says what Ja
does: to the hotspot or to a known WLAN, as the WLAN is now. It says
"wechseln", not "einschalten": the one replaces the other. The menu label
must fit a row on a portrait screen; the question says the rest.
"""

import enum
from dataclasses import dataclass

from zeitmaschine.core.events import Button
from zeitmaschine.player.view import LegendItem, ServicePage

# The key test closes after this long without a press (E6).
KEY_TEST_IDLE = 5.0
# How many of the last key names the key test keeps.
KEY_TEST_SHOWN = 5


class ServiceAction(enum.Enum):
    """What the service mode asks of the app (E6, E7, E8)."""

    AIM_START = enum.auto()
    AIM_STOP = enum.auto()
    HOTSPOT_ON = enum.auto()
    HOTSPOT_OFF = enum.auto()
    NEW_PASSWORD = enum.auto()
    NEW_LIVE_SCENE = enum.auto()
    UPDATE = enum.auto()
    REBOOT = enum.auto()
    SHUTDOWN = enum.auto()
    DESKTOP = enum.auto()


@dataclass(frozen=True)
class Entry:
    """A menu entry: a page it opens, an action it asks question for, the
    WLAN submenu it opens (submenu), or, with none of these, the way back
    from that submenu."""

    label: str
    page: ServicePage | None = None
    action: ServiceAction | None = None
    question: str = ""
    submenu: bool = False


HOTSPOT_ON = Entry(
    "Zum Hotspot wechseln",
    action=ServiceAction.HOTSPOT_ON,
    question=(
        "Wirklich zum Hotspot wechseln?\n"
        "Die Verbindung zum WLAN wird getrennt, die Zeitmaschine macht ihr "
        "eigenes WLAN auf. Das bleibt auch nach einem Neustart so."
    ),
)
HOTSPOT_OFF = Entry(
    "Zum bekannten WLAN wechseln",
    action=ServiceAction.HOTSPOT_OFF,
    question=(
        "Wirklich zum bekannten WLAN wechseln?\n"
        "Der Hotspot geht aus, verbundene Handys verlieren die Verbindung. "
        "Die Zeitmaschine verbindet sich mit einem bekannten WLAN in "
        "Reichweite."
    ),
)
NEW_PASSWORD = Entry(
    "Hotspot-WLAN-Passwort neu",
    action=ServiceAction.NEW_PASSWORD,
    question="Wirklich neues Hotspot-WLAN-Passwort?",
)
# The WLAN submenu's title: the label of the main menu's entry for it.
WLAN_TITLE = "WLAN & Weboberfläche"
# The texts of the service mode (E6, E8), the menu in the spec's order.
MENU = (
    Entry("Kamera ausrichten", page=ServicePage.AIM),
    Entry(WLAN_TITLE, submenu=True),
    Entry("Tastentest", page=ServicePage.KEY_TEST),
    Entry(
        "Neue Live-Szene",
        action=ServiceAction.NEW_LIVE_SCENE,
        question="Wirklich neue Live-Szene starten?",
    ),
    Entry(
        "Update",
        action=ServiceAction.UPDATE,
        question=(
            "Wirklich auf den neuesten Stand updaten? Die Aufnahme pausiert"
            " kurz."
        ),
    ),
    Entry(
        "Pi neu starten",
        action=ServiceAction.REBOOT,
        question="Wirklich neu starten?",
    ),
    Entry(
        "Herunterfahren",
        action=ServiceAction.SHUTDOWN,
        question="Wirklich herunterfahren?",
    ),
    Entry(
        "Desktop",
        action=ServiceAction.DESKTOP,
        question="Wirklich zum Desktop wechseln?",
    ),
)
# Where the WLAN submenu goes back to in the main menu.
WLAN_INDEX = next(i for i, e in enumerate(MENU) if e.submenu)
WLAN_PAGE = Entry("Adresse & QR-Codes", page=ServicePage.WLAN)
BACK = Entry("Zurück")
# The label of each action's entry, for its outcome line (E6).
ACTION_LABELS = {
    entry.action: entry.label
    for entry in (*MENU, HOTSPOT_ON, HOTSPOT_OFF, NEW_PASSWORD)
    if entry.action
}


def wlan_menu(hotspot_on: bool) -> tuple[Entry, ...]:
    """The WLAN submenu (E8). Its hotspot entry turns a running hotspot
    off, and otherwise on: also when the WLAN mode is unknown, as on the
    Mac. A new hotspot password is offered only while the hotspot runs;
    with five buttons an entry that does nothing would only confuse."""
    if hotspot_on:
        return (WLAN_PAGE, HOTSPOT_OFF, NEW_PASSWORD, BACK)
    return (WLAN_PAGE, HOTSPOT_ON, BACK)


def same_entry(entries: tuple[Entry, ...], entry: Entry, index: int) -> int:
    """Where entry is in entries, which replaced a menu that had it at
    index: the hotspot entry stays chosen as it turns into its other self;
    for an entry that is gone the one before it, so the new password falls
    back on the hotspot entry, not on Zurück, and a brief misread of the
    hotspot leaves no surprise."""
    twins = {HOTSPOT_ON: HOTSPOT_OFF, HOTSPOT_OFF: HOTSPOT_ON}
    for candidate in (entry, twins.get(entry)):
        if candidate in entries:
            return entries.index(candidate)
    return min(max(index - 1, 0), len(entries) - 1)


# "Abbrechen" comes first and is preselected.
DIALOG_BUTTONS = ("Abbrechen", "Ja")
CANCEL, YES = 0, 1
# The names of spec section 3.
KEY_NAMES = {
    Button.BACK: "◀◀ Zurück",
    Button.PLAY: "▶/❚❚ Play/Pause",
    Button.FORWARD: "▶▶ Vor",
    Button.PREV: "|◀ Vorherige",
    Button.NEXT: "▶| Nächste",
}


# The legend at the bottom of the service screen (E6): what each button
# does now, as the director's _service_press has it.
_ALL = tuple(Button)
MENU_LEGEND = (
    LegendItem((Button.BACK, Button.FORWARD), "Auswahl"),
    LegendItem((Button.PLAY,), "Öffnen"),
    LegendItem((Button.PREV, Button.NEXT), "Schließen"),
)
# In the WLAN submenu |◀ and ▶| go back to the main menu.
SUBMENU_LEGEND = (
    *MENU_LEGEND[:2],
    LegendItem(MENU_LEGEND[2].buttons, "Zurück"),
)
# ◀◀ and ▶▶ only move the highlight; Play does what the chosen button
# says; |◀ and ▶| cancel at once.
DIALOG_LEGEND = (
    LegendItem((Button.BACK, Button.FORWARD), "Wählen"),
    LegendItem((Button.PLAY,), "Bestätigen"),
    LegendItem((Button.PREV, Button.NEXT), "Abbrechen"),
)
# Kamera ausrichten and Adresse & QR-Codes: any button goes back to the
# menu it was opened from.
PAGE_LEGEND = (LegendItem(_ALL, "Zurück"),)
# The key test takes every button; only waiting closes it.
KEY_TEST_LEGEND = (
    LegendItem(_ALL, "Anzeigen"),
    LegendItem((), f"{KEY_TEST_IDLE:g} s nichts drücken: zurück"),
)


def legend(
    page: ServicePage | None, dialog: bool, submenu: bool = False
) -> tuple[LegendItem, ...]:
    """The legend for the menu or the WLAN submenu, a dialog over it, or
    the page in its place."""
    if page is ServicePage.KEY_TEST:
        return KEY_TEST_LEGEND
    if page is not None:
        return PAGE_LEGEND
    if dialog:
        return DIALOG_LEGEND
    return SUBMENU_LEGEND if submenu else MENU_LEGEND
