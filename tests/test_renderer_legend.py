"""The service screen's legend (E6): drawn whole, clear of the menu, the
dialog, the views and the QR codes, on the offscreen driver."""

import math

import pygame
import pytest
from test_renderer import (  # pylint: disable=unused-import
    LONGEST_PAGE,
    MAX_STATUS,
    STATUS,
    fixture_make_renderer,
    fixture_rendered,
)

from zeitmaschine.player.renderer import Renderer
from zeitmaschine.player.service import AimPicture, page_status
from zeitmaschine.player.service_menu import (
    DIALOG_BUTTONS,
    KEY_NAMES,
    MENU,
    WLAN_TITLE,
    legend,
    wlan_menu,
)
from zeitmaschine.player.view import (
    ServiceDialog,
    ServicePage,
    ServiceView,
    View,
)

LEGEND_SIZES = [(1080, 1920), (1920, 1080), (1024, 768), (800, 480)]
MENU_LABELS = tuple(entry.label for entry in MENU)
WLAN_LABELS = tuple(entry.label for entry in wlan_menu(True))


@pytest.fixture(name="layout")
def fixture_layout(monkeypatch):
    """Where the service screen drew what, as rects: the legend's discs and
    texts, and every other text, row, outline and QR code; the buttons the
    legend drew, the selected rows' labels and the QR codes."""
    # pylint: disable=protected-access
    drawn = {
        "legend": [],
        "other": [],
        "buttons": [],
        "selected": [],
        "codes": [],
    }
    in_legend = []
    real = {
        name: getattr(Renderer, name)
        for name in (
            "_draw_legend",
            "_blit",
            "_button_icon",
            "_choice",
            "_outline",
            "_draw_qr",
        )
    }

    def draw_legend(self, items):
        in_legend.append(True)
        try:
            real["_draw_legend"](self, items)
        finally:
            in_legend.clear()

    def blit(texture, alpha, **anchor):
        rect = real["_blit"](texture, alpha, **anchor)
        drawn["legend" if in_legend else "other"].append(pygame.Rect(rect))
        return rect

    def button_icon(self, button, centre):
        real["_button_icon"](self, button, centre)
        radius = self._legend_icon() / 2
        drawn["buttons"].append(button)
        drawn["legend"].append(
            pygame.Rect(
                math.floor(centre[0] - radius),
                math.floor(centre[1] - radius),
                math.ceil(2 * radius),
                math.ceil(2 * radius),
            )
        )

    def choice(self, rect, label, selected, left=None):
        drawn["other"].append(pygame.Rect(rect))
        if selected:
            drawn["selected"].append(label)
        real["_choice"](self, rect, label, selected, left)

    def outline(self, rect, alpha):
        drawn["other"].append(pygame.Rect(rect))
        real["_outline"](self, rect, alpha)

    def draw_qr(self, texture, caption, cell):
        code, caption_rect = real["_draw_qr"](self, texture, caption, cell)
        drawn["other"] += [code, caption_rect]
        drawn["codes"].append((texture.width, code))
        return code, caption_rect

    monkeypatch.setattr(Renderer, "_draw_legend", draw_legend)
    monkeypatch.setattr(Renderer, "_blit", staticmethod(blit))
    monkeypatch.setattr(Renderer, "_button_icon", button_icon)
    monkeypatch.setattr(Renderer, "_choice", choice)
    monkeypatch.setattr(Renderer, "_outline", outline)
    monkeypatch.setattr(Renderer, "_draw_qr", draw_qr)
    return drawn


def legend_screen(context):
    """The service view of context with its legend, and draw's keywords."""
    page = {
        "aim": ServicePage.AIM,
        "wlan": ServicePage.WLAN,
        "key-test": ServicePage.KEY_TEST,
    }.get(context)
    dialog = None
    if context in ("dialog", "submenu-dialog"):
        question = "Wirklich auf den neuesten Stand updaten? " * 2
        dialog = ServiceDialog(question, DIALOG_BUTTONS, 1)
    submenu = context.startswith("submenu")
    entries = WLAN_LABELS if submenu else MENU_LABELS
    service = ServiceView(
        lines=page_status(page, MAX_STATUS),
        entries=entries,
        selected=len(entries) - 1,
        title=WLAN_TITLE if submenu else "",
        dialog=dialog,
        page=page,
        keys=tuple(KEY_NAMES.values()),
        legend=legend(page, dialog is not None, submenu),
    )
    keywords = {
        "aim": {"aim": AimPicture(None, "Kein Bild: " + "Kamera " * 6, True)},
        "wlan": {"wlan": LONGEST_PAGE},
    }.get(context, {})
    return View(service=service), keywords


@pytest.mark.parametrize(
    "context",
    ["menu", "dialog", "submenu", "submenu-dialog", "aim", "wlan", "key-test"],
)
@pytest.mark.parametrize(
    "size", LEGEND_SIZES, ids=[f"{w}x{h}" for w, h in LEGEND_SIZES]
)
def test_e6_the_legend_shows_whole_and_clear_of_everything_else(
    make_renderer, layout, size, context
):
    view, keywords = legend_screen(context)

    make_renderer(size=size).draw(view, None, None, **keywords)

    # Every button of every item, none dropped at these sizes.
    items = view.service.legend
    assert layout["buttons"] == [b for item in items for b in item.buttons]
    margin = math.floor(size[0] * 0.06)
    inside = pygame.Rect(margin - 1, 0, size[0] - 2 * margin + 2, size[1])
    for rect in layout["legend"]:
        assert inside.contains(rect)
        assert rect.collidelist(layout["other"]) == -1
    if context in ("menu", "dialog"):
        assert layout["selected"][0] == MENU_LABELS[-1]
    if context.startswith("submenu"):
        assert layout["selected"][0] == WLAN_LABELS[-1]
    if context == "wlan":
        assert len(layout["codes"]) == 2
        for modules, code in layout["codes"]:
            assert code.width // modules >= 3


@pytest.mark.parametrize(
    "size", LEGEND_SIZES, ids=[f"{w}x{h}" for w, h in LEGEND_SIZES]
)
def test_e6_with_the_legend_the_selected_entry_stays_in_sight(
    make_renderer, layout, size
):
    renderer = make_renderer(size=size)
    order = [*range(len(MENU_LABELS)), *reversed(range(len(MENU_LABELS)))]

    for selected in order:
        layout["selected"].clear()
        layout["legend"].clear()
        layout["other"].clear()
        view = View(
            service=ServiceView(
                lines=MAX_STATUS,
                entries=MENU_LABELS,
                selected=selected,
                legend=legend(None, False),
            )
        )
        renderer.draw(view, None, None)

        assert layout["selected"] == [MENU_LABELS[selected]]
        for rect in layout["legend"]:
            assert rect.collidelist(layout["other"]) == -1


def test_e6_on_a_narrow_screen_the_legend_drops_text_before_the_discs(
    make_renderer, layout, rendered
):
    size = (120, 320)
    view = View(
        service=ServiceView(
            lines=STATUS,
            page=ServicePage.WLAN,
            legend=legend(ServicePage.WLAN, False),
        )
    )

    make_renderer(size=size).draw(view, None, None)

    assert len(layout["buttons"]) == len(KEY_NAMES)
    assert "Zurück" not in rendered
    screen = pygame.Rect((0, 0), size)
    for rect in layout["legend"]:
        assert screen.contains(rect)


def test_e6_on_a_narrow_screen_legend_text_without_discs_wraps(
    make_renderer, layout, rendered
):
    size = (120, 320)
    view = View(
        service=ServiceView(
            lines=STATUS,
            page=ServicePage.KEY_TEST,
            legend=legend(ServicePage.KEY_TEST, False),
        )
    )

    make_renderer(size=size).draw(view, None, None)

    margin = math.floor(size[0] * 0.06)
    inside = pygame.Rect(margin - 1, 0, size[0] - 2 * margin + 2, size[1])
    for rect in layout["legend"]:
        assert inside.contains(rect)
    # The wait, in more than one line, every word of it shown.
    words = "5 s nichts drücken: zurück".split()
    shown = [t for t in rendered if t.split() and set(t.split()) <= set(words)]
    assert len(shown) > 1
    assert " ".join(shown).split() == words
