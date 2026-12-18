"""Renderer tests on the offscreen driver: pixels read back from the screen."""

# One module, as the renderer is one (see its first lines).
# pylint: disable=too-many-lines

import dataclasses
import math
import textwrap

import numpy as np
import pygame
import pytest

from zeitmaschine.core.scenes.format import Crop
from zeitmaschine.pi.network import Fallback, NetworkMode, NetworkState
from zeitmaschine.player.frames import Frame
from zeitmaschine.player.renderer import (
    _QR_MAX,
    AMBER,
    OFF_WHITE,
    DisplayConfig,
    Renderer,
    wrap_lines,
)
from zeitmaschine.player.service import AimPicture, page_status, wlan_page
from zeitmaschine.player.transport import Direction
from zeitmaschine.player.view import (
    Edge,
    Overlay,
    PreviewCard,
    ServiceDialog,
    ServicePage,
    ServiceView,
    Symbol,
    TimePart,
    View,
)

WIDTH, HEIGHT = 180, 320
BRIGHT = 180
TOLERANCE = 3


@pytest.fixture(name="make_renderer")
def fixture_make_renderer():
    """Makes renderers and closes them, and SDL, after the test."""
    renderers = []

    def make(size=(WIDTH, HEIGHT), **kwargs):
        renderer = Renderer(DisplayConfig(size=size, **kwargs))
        renderers.append(renderer)
        return renderer

    yield make
    for renderer in renderers:
        renderer.close()
    pygame.quit()


def shot(renderer, view, frame=None, crop=None, **service):
    """The physical screen as an H x W x 3 int array."""
    renderer.draw(view, frame, crop, **service)
    pixels = pygame.surfarray.array3d(renderer.to_surface())
    return pixels.swapaxes(0, 1).astype(int)


def make_frame(pixels):
    """A frame of the given H x W x 3 pixels."""
    height, width, _ = pixels.shape
    return Frame("scene", 0, width, height, pixels, pixels.nbytes)


def gradient(width=WIDTH, height=HEIGHT):
    """A smooth picture, so scaling and colour conversion stay small."""
    y, x = np.mgrid[0:height, 0:width]
    pixels = np.stack(
        [x * 200 // width + 20, y * 200 // height + 20, np.full_like(x, 90)],
        axis=-1,
    )
    return pixels.astype(np.uint8)


def grey(level, width=WIDTH, height=HEIGHT):
    """A uniform grey picture."""
    return np.full((height, width, 3), level, np.uint8)


def overlay(alpha=1.0, time_label=None, **kwargs):
    """A fully visible overlay; every element shows at alpha, as after a
    press; time_label is one time part; kwargs replace single fields."""
    full = Overlay(
        alpha=alpha,
        symbol=Symbol.PLAY,
        progress=1.0,
        symbol_alpha=alpha,
        progress_alpha=alpha,
        time_parts=(
            () if time_label is None else (TimePart(time_label, alpha),)
        ),
    )
    return dataclasses.replace(full, **kwargs)


def card(alpha=1.0):
    """A preview card with every line set."""
    return PreviewCard(
        alpha=alpha,
        position_text="ZEITMASCHINE — 03 / 12",
        title="Sonnenblumen",
        description="Ein Sommer im Garten",
        duration_text="7 Tage in 45 Sekunden",
    )


def is_red(pixels):
    """Mask of the red marker pixels."""
    return (pixels[..., 0] > 200) & (pixels[..., 1] < 60)


@pytest.mark.parametrize(
    "view",
    [
        View(scene_id="s"),
        View(scene_id="s", overlay=overlay(alpha=0.0)),
        View(scene_id="s", preview=card(alpha=0.0)),
    ],
    ids=["no overlay", "overlay alpha 0", "preview alpha 0"],
)
def test_o1_when_nothing_is_visible_the_screen_is_the_frame(
    make_renderer, view
):
    pixels = gradient()
    screen = shot(make_renderer(), view, make_frame(pixels))
    assert np.abs(screen - pixels).max() <= TOLERANCE


@pytest.mark.parametrize(
    "frame_shape, crop",
    [
        ((HEIGHT + 40, WIDTH), Crop(top=40)),
        ((HEIGHT, WIDTH * 2), None),
    ],
    ids=["crop cuts the inset", "wider frame is cut at the sides"],
)
def test_o1_picture_fills_the_screen_without_the_cut_parts(
    make_renderer, frame_shape, crop
):
    height, width = frame_shape
    pixels = grey(120, width, height)
    # Red marks what must be cut: the inset, or the excess on the left.
    if crop is not None:
        pixels[: crop.top] = (255, 0, 0)
    else:
        pixels[:, : width // 4 - 2] = (255, 0, 0)
    screen = shot(make_renderer(), View(scene_id="s"), make_frame(pixels), crop)
    assert not is_red(screen).any()
    assert np.abs(screen - 120).max() <= TOLERANCE


@pytest.mark.parametrize(
    "frame_rotation, corner",
    [
        (0, "top left"),
        (90, "top right"),
        (180, "bottom right"),
        (270, "bottom left"),
    ],
)
@pytest.mark.parametrize("live", [False, True], ids=["at start", "live"])
def test_o1_frame_rotation_turns_recorded_frames_into_the_picture(
    make_renderer, frame_rotation, corner, live
):
    turned = frame_rotation % 180
    pixels = grey(0, HEIGHT, WIDTH) if turned else grey(0)
    pixels[:20, :20] = (255, 0, 0)
    if live:
        renderer = make_renderer()
        shot(renderer, View(scene_id="s"), make_frame(pixels))
        renderer.turn(0, frame_rotation)
    else:
        renderer = make_renderer(frame_rotation=frame_rotation)
    red = is_red(shot(renderer, View(scene_id="s"), make_frame(pixels)))
    rows = slice(0, 30) if corner.startswith("top") else slice(-30, None)
    columns = slice(0, 30) if corner.endswith("left") else slice(-30, None)
    assert red[rows, columns].sum() > 300
    assert red.sum() == red[rows, columns].sum()


@pytest.mark.parametrize("frame_rotation", [0, 90])
@pytest.mark.parametrize("inset", [40, 41], ids=["whole", "half-pixel"])
def test_o1_crop_insets_are_recorded_pixels_on_a_shrunk_frame(
    make_renderer, frame_rotation, inset
):
    # Decoded at half size: the 40 recorded rows of the inset are 20 here;
    # 41 make the 21st decoded row half inset, so it is cut too.
    cut = math.ceil(inset / 2)
    width, height = (HEIGHT, WIDTH) if frame_rotation else (WIDTH, HEIGHT)
    pixels = grey(120, width, height + cut)
    pixels[:cut] = (255, 0, 0)
    pixels[cut : cut + 10] = (0, 0, 255)
    frame = dataclasses.replace(make_frame(pixels), scale=0.5)
    renderer = make_renderer(frame_rotation=frame_rotation)

    screen = shot(renderer, View(scene_id="s"), frame, Crop(top=inset))

    # The first rows after the inset are the frame's top, turned with it.
    edge = screen[2:8] if frame_rotation == 0 else screen[:, -8:-2]
    assert not is_red(screen).any()
    assert np.abs(edge - (0, 0, 255)).max() <= TOLERANCE


def test_o5_overlay_darkens_the_bottom_band_only(make_renderer):
    pixels = grey(150)
    view = View(scene_id="s", overlay=overlay(progress=0.0))
    screen = shot(make_renderer(), view, make_frame(pixels))
    assert np.abs(screen[: HEIGHT // 2] - 150).max() <= TOLERANCE
    assert (screen[-HEIGHT // 10 :] < 140).mean() > 0.5


@pytest.mark.parametrize(
    "rotation, size, side",
    [
        (0, (WIDTH, HEIGHT), "bottom"),
        (90, (HEIGHT, WIDTH), "left"),
        (180, (WIDTH, HEIGHT), "top"),
        (270, (HEIGHT, WIDTH), "right"),
    ],
)
@pytest.mark.parametrize("live", [False, True], ids=["at start", "live"])
def test_o5_progress_bar_sits_on_the_physical_side_of_the_buttons(
    make_renderer, rotation, size, side, live
):
    view = View(scene_id="s", overlay=overlay(progress=1.0))
    if live:
        # Laid out for the other way round first: fonts, texts and canvas
        # must follow the turn.
        renderer = make_renderer(size=size, rotation=(rotation + 90) % 360)
        shot(renderer, view)
        renderer.turn(rotation, 0)
    else:
        renderer = make_renderer(size=size, rotation=rotation)
    screen = shot(renderer, view)
    brightness = screen.mean(axis=-1)
    # The bar is the only line lit across the whole screen.
    across = 0 if side in ("left", "right") else 1
    lit = np.flatnonzero((brightness > BRIGHT).all(axis=across))
    extent = size[0] if across == 0 else size[1]
    assert lit.size > 0
    if side in ("bottom", "right"):
        assert lit.min() > extent * 3 // 4
    else:
        assert lit.max() < extent // 4


def test_o3_progress_bar_fills_to_progress(make_renderer):
    view = View(scene_id="s", overlay=overlay(progress=0.5))
    brightness = shot(make_renderer(), view).mean(axis=-1)
    # Rows lit across the left half are the bar; its right half stays dark.
    filled = (brightness[:, : WIDTH // 2 - 2] > BRIGHT).all(axis=1)
    assert filled.any()
    assert (brightness[filled, WIDTH // 2 + 2 :] < BRIGHT).all()


@pytest.mark.parametrize(
    "side, right", [(Direction.FORWARD, True), (Direction.BACKWARD, False)]
)
def test_o9_edge_glows_amber_on_the_side_of_the_bound(
    make_renderer, side, right
):
    view = View(scene_id="s", edge=Edge(side, 1.0))
    screen = shot(make_renderer(), view)
    amber = (screen[..., 0] > 120) & (screen[..., 2] < 40)
    columns = np.flatnonzero(amber.all(axis=0))
    assert columns.size > 0
    if right:
        assert columns.min() > WIDTH * 3 // 4
    else:
        assert columns.max() < WIDTH // 4
    # Soft: strongest at the edge itself, no hard line inside.
    row = screen[HEIGHT // 2, :, 0].astype(int)
    outer, inner = (
        (row[-1], row[-WIDTH // 30]) if right else (row[0], row[WIDTH // 30])
    )
    assert outer > inner > 0


def test_o9_edge_strength_sets_its_brightness(make_renderer):
    def red_at_edge(strength):
        view = View(scene_id="s", edge=Edge(Direction.FORWARD, strength))
        return int(shot(make_renderer(), view)[HEIGHT // 2, -1, 0])

    assert red_at_edge(1.0) > red_at_edge(0.5) > red_at_edge(0.0) == 0


def test_o3_time_label_is_drawn_in_the_band(make_renderer):
    without = shot(make_renderer(), View(scene_id="s", overlay=overlay()))
    view = View(scene_id="s", overlay=overlay(time_label="JETZT"))
    with_label = shot(make_renderer(), view)
    changed = np.flatnonzero(np.abs(with_label - without).max(axis=(1, 2)) > 60)
    assert changed.size > 0
    assert changed.min() > HEIGHT * 3 // 4


def test_o3_without_the_progress_bar_the_symbol_moves_down(make_renderer):
    def lit_rows(view):
        brightness = shot(make_renderer(), view).mean(axis=-1)
        return brightness > BRIGHT

    with_bar = lit_rows(View(scene_id="s", overlay=overlay()))
    without = lit_rows(View(scene_id="s", overlay=overlay(progress=None)))

    # No row is lit across the screen, and the symbol sits lower.
    assert not without.all(axis=1).any()
    symbol = with_bar[:, : WIDTH // 4] & ~with_bar.all(axis=1)[:, None]
    assert (
        np.flatnonzero(without.any(axis=1)).max()
        > np.flatnonzero(symbol.any(axis=1)).max()
    )


def only(**kwargs):
    """An overlay of the given elements only, without the band."""
    nothing = overlay(alpha=0.0, band=False, progress=None)
    return dataclasses.replace(nothing, **kwargs)


def test_o10_title_sits_top_centre_within_its_width(make_renderer):
    title = "Kirschblüte im Hof der alten Schule an einem langen Frühlingstag"
    view = View(scene_id="s", overlay=only(title=title, title_alpha=1.0))
    lit = shot(make_renderer(), view).mean(axis=-1) > BRIGHT

    rows, columns = np.nonzero(lit)
    assert rows.size > 0
    assert rows.max() < HEIGHT // 4
    # 70 % of the width, centred; a shadow pixel may spill over.
    assert columns.min() >= WIDTH * 0.15 - 1
    assert columns.max() <= WIDTH * 0.85 + 1


def test_o10_long_title_takes_at_most_two_lines(make_renderer):
    def lit_height(title):
        view = View(scene_id="s", overlay=only(title=title, title_alpha=1.0))
        rows = np.flatnonzero(
            (shot(make_renderer(), view).mean(axis=-1) > BRIGHT).any(axis=1)
        )
        return rows.max() - rows.min()

    two = lit_height("Kirschblüte im Hof der alten Schule")
    many = lit_height(" ".join(["Kirschblüte im Hof der alten Schule"] * 4))
    assert many <= two + 2


@pytest.mark.parametrize("band", [0.0, 1.0], ids=["no-band", "band"])
def test_o10_the_title_always_has_a_shadow(make_renderer, band):
    title = only(title="Hof", title_alpha=1.0, alpha=band, band=True)
    screen = shot(
        make_renderer(),
        View(scene_id="s", overlay=title),
        make_frame(grey(255)),
    )
    top = screen[: HEIGHT // 4].mean(axis=-1)
    assert top.min() < 200


def test_o10_each_time_part_shows_at_its_own_alpha(make_renderer):
    def lit_columns(*parts):
        view = View(scene_id="s", overlay=only(time_parts=parts))
        lit = shot(make_renderer(), view).mean(axis=-1) > BRIGHT
        return np.flatnonzero(lit.any(axis=0))

    both = lit_columns(TimePart("Tag 03", 1.0), TimePart("14:32", 1.0))
    day_only = lit_columns(TimePart("Tag 03", 1.0), TimePart("14:32", 0.0))
    clock = lit_columns(TimePart("14:32", 1.0))
    # The faded clock keeps its place: the day stays where it was.
    assert day_only.min() == both.min()
    assert day_only.max() < clock.min()


@pytest.mark.parametrize(
    ("text", "width", "lines"),
    [
        ("Kirschblüte im Hof", 11, ["Kirschblüte", "im Hof"]),
        ("a b c d e", 3, ["a b", "c…"]),
        ("Donaudampfschiff", 6, ["Donau…"]),
        ("Donaudampfschiff fährt", 6, ["Donau…", "fährt"]),
        ("", 10, []),
    ],
)
def test_o10_wrap_lines_breaks_between_words_and_cuts_the_rest(
    text, width, lines
):
    assert wrap_lines(text, len, width, 2) == lines


def test_o8_live_dot_is_red_in_the_top_left_corner(make_renderer):
    screen = shot(make_renderer(), View(scene_id="s", live_dot=True))
    red = is_red(screen)
    corner = red[: HEIGHT // 8, : WIDTH // 4]
    assert corner.sum() > 10
    assert red.sum() == corner.sum()


def test_o8_live_card_draws_a_red_dot_after_the_duration_line(make_renderer):
    live = dataclasses.replace(card(), live_dot=True)
    screen = shot(make_renderer(), View(scene_id="s", preview=live))
    red = np.argwhere(is_red(screen))
    assert red.size > 0
    # Right of the centre, below the title: after the last card line.
    assert red[:, 1].min() > WIDTH // 2
    assert red[:, 0].min() > HEIGHT // 4


@pytest.mark.parametrize("progress", [1.0, None], ids=["bar", "no-bar"])
def test_o4_a_symbol_shown_without_the_band_stays_bottom_left(
    make_renderer, progress
):
    faded = overlay(
        alpha=0.0, symbol=Symbol.PAUSE, symbol_alpha=1.0, progress=progress
    )
    screen = shot(make_renderer(), View(scene_id="s", overlay=faded))
    lit = screen.mean(axis=-1) > BRIGHT
    corner = lit[-HEIGHT // 6 :, : WIDTH // 4]
    assert corner.sum() > 20
    assert lit.sum() == corner.sum()


def test_s6_preview_text_appears_over_the_dimmed_frame(make_renderer):
    pixels = grey(200)
    view = View(scene_id="s", dim=0.5, preview=card())
    screen = shot(make_renderer(), view, make_frame(pixels))
    brightness = screen.mean(axis=-1)
    assert np.abs(brightness[:20] - 100).max() <= TOLERANCE
    assert (brightness[HEIGHT // 4 : HEIGHT * 3 // 4] > 190).sum() > 100


def test_s7_preview_fades_with_its_alpha(make_renderer):
    renderer = make_renderer()
    full = shot(renderer, View(scene_id="s", preview=card(alpha=1.0)))
    half = shot(renderer, View(scene_id="s", preview=card(alpha=0.5)))
    assert full.max() > BRIGHT
    assert 0 < half.max() < full.max() * 0.6


def test_s10_empty_shows_the_title_on_black(make_renderer):
    view = View(empty=True)
    screen = shot(make_renderer(), view, make_frame(grey(255)))
    lit = screen.mean(axis=-1) > BRIGHT
    middle = lit[HEIGHT * 2 // 5 : HEIGHT * 3 // 5]
    assert middle.sum() > 50
    assert lit.sum() == middle.sum()


def test_e6_service_screen_replaces_everything_else(make_renderer):
    view = View(
        scene_id="s",
        overlay=overlay(),
        preview=card(),
        paused=True,
        service=ServiceView(lines=("Version 0.5.0",)),
    )
    screen = shot(make_renderer(), view, make_frame(grey(255)))
    drawn = screen.mean(axis=-1) > 40
    text = drawn[: HEIGHT // 8, : WIDTH // 2]
    assert text.sum() > 20
    assert drawn.sum() == text.sum()


def test_o6_the_time_label_is_as_wide_whatever_its_digits(make_renderer):
    renderer = make_renderer()

    def width(label):
        # pylint: disable-next=protected-access
        return renderer._text_texture("clock", label).width

    assert width("11:11") == width("08:40")


def test_e6_wide_letters_wrap_within_the_margins_too(make_renderer):
    view = View(service=ServiceView(lines=("W" * 300,)))

    lit = shot(make_renderer(), view).mean(axis=-1) > 40

    margin = math.ceil(WIDTH * 0.06)
    assert lit[:, margin:-margin].sum() > 100
    assert not lit[:, -margin:].any()


LONG_ERROR = "Letzter Fehler: frame not written: " + "/sehr/langer/pfad" * 30


def test_e6_a_long_service_line_wraps_within_the_margins(make_renderer):
    view = View(service=ServiceView(lines=(LONG_ERROR,)))

    lit = shot(make_renderer(), view).mean(axis=-1) > 40

    margin = math.ceil(WIDTH * 0.06)
    assert lit[:, margin:-margin].sum() > 100
    assert not lit[:, -margin:].any()


def test_e6_a_long_service_line_takes_at_most_three_lines(
    make_renderer, rendered
):
    view = View(service=ServiceView(lines=(LONG_ERROR, "Netzwerk: —")))

    make_renderer().draw(view, None, None)

    assert len(rendered) == 4
    assert rendered[2].endswith("…")
    assert rendered[3] == "Netzwerk: —"


def test_missing_font_names_the_file(make_renderer):
    with pytest.raises(FileNotFoundError, match="NoSuchFont.ttf"):
        make_renderer(font="NoSuchFont.ttf")


@pytest.fixture(name="rendered")
def fixture_rendered(monkeypatch):
    """The texts the renderer's fonts render, in order."""
    texts = []

    class CountingFont(pygame.font.Font):
        """Records each text it renders."""

        def render(self, text, *args, **kwargs):
            texts.append(text)
            return super().render(text, *args, **kwargs)

    monkeypatch.setattr(pygame.font, "Font", CountingFont)
    return texts


def draw_time_labels(renderer, labels):
    """Draw an overlay with each time label in turn."""
    for label in labels:
        view = View(scene_id="s", overlay=overlay(time_label=label))
        renderer.draw(view, None, None)


def test_text_is_rendered_only_when_it_changes(make_renderer, rendered):
    draw_time_labels(make_renderer(), ["0:01", "0:01", "0:01", "0:02", "0:02"])

    assert rendered == ["0:01", "0:02"]


def test_text_cache_keeps_only_the_64_texts_used_last(make_renderer, rendered):
    labels = [f"{n:03d}" for n in range(100)]
    renderer = make_renderer()

    draw_time_labels(renderer, labels)
    draw_time_labels(renderer, reversed(labels[-64:]))
    draw_time_labels(renderer, labels[:1])

    assert rendered == [*labels, labels[0]]


# --- Service mode (E6, E8) ---------------------------------------------------

MENU = tuple(f"Eintrag {n}" for n in range(9))
STATUS = ("Version 0.5.0", "WLAN: unbekannt, —")


def service_view(**kwargs):
    """The service screen with a status and the menu; kwargs replace."""
    return View(service=ServiceView(lines=STATUS, entries=MENU, **kwargs))


def amber_at(screen):
    """Where the screen shows the amber accent."""
    return (np.abs(screen - AMBER) <= TOLERANCE * 3).all(axis=-1)


@pytest.mark.parametrize("progress", [0.0, 0.5, 1.0])
def test_e6_the_opening_ring_fills_with_the_hold(make_renderer, progress):
    renderer = make_renderer()
    view = View(scene_id="s", service_opening=progress)

    lit = shot(renderer, view, make_frame(grey(0))).mean(axis=-1) > BRIGHT
    empty = shot(renderer, dataclasses.replace(view, service_opening=0.0))

    ring = (
        lit[: HEIGHT // 2].sum()
        - (empty[: HEIGHT // 2].mean(-1) > BRIGHT).sum()
    )
    assert (ring > 50) == (progress > 0)


def test_e6_the_festival_hint_stands_large_below_the_ring_in_amber(
    make_renderer,
):
    renderer = make_renderer()
    view = View(scene_id="s", service_opening=0.0)

    screen = shot(renderer, view, make_frame(grey(0)))
    lit = screen.mean(axis=-1) > BRIGHT
    plain = shot(
        renderer,
        dataclasses.replace(view, service_opening=None),
        make_frame(grey(0)),
    )

    below = lit[round(HEIGHT * 0.58) :]  # under ring and "weiter halten"
    columns = np.nonzero(below.any(axis=0))[0]
    assert columns.max() - columns.min() > WIDTH * 0.6  # full-width lines
    assert amber_at(screen)[HEIGHT // 2 :].any()  # the headline
    assert not (plain.mean(axis=-1) > BRIGHT)[HEIGHT // 2 :].any()


def test_e6_the_highlight_follows_the_menu_selection(make_renderer):
    renderer = make_renderer()

    rows = [
        np.nonzero(amber_at(shot(renderer, service_view(selected=n))))[0].mean()
        for n in range(len(MENU))
    ]

    assert rows == sorted(rows) and len(set(rows)) == len(MENU)


LANDSCAPE = (640, 360)
LONG_MENU = tuple(f"Eintrag {n}" for n in range(12))
HINT_LIT = 90  # above the highlight of a selected row, below the arrow


@pytest.fixture(name="choices")
def fixture_choices(monkeypatch):
    """The menu rows, buttons and keys drawn: (label, selected, rect)."""
    drawn = []
    choice = Renderer._choice  # pylint: disable=protected-access

    def record(self, rect, label, selected, left=None):
        drawn.append((label, selected, rect))
        choice(self, rect, label, selected, left)

    monkeypatch.setattr(Renderer, "_choice", record)
    return drawn


def draw_menu(renderer, choices, lines, selected, entries=LONG_MENU):
    """The menu drawn once; the screen and the rows drawn."""
    choices.clear()
    view = View(
        service=ServiceView(lines=lines, entries=entries, selected=selected)
    )
    return shot(renderer, view), list(choices)


def walk_menu(renderer, choices, lines, to, entries=LONG_MENU):
    """The menu drawn with the selection moved down from the first entry
    to entry to, as the buttons move it; the screen and the rows of the
    last draw."""
    for selected in range(to + 1):
        screen, rows = draw_menu(renderer, choices, lines, selected, entries)
    return screen, rows


def selected_label(rows):
    """The labels of the selected rows."""
    return [label for label, selected, _ in rows if selected]


def assert_on_screen(rows, height):
    """Every row ends above the screen's bottom edge."""
    for _, _, (_, top, _, row_height) in rows:
        assert top + row_height <= height


def hint_at(screen, rect):
    """Whether the scroll arrow is lit at the right end of the row rect."""
    x, y, w, h = rect
    end = screen[
        round(y) + 1 : round(y + h) - 1, round(x + w - h) : round(x + w)
    ]
    return (end.mean(axis=-1) > HINT_LIT).sum() > 3


def test_e6_on_a_landscape_screen_the_last_entry_can_be_selected(
    make_renderer, choices
):
    renderer = make_renderer(size=LANDSCAPE)

    _, rows = walk_menu(renderer, choices, MAX_STATUS, len(LONG_MENU) - 1)

    assert len(rows) < len(LONG_MENU)
    assert selected_label(rows) == [LONG_MENU[-1]]
    assert rows[-1][0] == LONG_MENU[-1]
    assert_on_screen(rows, LANDSCAPE[1])


def test_e6_the_status_leaves_the_menu_three_rows(
    make_renderer, choices, rendered
):
    renderer = make_renderer(size=LANDSCAPE)

    _, rows = walk_menu(renderer, choices, MAX_STATUS * 2, 0)

    assert len(rows) >= 3
    assert_on_screen(rows, LANDSCAPE[1])
    # The camera lines are the last the status gives up.
    shown = {text.split(":")[0] for text in rendered}
    assert {"Letzte Aufnahme", "Letzter Fehler"} <= shown


@pytest.mark.parametrize(
    ("to", "above", "below"),
    [(0, False, True), (8, True, True), (len(LONG_MENU) - 1, True, False)],
    ids=["first", "middle", "last"],
)
def test_e6_an_arrow_shows_where_menu_entries_are_hidden(
    make_renderer, choices, to, above, below
):
    renderer = make_renderer(size=LANDSCAPE)

    screen, rows = walk_menu(renderer, choices, MAX_STATUS, to)

    assert (rows[0][0] != LONG_MENU[0]) == above
    assert (rows[-1][0] != LONG_MENU[-1]) == below
    assert hint_at(screen, rows[0][2]) == above
    assert hint_at(screen, rows[-1][2]) == below
    for _, _, rect in rows[1:-1]:
        assert not hint_at(screen, rect)


def test_e6_scrolling_up_keeps_the_entry_above_the_selection_in_sight(
    make_renderer, choices
):
    renderer = make_renderer(size=LANDSCAPE)
    walk_menu(renderer, choices, MAX_STATUS, len(LONG_MENU) - 1)

    for selected in reversed(range(len(LONG_MENU) - 1)):
        _, rows = draw_menu(renderer, choices, MAX_STATUS, selected)

        labels = [label for label, _, _ in rows]
        assert len(labels) < len(LONG_MENU)
        assert labels.index(LONG_MENU[selected]) >= min(selected, 1)
    assert labels[0] == LONG_MENU[0]


def test_e6_a_status_line_coming_and_going_keeps_the_selection_in_sight(
    make_renderer, choices
):
    renderer = make_renderer(size=LANDSCAPE)
    entries = tuple(f"Eintrag {n}" for n in range(20))
    calm = ("Recorder: nimmt auf", "Letzte Aufnahme: vor 12 s")
    deep = 15
    walk_menu(renderer, choices, calm, deep, entries)

    shown = []
    for lines in (calm + (LONG_ERROR,), calm, calm + (LONG_ERROR,)):
        _, rows = draw_menu(renderer, choices, lines, deep, entries)

        assert selected_label(rows) == [entries[deep]]
        assert_on_screen(rows, LANDSCAPE[1])
        shown.append(len(rows))
    # The error takes rows from the menu, which scrolls to keep up.
    assert shown[0] < shown[1] > shown[2]


def test_e6_on_the_portrait_screen_the_menu_shows_whole_under_any_status(
    make_renderer, choices, rendered
):
    size = (1080, 1920)

    screen = shot(
        make_renderer(size=size),
        View(
            service=ServiceView(
                lines=MAX_STATUS, entries=MENU, selected=len(MENU) - 1
            )
        ),
    )

    assert [label for label, _, _ in choices] == list(MENU)
    assert_on_screen(choices, size[1])
    for _, _, rect in choices:
        assert not hint_at(screen, rect)
    # Lines made room for it, but not the camera lines or the last action.
    shown = {text.split(":")[0] for text in rendered}
    assert {
        "Recorder",
        "Letzte Aufnahme",
        "Letzter Fehler",
        "Letzte Aktion",
    } <= shown


WLAN_SUBMENU = (
    "Adresse & QR-Codes",
    "Zum bekannten WLAN wechseln",
    "Hotspot-WLAN-Passwort neu",
    "Zurück",
)


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080), (800, 480)])
def test_e8_a_submenu_shows_its_title_above_all_its_entries(
    make_renderer, choices, rendered, size, monkeypatch
):
    title = "WLAN & Weboberfläche"
    view = View(
        service=ServiceView(
            lines=MAX_STATUS, entries=WLAN_SUBMENU, selected=3, title=title
        )
    )
    spans = []
    draw_title = Renderer._draw_menu_title  # pylint: disable=protected-access

    def record(self, text, top):
        spans.append((top, draw_title(self, text, top)))
        return spans[-1][1]

    monkeypatch.setattr(Renderer, "_draw_menu_title", record)
    shot(make_renderer(size=size), view)

    assert [label for label, _, _ in choices] == list(WLAN_SUBMENU)
    assert title in rendered
    assert_on_screen(choices, size[1])
    # The title takes a row of its own, right above the first entry.
    (top, end), first_top = spans[0], choices[0][2][1]
    assert top < end <= first_top


def test_e6_a_menu_that_fits_shows_no_arrow(make_renderer, choices):
    screen = shot(make_renderer(), service_view(selected=len(MENU) - 1))

    assert len(choices) == len(MENU)
    for _, _, rect in choices:
        assert not hint_at(screen, rect)


@pytest.mark.parametrize(("selected", "half"), [(0, "left"), (1, "right")])
def test_e6_the_dialog_marks_the_selected_button(make_renderer, selected, half):
    dialog = ServiceDialog(
        "Wirklich herunterfahren?", ("Abbrechen", "Ja"), selected
    )

    screen = shot(make_renderer(), service_view(dialog=dialog))

    # The dialog sits in the middle, over the menu's own mark.
    columns = np.nonzero(amber_at(screen[HEIGHT // 3 : HEIGHT * 2 // 3]))[1]
    assert columns.size > 0
    assert (columns.mean() < WIDTH / 2) == (half == "left")


@pytest.mark.parametrize(
    "keys",
    [pytest.param((), id="none"), pytest.param(("◀◀ Zurück",), id="one")],
)
def test_e6_key_test_shows_the_key_names_in_glyphs_the_font_has(
    make_renderer, rendered, keys
):
    view = service_view(page=ServicePage.KEY_TEST, keys=keys)

    make_renderer().draw(view, None, None)

    assert "Tastentest" in rendered
    assert ("<< Zurück" in rendered) == bool(keys)
    assert not any("◀" in text for text in rendered)


@pytest.mark.parametrize(
    ("aim", "picture", "stale"),
    [
        pytest.param(None, False, False, id="not-yet"),
        pytest.param(
            AimPicture(None, "Kein Kamerabild", False), False, False, id="none"
        ),
        pytest.param(
            AimPicture(make_frame(grey(120)), "vor 1 s", False),
            True,
            False,
            id="fresh",
        ),
        pytest.param(
            AimPicture(make_frame(grey(120)), "Veraltet", True),
            True,
            True,
            id="stale",
        ),
    ],
)
def test_e6_aim_shows_the_picture_fullscreen_and_marks_it_stale(
    make_renderer, aim, picture, stale
):
    view = service_view(page=ServicePage.AIM)

    screen = shot(make_renderer(), view, make_frame(grey(255)), aim=aim)

    centre = screen[HEIGHT // 2, WIDTH // 2]
    assert (np.abs(centre - 120) <= TOLERANCE).all() == picture
    assert amber_at(screen).any() == stale


HOTSPOT = NetworkState(NetworkMode.HOTSPOT, "Zeitmaschine", "10.42.0.1", "pw")


@pytest.fixture(name="drawn_codes")
def fixture_drawn_codes(monkeypatch):
    """(modules, code rect, caption rect) of each QR code drawn."""
    drawn = []
    real = Renderer._draw_qr  # pylint: disable=protected-access

    def record(self, texture, caption, cell):
        code, caption_rect = real(self, texture, caption, cell)
        drawn.append((texture.width, code, caption_rect))
        return code, caption_rect

    monkeypatch.setattr(Renderer, "_draw_qr", record)
    return drawn


@pytest.mark.parametrize(
    ("state", "codes"),
    [
        pytest.param(HOTSPOT, 2, id="hotspot"),
        pytest.param(
            NetworkState(NetworkMode.CLIENT, "Atelier", "192.168.1.2"),
            1,
            id="client",
        ),
        pytest.param(
            NetworkState(NetworkMode.CLIENT, "Atelier"), 0, id="client-no-ip"
        ),
        pytest.param(NetworkState(), 0, id="unknown"),
        pytest.param(None, 0, id="not-yet"),
    ],
)
def test_e8_wlan_view_draws_its_qr_codes(
    make_renderer, drawn_codes, state, codes
):
    wlan = None if state is None else wlan_page(state, "zeitmaschine.local")

    make_renderer().draw(
        service_view(page=ServicePage.WLAN), None, None, wlan=wlan
    )

    assert len(drawn_codes) == codes


# The longest a status gets: every line, an error and an action that wrap.
MAX_STATUS = (
    "Version 0.5.0",
    "Frei: 101,2 GB",
    "Uhrzeit: 04.12.2026 09:05, unbestätigt",
    "WLAN: Hotspot (automatisch) „Zeitmaschine“, 192.168.100.100",
    "Recorder: meldet sich nicht (zuletzt: pausiert, Speicher knapp)",
    "Letzte Aufnahme: vor 59 Minuten",
    LONG_ERROR,
    "Letzte Aktion: Neue Live-Szene „Live 04.12.2026“ gestartet " * 3,
)
# The largest join code: a 32 byte name and a 63 character password; the
# longest mode: a hotspot that came up by itself, and why.
LONGEST = NetworkState(
    NetworkMode.HOTSPOT,
    "Z" * 32,
    "192.168.100.100",
    "p;" * 31 + "p",
    Fallback.NO_NETWORK,
)
# With a .local name the IP address takes one more, smaller line.
LONGEST_PAGE = wlan_page(LONGEST, "zeitmaschine-festival.local")


# Client mode: one code, the .local name's.
CLIENT_PAGE = wlan_page(
    NetworkState(NetworkMode.CLIENT, "Z" * 32, "192.168.100.100"),
    "zeitmaschine-festival.local",
)


@pytest.mark.parametrize(
    "page, codes",
    [(LONGEST_PAGE, 2), (CLIENT_PAGE, 1)],
    ids=["hotspot", "client"],
)
@pytest.mark.parametrize(
    "size", [(1080, 1920), (1920, 1080)], ids=["portrait", "landscape"]
)
def test_e8_qr_codes_and_captions_fit_the_screen_readable(
    make_renderer, drawn_codes, size, page, codes
):
    lines = page_status(ServicePage.WLAN, (POWER_SINCE_BOOT, *MAX_STATUS))
    view = View(service=ServiceView(lines=lines, page=ServicePage.WLAN))

    lit = shot(make_renderer(size=size), view, wlan=page).mean(axis=-1) > 40

    # Every text, the long mode and address lines too, within the margins.
    margin = math.floor(size[0] * 0.06)
    assert not lit[:, :margin].any() and not lit[:, -margin:].any()
    screen = pygame.Rect((0, 0), size)
    assert len(drawn_codes) == codes
    for modules, code, caption in drawn_codes:
        assert screen.contains(code) and screen.contains(caption)
        assert code.width % modules == 0
        assert code.width // modules >= 3
        assert caption.top > code.bottom


def test_e8_wlan_lines_wrap_but_not_at_a_hyphen(make_renderer, rendered):
    view = View(service=ServiceView(lines=(), page=ServicePage.WLAN))

    make_renderer(size=(1080, 1920)).draw(view, None, None, wlan=LONGEST_PAGE)

    # A hyphen at a line's end could be taken for part of the name or not.
    assert "Adresse:" not in rendered
    assert not [text for text in rendered if text.endswith("-")]


def test_e8_the_qr_codes_take_the_room_under_the_wlan_lines(
    make_renderer, rendered, drawn_codes
):
    renderer = make_renderer(size=(1920, 1080))
    view = View(service=ServiceView(lines=(), page=ServicePage.WLAN))

    renderer.draw(view, None, None, wlan=LONGEST_PAGE)

    assert rendered[0].startswith("Modus: Hotspot")
    assert "Adresse: http://zeitmaschine-festival.local/" in rendered
    assert "oder http://192.168.100.100/" in rendered
    # The room the status left goes to the codes, up to _QR_MAX of the
    # shorter side: on 1080 lines both get at least 6 screen pixels per
    # module, twice the least, and none is larger than the cap.
    assert len(drawn_codes) == 2
    for modules, code, _ in drawn_codes:
        assert code.width // modules >= 6
        assert code.width <= 1080 * _QR_MAX


def test_e8_one_qr_code_stays_small_enough_to_scan_from_close(
    make_renderer, drawn_codes
):
    view = View(service=ServiceView(lines=(), page=ServicePage.WLAN))
    page = wlan_page(
        NetworkState(NetworkMode.CLIENT, "Atelier", "192.168.1.2"),
        "zeitmaschine.local",
    )

    make_renderer(size=(1080, 1920)).draw(view, None, None, wlan=page)

    # A code across the whole width would make a phone step far back.
    ((_, code, _),) = drawn_codes
    assert code.width <= 1080 * _QR_MAX


def test_e6_status_lines_are_wrapped_only_when_they_change(
    make_renderer, monkeypatch
):
    wrapped = []
    wrap = textwrap.wrap
    monkeypatch.setattr(
        textwrap,
        "wrap",
        lambda text, *a, **k: wrapped.append(text) or wrap(text, *a, **k),
    )
    renderer = make_renderer()

    for lines in (STATUS, STATUS, STATUS, STATUS[:1]):
        renderer.draw(View(service=ServiceView(lines=lines)), None, None)

    assert wrapped == [*STATUS, STATUS[0]]


def test_e8_a_qr_code_becomes_a_texture_once_per_content(
    make_renderer, monkeypatch
):
    made = []
    make_surface = pygame.surfarray.make_surface
    monkeypatch.setattr(
        pygame.surfarray,
        "make_surface",
        lambda array: made.append(array.shape) or make_surface(array),
    )
    renderer = make_renderer()
    view = service_view(page=ServicePage.WLAN)
    other = dataclasses.replace(HOTSPOT, password="neu")

    for state in (HOTSPOT, HOTSPOT, HOTSPOT, other, other):
        renderer.draw(view, None, None, wlan=wlan_page(state))

    # Two codes, then only the join code changed.
    assert len(made) == 3


POWER = "Strom: Unterspannung jetzt, gedrosselt!"


@pytest.fixture(name="coloured")
def fixture_coloured(monkeypatch):
    """The small texts drawn, each with its colour, in order."""
    drawn = []
    texture = Renderer._text_texture  # pylint: disable=protected-access

    def record(self, style, text, colour=OFF_WHITE):
        if style == "small":
            drawn.append((text, colour))
        return texture(self, style, text, colour)

    monkeypatch.setattr(Renderer, "_text_texture", record)
    return drawn


@pytest.mark.parametrize("size", [(1080, 1920), LANDSCAPE, (320, 240)], ids=str)
def test_e6_the_power_line_is_first_amber_and_never_dropped_above_the_menu(
    make_renderer, choices, coloured, size
):  # pylint: disable=unused-argument
    lines = (POWER, *MAX_STATUS * 2)

    draw_menu(make_renderer(size=size), choices, lines, 0)

    assert coloured[0] == (POWER, AMBER)
    assert all(colour == OFF_WHITE for _, colour in coloured[1:])


@pytest.mark.parametrize(
    "size", [(1920, 1080), LANDSCAPE], ids=["landscape", "small"]
)
def test_e8_the_power_line_stays_over_the_qr_codes(
    make_renderer, coloured, size
):
    lines = page_status(ServicePage.WLAN, (POWER, *MAX_STATUS))
    view = View(service=ServiceView(lines=lines, page=ServicePage.WLAN))

    make_renderer(size=size).draw(view, None, None, wlan=LONGEST_PAGE)

    assert coloured[0] == (POWER, AMBER)


def test_e6_the_power_line_stays_over_the_camera_picture(
    make_renderer, coloured
):
    view = View(service=ServiceView(lines=(POWER,), page=ServicePage.AIM))
    aim = AimPicture(None, "Kein Kamerabild – warte auf den Recorder", True)

    make_renderer(size=LANDSCAPE).draw(view, None, None, aim=aim)

    assert coloured[0] == (POWER, AMBER)


def test_e6_without_a_power_line_no_status_is_amber(make_renderer, coloured):
    view = View(service=ServiceView(lines=MAX_STATUS))

    make_renderer().draw(view, None, None)

    assert coloured and all(colour == OFF_WHITE for _, colour in coloured)


POWER_SINCE_BOOT = "Strom: Unterspannung seit dem Start, jetzt gedrosselt"


@pytest.mark.parametrize(
    "size", [(1080, 1920), (540, 960), (480, 800)], ids=str
)
@pytest.mark.parametrize("page", [None, ServicePage.WLAN], ids=["menu", "wlan"])
def test_e6_a_power_line_on_two_lines_is_amber_on_both(
    make_renderer, coloured, size, page
):
    lines = page_status(page, (POWER_SINCE_BOOT, *MAX_STATUS))
    view = View(service=ServiceView(lines=lines, entries=MENU, page=page))

    make_renderer(size=size).draw(view, None, None, wlan=LONGEST_PAGE)

    first, second, *rest = coloured
    assert first[1] == second[1] == AMBER
    assert f"{first[0]} {second[0]}" == POWER_SINCE_BOOT
    assert all(colour == OFF_WHITE for _, colour in rest)


def test_e6_throttling_by_heat_is_a_plain_line(make_renderer, coloured):
    view = View(service=ServiceView(lines=("Jetzt gedrosselt", *MAX_STATUS)))

    make_renderer().draw(view, None, None)

    assert ("Jetzt gedrosselt", OFF_WHITE) in coloured
    assert all(colour == OFF_WHITE for _, colour in coloured)


def test_e6_throttling_by_heat_is_dropped_for_room_like_other_status(
    make_renderer, choices, coloured
):
    lines = ("Jetzt gedrosselt", *MAX_STATUS * 2)

    draw_menu(make_renderer(size=(320, 240)), choices, lines, 0)

    # Like the other status lines, long before the camera lines.
    shown = [text for text, _ in coloured]
    assert not any(text.startswith(("Jetzt", "Frei:")) for text in shown)
    assert any(text.startswith("Letzte Aufnahme:") for text in shown)
