# All drawing shares one GPU renderer and its texture caches, so it stays
# in one module; the service screens are what to move out if it grows.
# pylint: disable=too-many-lines
"""Renderer: draws a View and a frame on the GPU, with vsync.

Everything visible, every alpha and every text comes from the View; this
module only draws it. Layout is in logical (visitor-facing) coordinates on
a render-target texture, which is copied rotated onto the physical screen.
"""

import logging
import math
import string
import textwrap
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pygame
from pygame._sdl2 import video

from zeitmaschine.core.events import Button
from zeitmaschine.core.scenes.format import Crop
from zeitmaschine.player.frames import Frame
from zeitmaschine.player.service import (
    KEPT_STATUS,
    KEY_TEST_EMPTY,
    KEY_TEST_TITLE,
    OPENING_HINT,
    OPENING_HINT_HEAD,
    OPENING_TEXT,
    POWER_STATUS,
    STATUS_DROPS,
    AimPicture,
    QrCode,
    WlanPage,
)
from zeitmaschine.player.transport import Direction
from zeitmaschine.player.view import (
    TIME_SEPARATOR,
    TITLE,
    Edge,
    LegendItem,
    Overlay,
    PreviewCard,
    ServiceDialog,
    ServicePage,
    ServiceView,
    Symbol,
    TimePart,
    View,
)

logger = logging.getLogger(__name__)

FONT_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"

BLACK = (0, 0, 0)
OFF_WHITE = (237, 232, 223)
AMBER = (255, 176, 0)
RED = (230, 40, 40)

# Text sizes as fractions of the logical height, readable from a few metres.
_TITLE_SIZE = 0.05
_DESCRIPTION_SIZE = 0.024
_SMALL_SIZE = 0.02
_TIME_SIZE = 0.028
_OVERLAY_TITLE_SIZE = 0.032
# The festival hint under the opening ring, of the shorter side: as large
# as a title on a landscape screen, still a few lines on a portrait one.
_HINT_SIZE = 0.05
_MIN_FONT_PX = 8
# Titles and descriptions may be long; they wrap, centred, within the margins.
_WRAPPED_STYLES = ("title", "description", "hint")
# The running time label: as "time", but with digits of equal width.
_CLOCK_STYLE = "clock"

_MARGIN = 0.06  # of the logical width
_BAND_HEIGHT = 0.18  # overlay backdrop, of the logical height
_BAND_DARKNESS = 0.75
_BAR_HEIGHT = 0.005
_BAR_TRACK_ALPHA = 0.3
_EDGE_WIDTH = 0.06  # the glow at a bound (O9), of the logical width
_EDGE_ALPHA = 0.85  # at the very edge, at full strength
_SYMBOL_SIZE = 0.03
# O10: the scene title at the top, centred, clear of the live dot.
_OVERLAY_TITLE_WIDTH = 0.7  # of the logical width
_OVERLAY_TITLE_LINES = 2
_LIVE_DOT_SIZE = 0.02  # diameter, of the logical height
_DISC_STEPS = 24
_CARD_DOT_SIZE = 0.5  # diameter, of the duration line's height
_SHADOW_ALPHA = 0.5
_PREVIEW_CENTRE = 0.45  # vertical centre of the card text, of the height
_LINE_GAP = 0.6  # between card lines, in units of the small text height
# A long service line (an error with a path) wraps, but may not push the
# lines below it off the screen.
_SERVICE_MAX_LINES = 3
# Line steps, in units of the text height; dense enough that status and
# menu fit one portrait screen.
_SERVICE_LINE_STEP = 1.15
_ROW_HEIGHT = 1.4  # menu rows and dialog buttons
# Where status and menu do not fit (a landscape or small screen), the
# status keeps the menu this many rows and the menu scrolls.
_MENU_MIN_ROWS = 3
# The arrow that says entries are hidden above or below, of the row height.
_SCROLL_HINT_SIZE = 0.3
_SCROLL_HINT_ALPHA = 0.5
_HIGHLIGHT_ALPHA = 0.2
_MARKER_WIDTH = 0.012  # amber mark of the selection, of the logical width
_UNSELECTED_ALPHA = 0.7
_SCREEN_DIM = 0.6  # behind the opening ring and the status over a picture
_DIALOG_DARKNESS = 0.92
_RING_RADIUS = 0.12  # of the logical width
_RING_WIDTH = 0.18  # of the ring's radius
_RING_STEPS = 72
_RING_TRACK_ALPHA = 0.3
_STALE_BORDER = 0.02  # amber frame of a stale camera picture, of the width
_QR_GAP = 0.05  # between two QR codes, of the logical width
# A QR code at most this much of the shorter side: a code across the whole
# screen makes a phone step back to get it into its camera's frame; this is
# about the size each of the hotspot's two codes has anyway.
_QR_MAX = 0.4
_WLAN_LINE_STEP = 1.3  # in units of the text height
# The legend at the bottom of the service screen: each button a lit disc
# with its symbol, as on the machine, then what it does now. In the menu's
# text size, so it reads from a step away.
_LEGEND_STYLE = "time"
_LEGEND_ICON = 1.25  # disc diameter, of the text height
_LEGEND_LINE_STEP = 1.2  # of the disc diameter
_LEGEND_ICON_GAP = 0.2  # between two discs, of the diameter
_LEGEND_TEXT_GAP = 0.35  # between the discs and their text, of the diameter
_LEGEND_ITEM_GAP = 1.0  # between two items, of the diameter
_LEGEND_ALPHA = 0.8  # of the text; the discs are as bright, but opaque
_LEGEND_DISC = tuple(round(c * _LEGEND_ALPHA) for c in OFF_WHITE)
_LEGEND_RULE_ALPHA = 0.3
_LEGEND_SYMBOL = 0.5  # symbol height, of the disc diameter

# Poppins has no ◀ ▶ ❚ → (they come out as boxes); the key test names the
# buttons with them, so they are drawn as look-alikes.
_GLYPH_FALLBACK = str.maketrans("◀▶❚→", "<>|›")

# Text textures kept, least recently used dropped first: at full speed
# the time label changes every refresh, and a service screen shows some
# forty texts at once.
_TEXT_CACHE_SIZE = 96


def wrap_lines(
    text: str,
    measure: Callable[[str], float],
    max_width: float,
    max_lines: int,
) -> list[str]:
    """text in at most max_lines lines no wider than max_width (O10).

    Breaks between words; measure gives a text's width. A word too wide
    for a line on its own, and the last line when text needs more lines,
    are cut and end in an ellipsis.
    """
    lines: list[str] = []
    for word in text.split():
        joined = f"{lines[-1]} {word}" if lines else word
        if lines and measure(joined) <= max_width:
            lines[-1] = joined
        else:
            lines.append(word)
    cut = len(lines) > max_lines
    lines = lines[:max_lines]
    for index, line in enumerate(lines):
        last = index == len(lines) - 1
        if measure(line) > max_width or (cut and last):
            lines[index] = _ellipsized(line, measure, max_width)
    return lines


def _ellipsized(
    line: str, measure: Callable[[str], float], max_width: float
) -> str:
    """line cut until it fits with an ellipsis after it."""
    while line and measure(f"{line}…") > max_width:
        line = line[:-1].rstrip()
    return f"{line}…"


def _equal_digits(
    font: pygame.font.Font, text: str, surface: pygame.Surface
) -> pygame.Surface:
    """text, rendered as surface, with each digit centred in a cell of the
    widest digit's width: in Poppins a 1 is half as wide as a 0, and a
    running time would jump sideways."""
    cell = max(font.size(digit)[0] for digit in string.digits)
    edges = [font.size(text[:end])[0] for end in range(len(text) + 1)]
    pieces = []
    width = 0
    for char, left, right in zip(text, edges, edges[1:]):
        space = cell if char in string.digits else right - left
        x = width + (space - (right - left)) // 2
        pieces.append((x, pygame.Rect(left, 0, right - left, surface.height)))
        width += space
    spaced = pygame.Surface((max(1, width), surface.height), pygame.SRCALPHA)
    for x, area in pieces:
        spaced.blit(surface, (x, 0), area)
    return spaced


class _WholeWrapper(textwrap.TextWrapper):
    """Wraps a name, address or password: between words, and a word too
    long for a line where it reaches the margin, but not right after a
    hyphen, which could then be taken for part of the word or not; the
    hyphen starts the next line instead."""

    def __init__(self, width: int) -> None:
        super().__init__(width, break_on_hyphens=False)

    def _handle_long_word(self, reversed_chunks, cur_line, cur_len, width):
        chunk = reversed_chunks[-1]
        end = max(width - cur_len, 1)
        cut = end
        while cut > 0 and chunk[cut - 1] == "-":
            cut -= 1
        if cut == 0:
            if cur_line:
                return  # the word starts the next line
            cut = end  # a word of hyphens only
        cur_line.append(chunk[:cut])
        reversed_chunks[-1] = chunk[cut:]


# One part of a legend line: discs of these buttons, then this text.
_LegendPiece = tuple[tuple[Button, ...], str]


@dataclass(frozen=True)
class DisplayConfig:
    """The physical display and how pictures are turned onto it.

    rotation turns the logical picture onto the panel, frame_rotation turns
    recorded frames into the logical picture; both clockwise in degrees,
    0/90/180/270.
    """

    size: tuple[int, int]
    fullscreen: bool = False
    rotation: int = 0
    frame_rotation: int = 0
    font_dir: Path = FONT_DIR
    font: str = "Poppins-Regular.ttf"


def _check_rotations(config: DisplayConfig) -> None:
    if config.rotation % 90 or config.frame_rotation % 90:
        raise ValueError("rotations must be multiples of 90 degrees")


def _logical_size(config: DisplayConfig) -> tuple[int, int]:
    """The picture's size before it is turned onto the panel."""
    width, height = config.size
    return (height, width) if config.rotation % 180 else (width, height)


class Renderer:  # pylint: disable=too-many-instance-attributes
    """Owns the window; draw() then present() once per displayed frame."""

    def __init__(self, config: DisplayConfig) -> None:
        _check_rotations(config)
        self._config = config
        width, height = config.size
        pygame.display.init()
        pygame.font.init()
        self._window = pygame.Window(
            TITLE, size=config.size, fullscreen=config.fullscreen
        )
        self._renderer = video.Renderer(
            self._window, vsync=True, target_texture=True
        )
        self._renderer.draw_blend_mode = pygame.BLENDMODE_BLEND
        # The picture before it is turned onto the screen.
        self._logical = _logical_size(config)
        self._fonts = self._load_fonts()
        self._canvas = self._new_canvas()
        self._backdrop = self._gradient()
        self._edge_glow = self._glow()
        self._frame: Frame | None = None
        self._frame_texture: video.Texture | None = None
        self._texts: OrderedDict[
            tuple[str, str, tuple[int, int, int]], video.Texture
        ] = OrderedDict()
        # The last overlay title and its lines (O10): wrapping measures
        # every word, too much for every refresh.
        self._title_lines: tuple[str, list[str]] | None = None
        # The QR codes on screen, by payload.
        self._qr_textures: dict[str, video.Texture] = {}
        # The status lines last wrapped and the parts of each: they change
        # at most every few seconds, but are drawn every refresh.
        self._wrapped: tuple[tuple[str, ...], list[list[str]]] = ((), [])
        # The first menu entry on screen, where the menu scrolls.
        self._menu_first = 0
        # The legend last laid out and its lines.
        self._legend_lines: tuple[
            tuple[LegendItem, ...], list[list[_LegendPiece]]
        ] = ((), [])
        # The WLAN view last wrapped, its lines and its note wrapped.
        self._wlan_wrapped: tuple[WlanPage | None, list[str], list[str]] = (
            None,
            [],
            [],
        )
        logger.info(
            "display %dx%d, rotation %d, frame rotation %d, fullscreen %s",
            width,
            height,
            config.rotation,
            config.frame_rotation,
            config.fullscreen,
        )

    def turn(self, rotation: int, frame_rotation: int) -> None:
        """Turn the picture onto the screen and the frames anew, from the
        next draw on; as DisplayConfig, which keeps the rest."""
        config = replace(
            self._config, rotation=rotation, frame_rotation=frame_rotation
        )
        _check_rotations(config)
        if config == self._config:
            return
        self._config = config
        logical = _logical_size(config)
        if logical != self._logical:
            # Fonts are sized by the picture's height, wrapping by its
            # width: everything laid out goes.
            self._logical = logical
            self._fonts = self._load_fonts()
            self._canvas = self._new_canvas()
            self._texts.clear()
            self._title_lines = None
            self._wrapped = ((), [])
            self._legend_lines = ((), [])
            self._wlan_wrapped = (None, [], [])
        logger.info(
            "turned: rotation %d, frame rotation %d", rotation, frame_rotation
        )

    def draw(
        self,
        view: View,
        frame: Frame | None,
        crop: Crop | None,
        *,
        aim: AimPicture | None = None,
        wlan: WlanPage | None = None,
    ) -> None:
        """Draw the view into the back buffer; frame and crop of its scene.

        aim and wlan are the content of those service views, None until
        the background thread made it.
        """
        renderer = self._renderer
        renderer.target = self._canvas
        renderer.draw_color = BLACK
        renderer.clear()
        if view.service is not None:
            self._draw_service(view.service, aim, wlan)
        elif view.empty:
            width, height = self._logical
            self._text("title", TITLE, 1.0, center=(width / 2, height / 2))
        else:
            if frame is not None:
                self._draw_frame(frame, crop or Crop())
            if view.dim > 0:
                self._fill((0, 0, *self._logical), BLACK, view.dim)
            if view.preview is not None and view.preview.alpha > 0:
                self._draw_preview(view.preview)
            if view.overlay is not None:
                self._draw_overlay(view.overlay)
            if view.edge is not None:
                self._draw_edge(view.edge)
        if view.live_dot and view.service is None:
            self._draw_live_dot()
        if view.service_opening is not None:
            self._draw_opening(view.service_opening)
        renderer.target = None
        renderer.draw_color = BLACK
        renderer.clear()
        width, height = self._config.size
        logical_w, logical_h = self._logical
        self._canvas.draw(
            dstrect=(
                (width - logical_w) / 2,
                (height - logical_h) / 2,
                logical_w,
                logical_h,
            ),
            angle=self._config.rotation,
        )

    def present(self) -> None:
        """Show the drawn frame; waits for vsync."""
        self._renderer.present()

    def to_surface(self) -> pygame.Surface:
        """The physical screen as drawn; call after draw, before present."""
        return self._renderer.to_surface()

    def close(self) -> None:
        """Free the textures, the GPU renderer and the window."""
        self._texts.clear()
        self._qr_textures.clear()
        self._frame = None
        self._frame_texture = None
        # Textures before their renderer, the renderer before its window.
        del self._canvas, self._backdrop, self._edge_glow, self._renderer
        self._window.destroy()

    def _new_canvas(self) -> video.Texture:
        """The render target the picture is drawn into, then turned."""
        return video.Texture(
            self._renderer,
            self._logical,
            target=True,
            scale_quality=video.SCALEQUALITY_LINEAR,
        )

    def _load_fonts(self) -> dict[str, pygame.font.Font]:
        config = self._config
        height = self._logical[1]
        styles = {
            "title": _TITLE_SIZE,
            "description": _DESCRIPTION_SIZE,
            "small": _SMALL_SIZE,
            "time": _TIME_SIZE,
            _CLOCK_STYLE: _TIME_SIZE,
            "overlay_title": _OVERLAY_TITLE_SIZE,
            "hint": _HINT_SIZE * min(self._logical) / height,
        }
        path = config.font_dir / config.font
        if not path.is_file():
            raise FileNotFoundError(f"font file not found: {path}")
        fonts = {}
        for name, size in styles.items():
            font = pygame.font.Font(
                path, max(_MIN_FONT_PX, round(size * height))
            )
            if name in _WRAPPED_STYLES:
                font.align = pygame.FONT_CENTER
            fonts[name] = font
        return fonts

    def _gradient(self) -> video.Texture:
        """Black from transparent at the top to dark at the bottom."""
        steps = 64
        surface = pygame.Surface((1, steps), pygame.SRCALPHA)
        ramp = np.linspace(0, 1, steps) ** 1.5 * _BAND_DARKNESS * 255
        pygame.surfarray.pixels_alpha(surface)[0, :] = ramp.astype(np.uint8)
        texture = video.Texture(
            self._renderer,
            (1, steps),
            scale_quality=video.SCALEQUALITY_LINEAR,
        )
        texture.update(surface)
        texture.blend_mode = pygame.BLENDMODE_BLEND
        return texture

    def _glow(self) -> video.Texture:
        """Amber, strong at the left end, fading out to the right (O9)."""
        steps = 64
        surface = pygame.Surface((steps, 1), pygame.SRCALPHA)
        surface.fill(AMBER)
        # Eased, so the glow has no visible inner edge.
        ramp = (1 - np.linspace(0, 1, steps)) ** 2 * 255
        pygame.surfarray.pixels_alpha(surface)[:, 0] = ramp.astype(np.uint8)
        texture = video.Texture(
            self._renderer,
            (steps, 1),
            scale_quality=video.SCALEQUALITY_LINEAR,
        )
        texture.update(surface)
        texture.blend_mode = pygame.BLENDMODE_BLEND
        return texture

    def _draw_frame(self, frame: Frame, crop: Crop) -> None:
        if frame is not self._frame:
            texture = self._frame_texture
            if texture is None or (texture.width, texture.height) != (
                frame.width,
                frame.height,
            ):
                texture = video.Texture(
                    self._renderer,
                    (frame.width, frame.height),
                    streaming=True,
                    scale_quality=video.SCALEQUALITY_LINEAR,
                )
                self._frame_texture = texture
            texture.update(
                pygame.image.frombuffer(
                    frame.pixels, (frame.width, frame.height), "RGB"
                )
            )
            self._frame = frame
        # The crop is in recorded pixels, before the frame is turned; the
        # frame may be decoded smaller. Rounding up drops a decoded pixel
        # that is part inset.
        left = min(math.ceil(crop.left * frame.scale), frame.width - 1)
        top = min(math.ceil(crop.top * frame.scale), frame.height - 1)
        src_w = max(1, frame.width - math.ceil(crop.right * frame.scale) - left)
        src_h = max(
            1, frame.height - math.ceil(crop.bottom * frame.scale) - top
        )
        turned = self._config.frame_rotation % 180
        width, height = self._logical
        # Cover the screen; the render target cuts the excess, centred (O1).
        scale = max(
            width / (src_h if turned else src_w),
            height / (src_w if turned else src_h),
        )
        dst_w, dst_h = src_w * scale, src_h * scale
        self._frame_texture.draw(
            srcrect=(left, top, src_w, src_h),
            dstrect=((width - dst_w) / 2, (height - dst_h) / 2, dst_w, dst_h),
            angle=self._config.frame_rotation,
        )

    def _draw_preview(self, card: PreviewCard) -> None:
        width, height = self._logical
        lines = [("small", card.position_text), ("title", card.title)]
        if card.description:
            lines.append(("description", card.description))
        if card.duration_text:
            lines.append(("small", card.duration_text))
        textures = [self._text_texture(style, text) for style, text in lines]
        gap = self._fonts["small"].get_height() * _LINE_GAP
        total = sum(texture.height for texture in textures)
        top = height * _PREVIEW_CENTRE - (total + gap * len(lines)) / 2
        for texture in textures:
            rect = self._blit(texture, card.alpha, midtop=(width / 2, top))
            top += texture.height + gap
        if card.live_dot and card.duration_text:
            # After "live", the last line: centred text keeps its place.
            radius = rect.height * _CARD_DOT_SIZE / 2
            centre = (rect.right + 2 * radius, rect.centery)
            self._disc(centre, radius, RED, card.alpha)

    def _draw_overlay(self, overlay: Overlay) -> None:
        width, height = self._logical
        band_alpha = overlay.alpha if overlay.band else 0.0
        if band_alpha > 0:
            band = height * _BAND_HEIGHT
            self._backdrop.alpha = round(255 * band_alpha)
            self._backdrop.draw(dstrect=(0, height - band, width, band))
        # O4, O10: without the band a shadow keeps the elements readable
        # over a bright frame.
        shade = 1.0 - band_alpha
        margin = width * _MARGIN
        if overlay.progress is None:
            # Without the bar the row moves down to where the bar was.
            row_bottom = height - margin
        else:
            bar_h = max(2.0, height * _BAR_HEIGHT)
            bar_y = height - margin - bar_h
            if overlay.progress_alpha > 0:
                self._draw_bar(
                    overlay.progress, overlay.progress_alpha, bar_y, bar_h
                )
            row_bottom = bar_y - margin / 2
        size = height * _SYMBOL_SIZE
        top = row_bottom - size
        if overlay.symbol_alpha > 0:
            alpha = overlay.symbol_alpha
            if shade > 0:
                offset = max(1.0, size / 12)
                self._symbol(
                    overlay.symbol,
                    margin + offset,
                    top + offset,
                    size,
                    alpha * _SHADOW_ALPHA * shade,
                    colour=BLACK,
                )
            self._symbol(overlay.symbol, margin, top, size, alpha)
        self._draw_time(
            overlay.time_parts, (width - margin, row_bottom - size / 2), shade
        )
        if overlay.title is not None and overlay.title_alpha > 0:
            # At the top, never over the band: always with its shadow.
            self._draw_title(overlay.title, overlay.title_alpha)

    def _draw_bar(
        self, progress: float, alpha: float, bar_y: float, bar_h: float
    ) -> None:
        width = self._logical[0]
        self._fill(
            (0, bar_y, width, bar_h), OFF_WHITE, alpha * _BAR_TRACK_ALPHA
        )
        progress = min(max(progress, 0.0), 1.0)
        self._fill((0, bar_y, width * progress, bar_h), OFF_WHITE, alpha)

    def _draw_time(
        self,
        parts: tuple[TimePart, ...],
        midright: tuple[float, float],
        shade: float,
    ) -> None:
        """O6, O10: the parts right-aligned, each at its own alpha; a
        separator at the fainter of its two neighbours'."""
        right, centre_y = midright
        later: TimePart | None = None
        for part in reversed(parts):
            if later is not None:
                rect = self._shaded_text(
                    _CLOCK_STYLE,
                    TIME_SEPARATOR,
                    min(part.alpha, later.alpha),
                    shade,
                    midright=(right, centre_y),
                )
                right = rect.left
            rect = self._shaded_text(
                _CLOCK_STYLE,
                part.text,
                part.alpha,
                shade,
                midright=(right, centre_y),
            )
            right, later = rect.left, part

    def _draw_title(self, title: str, alpha: float) -> None:
        """O10: top centre, in at most _OVERLAY_TITLE_LINES lines."""
        width = self._logical[0]
        if self._title_lines is None or self._title_lines[0] != title:
            font = self._fonts["overlay_title"]
            lines = wrap_lines(
                title.translate(_GLYPH_FALLBACK),
                lambda text: font.size(text)[0],
                width * _OVERLAY_TITLE_WIDTH,
                _OVERLAY_TITLE_LINES,
            )
            self._title_lines = (title, lines)
        top = width * _MARGIN
        for line in self._title_lines[1]:
            rect = self._shaded_text(
                "overlay_title", line, alpha, 1.0, midtop=(width / 2, top)
            )
            top = rect.bottom

    def _shaded_text(
        self, style: str, text: str, alpha: float, shade: float, **anchor
    ) -> pygame.Rect:
        """text, over a shadow of strength shade (0 none, 1 full)."""
        texture = self._text_texture(style, text)
        rect = texture.get_rect(**anchor)
        if shade > 0:
            offset = max(1, round(rect.height / 16))
            self._blit(
                self._text_texture(style, text, BLACK),
                alpha * _SHADOW_ALPHA * shade,
                topleft=(rect.x + offset, rect.y + offset),
            )
        return self._blit(texture, alpha, topleft=rect.topleft)

    def _draw_edge(self, edge: Edge) -> None:
        """O9: right for the end, left for the start, as visitors see it."""
        width, height = self._logical
        glow_w = width * _EDGE_WIDTH
        right = edge.side is Direction.FORWARD
        self._edge_glow.alpha = round(
            255 * _EDGE_ALPHA * min(max(edge.strength, 0.0), 1.0)
        )
        # The glow is the same top to bottom, so half a turn mirrors it;
        # flip_x had no effect here (pygame-ce 2.5.8, render target).
        self._edge_glow.draw(
            dstrect=(width - glow_w if right else 0, 0, glow_w, height),
            angle=180 if right else 0,
        )

    def _draw_live_dot(self) -> None:
        """O8: top left, across from the pause symbol."""
        width, height = self._logical
        radius = height * _LIVE_DOT_SIZE / 2
        margin = width * _MARGIN
        x, y = margin + radius, margin + radius
        shadow = max(1.0, radius / 6)
        self._disc((x + shadow, y + shadow), radius, BLACK, _SHADOW_ALPHA)
        self._disc((x, y), radius, RED, 1.0)

    def _draw_service(
        self,
        service: ServiceView,
        aim: AimPicture | None,
        wlan: WlanPage | None,
    ) -> None:
        """E6: status lines on top, below them the menu, a dialog over it
        or a view in its place. The director chose the lines for the page
        (page_status); only the menu's are fitted to the room."""
        wrapped = self._status_parts(service.lines)
        parts = [part for line in wrapped for part in line]
        warn = self._power_parts(service.lines, wrapped)
        # Everything else ends above the legend.
        bottom = self._logical[1] - self._legend_height(service.legend)
        if service.page is ServicePage.AIM:
            self._draw_aim(parts, aim, bottom, warn)
            self._draw_legend(service.legend)
            return
        if service.page is None:
            parts = self._menu_status(service, wrapped, bottom)
        top = self._draw_status(parts, warn=warn)
        if parts:
            top += self._margin_y()
        if service.page is ServicePage.KEY_TEST:
            self._draw_key_test(service.keys, top, bottom)
        elif service.page is ServicePage.WLAN:
            self._draw_wlan(wlan, top, bottom)
        else:
            if service.title:
                top = self._draw_menu_title(service.title, top)
            self._draw_menu(service.entries, service.selected, top, bottom)
            if service.dialog is not None:
                self._draw_dialog(service.dialog, bottom)
        self._draw_legend(service.legend)

    def _status_parts(self, lines: tuple[str, ...]) -> list[list[str]]:
        """Each status line wrapped; turn() forgets them when the width
        changes, so otherwise the lines alone decide."""
        if self._wrapped[0] != lines:
            self._wrapped = (
                lines,
                [self._wrap("small", line) for line in lines],
            )
        return self._wrapped[1]

    def _status_step(self) -> float:
        return self._fonts["small"].get_height() * _SERVICE_LINE_STEP

    def _row_height(self) -> float:
        return self._fonts["time"].get_height() * _ROW_HEIGHT

    def _margin_y(self) -> float:
        """Above and below the service screen's status: of the shorter
        side, as the margins are of the width on the portrait screen it was
        laid out for; a landscape screen would lose a fifth of its height."""
        return min(self._logical) * _MARGIN

    def _draw_status(
        self, parts: list[str], dim: bool = False, warn: int = 0
    ) -> float:
        """The wrapped status lines from the top; returns where they end.

        dim darkens the screen behind them, for a picture under them; the
        first warn parts, the power line's, are amber.
        """
        width, _ = self._logical
        margin = width * _MARGIN
        margin_y = self._margin_y()
        step = self._status_step()
        if dim:
            self._fill(
                (0, 0, width, 2 * margin_y + len(parts) * step),
                BLACK,
                _SCREEN_DIM,
            )
        top = margin_y
        for index, part in enumerate(parts):
            colour = AMBER if index < warn else OFF_WHITE
            texture = self._text_texture("small", part, colour)
            self._blit(texture, 1.0, topleft=(margin, top))
            top += step
        return top

    def _fit(self, style: str, wrap: Callable[[int], list[str]]) -> list[str]:
        """The lines wrap(columns) gives for the most columns at which all
        lie within the margins. It starts from the width of a 0, about the
        widest an average text gets; only wider text needs a second try."""
        font = self._fonts[style]
        width = self._logical[0] * (1 - 2 * _MARGIN)
        columns = max(1, int(width / font.size("0")[0]))
        lines = wrap(columns)
        while columns > 1 and any(
            font.size(line.translate(_GLYPH_FALLBACK))[0] > width
            for line in lines
        ):
            columns -= 1
            lines = wrap(columns)
        return lines

    def _wrap(self, style: str, text: str) -> list[str]:
        """text cut into lines within the margins, at most
        _SERVICE_MAX_LINES."""
        return self._fit(
            style,
            lambda columns: textwrap.wrap(
                text,
                columns,
                max_lines=_SERVICE_MAX_LINES,
                placeholder=" …",
            ),
        )

    def _menu_status(
        self, service: ServiceView, wrapped: list[list[str]], bottom: float
    ) -> list[str]:
        """The status parts above the menu. The menu comes first: lines are
        dropped in the order of STATUS_DROPS until all entries fit, but not
        KEPT_STATUS; where that is not enough the menu scrolls instead,
        and the status leaves it at least _MENU_MIN_ROWS rows. bottom is
        where the legend starts. A submenu's title takes a row more."""
        count = len(service.entries)
        title = 1 if service.title else 0
        room = self._menu_status_room(count + title, bottom)
        kept = self._kept_status(service.lines, wrapped, room, STATUS_DROPS)
        if len(kept) <= room:
            return kept
        rows = min(count, _MENU_MIN_ROWS) + title
        room = self._menu_status_room(rows, bottom)
        return self._fitted_status(service.lines, wrapped, room)

    def _menu_status_room(self, rows: int, bottom: float) -> int:
        """How many status parts leave the menu rows rows above bottom."""
        # The margins above and below the status and below the menu.
        free = bottom - 3 * self._margin_y()
        free -= rows * self._row_height()
        return max(0, int(free // self._status_step()))

    def _draw_menu_title(self, title: str, top: float) -> float:
        """A submenu's name in a row above its entries, flush with their
        highlight and brighter than them, a faint rule below; returns
        where the entries start."""
        width, _ = self._logical
        margin = width * _MARGIN
        row_h = self._row_height()
        self._text("time", title, 1.0, midleft=(margin, top + row_h / 2))
        rule = max(1.0, row_h / 30)
        self._fill(
            (margin, top + row_h - rule, width - 2 * margin, rule),
            OFF_WHITE,
            _LEGEND_RULE_ALPHA,
        )
        return top + row_h

    def _draw_menu(
        self, entries: tuple[str, ...], selected: int, top: float, bottom: float
    ) -> None:
        """The entries from top down to bottom; those that do not fit are
        scrolled out of sight, an arrow on the outermost row shown says
        where."""
        width, _ = self._logical
        margin = width * _MARGIN
        row_h = self._row_height()
        room = max(1, int((bottom - self._margin_y() - top) // row_h))
        first = self._menu_window(len(entries), selected, room)
        shown = entries[first : first + room]
        rows = []
        for index, entry in enumerate(shown, start=first):
            row = (margin, top, width - 2 * margin, row_h)
            self._choice(row, entry, index == selected, left=margin / 2)
            rows.append(row)
            top += row_h
        if first > 0:
            self._scroll_hint(rows[0], up=True)
        if first + len(shown) < len(entries):
            self._scroll_hint(rows[-1], up=False)

    def _menu_window(self, count: int, selected: int, room: int) -> int:
        """The first of count entries shown in room rows. The window moves
        only when the selection would leave it, and then keeps the next
        entry beyond the selection in sight while there is one."""
        if count <= room:
            first = 0
        else:
            context = 1 if room >= 3 else 0
            first = min(self._menu_first, selected - context)
            first = max(first, selected + context - room + 1)
            first = min(max(first, 0), count - room)
        self._menu_first = first
        return first

    def _scroll_hint(
        self, row: tuple[float, float, float, float], up: bool
    ) -> None:
        """A small dimmed arrow at the right end of row; drawn, as the
        font has no ▲ ▼."""
        x, y, w, h = row
        size = h * _SCROLL_HINT_SIZE
        centre_x = x + w - h / 2
        top, bottom = y + (h - size) / 2, y + (h + size) / 2
        tip, base = (top, bottom) if up else (bottom, top)
        self._set_colour(OFF_WHITE, _SCROLL_HINT_ALPHA)
        self._renderer.fill_triangle(
            (centre_x, tip), (centre_x - size, base), (centre_x + size, base)
        )

    def _draw_dialog(self, dialog: ServiceDialog, bottom: float) -> None:
        """The question in a box in the middle above bottom, its buttons
        below it."""
        width, _ = self._logical
        pad = width * _MARGIN / 2
        question = self._text_texture("description", dialog.question)
        button_h = self._row_height()
        box_h = question.height + button_h + 3 * pad
        box_y = (bottom - box_h) / 2
        box = (pad, box_y, width - 2 * pad, box_h)
        self._fill(box, BLACK, _DIALOG_DARKNESS)
        self._outline(box, 1.0)
        self._blit(question, 1.0, midtop=(width / 2, box_y + pad))
        row = (2 * pad, box_y + 2 * pad + question.height, width - 4 * pad)
        self._draw_buttons(dialog, row, button_h, pad)

    def _draw_buttons(
        self,
        dialog: ServiceDialog,
        row: tuple[float, float, float],
        height: float,
        gap: float,
    ) -> None:
        """Side by side across row (left, top, width)."""
        left, top, row_w = row
        count = len(dialog.buttons)
        button_w = (row_w - (count - 1) * gap) / count
        for index, label in enumerate(dialog.buttons):
            button = (left + index * (button_w + gap), top, button_w, height)
            selected = index == dialog.selected
            if not selected:
                self._outline(button, _UNSELECTED_ALPHA)
            self._choice(button, label, selected)

    def _draw_key_test(
        self, keys: tuple[str, ...], top: float, bottom: float
    ) -> None:
        """Title and the last keys pressed, as many of the newest as fit
        above bottom; how it closes is the legend's to say."""
        width, _ = self._logical
        margin = width * _MARGIN
        rect = self._text("title", KEY_TEST_TITLE, 1.0, midtop=(width / 2, top))
        top = rect.bottom + margin
        row_h = self._row_height()
        if not keys:
            self._text("time", KEY_TEST_EMPTY, 1.0, midtop=(width / 2, top))
        room = max(1, int((bottom - self._margin_y() - top) // row_h))
        keys = keys[-room:]
        for index, name in enumerate(keys):
            row = (margin, top, width - 2 * margin, row_h)
            self._choice(row, name, index == len(keys) - 1)  # newest lit
            top += row_h

    def _draw_aim(
        self,
        parts: list[str],
        aim: AimPicture | None,
        bottom: float,
        warn: int = 0,
    ) -> None:
        """E6: the camera picture fills the screen, the status over it
        darkened; its age or why there is none above bottom, and the band
        darkened to the foot of the screen, behind the legend too."""
        width, height = self._logical
        margin = width * _MARGIN
        if aim is not None and aim.frame is not None:
            self._draw_frame(aim.frame, Crop())
        if aim is not None and aim.stale:
            border = width * _STALE_BORDER
            for rect in (
                (0, 0, width, border),
                (0, height - border, width, border),
                (0, 0, border, height),
                (width - border, 0, border, height),
            ):
                self._fill(rect, AMBER, 1.0)
        self._draw_status(parts, dim=True, warn=warn)
        if aim is None:
            if bottom < height:
                self._fill(
                    (0, bottom, width, height - bottom), BLACK, _SCREEN_DIM
                )
            return
        textures = [
            self._text_texture("time", part)
            for part in self._wrap("time", aim.text)
        ]
        band_h = sum(texture.height for texture in textures) + 2 * margin
        top = bottom - band_h
        self._fill((0, top, width, height - top), BLACK, _SCREEN_DIM)
        top += margin
        for texture in textures:
            self._blit(texture, 1.0, midtop=(width / 2, top))
            top += texture.height

    @staticmethod
    def _kept_status(
        lines: tuple[str, ...],
        wrapped: list[list[str]],
        room: int,
        drops: tuple[str, ...],
    ) -> list[str]:
        """The status parts left once whole lines are dropped, in the order
        of drops, until they fit room or drops runs out."""
        kept = list(zip(lines, wrapped))
        for start in drops:
            if sum(len(parts) for _, parts in kept) <= room:
                break
            kept = [line for line in kept if not line[0].startswith(start)]
        return [part for _, parts in kept for part in parts]

    def _fitted_status(
        self, lines: tuple[str, ...], wrapped: list[list[str]], room: int
    ) -> list[str]:
        """At most room status parts: whole lines are dropped in the order
        of STATUS_DROPS, then KEPT_STATUS, then cut off at room. The power
        line stays even beyond room: it is first, and neither names it."""
        room = max(room, self._power_parts(lines, wrapped))
        drops = (*STATUS_DROPS, *KEPT_STATUS)
        return self._kept_status(lines, wrapped, room, drops)[:room]

    @staticmethod
    def _power_parts(lines: tuple[str, ...], wrapped: list[list[str]]) -> int:
        """How many parts the power line of an under-voltage has, 0
        without one; it is always the first line (E6)."""
        if lines and lines[0].startswith(POWER_STATUS):
            return len(wrapped[0])
        return 0

    def _wlan_parts(self, wlan: WlanPage) -> tuple[list[str], list[str]]:
        """The WLAN view's lines and its note, wrapped within the margins
        and never cut short: a password or address must show whole."""
        if self._wlan_wrapped[0] is not wlan:
            lines = self._fit(
                "time",
                lambda columns: [
                    part
                    for line in wlan.lines
                    for part in _WholeWrapper(columns).wrap(line)
                ],
            )
            note = self._fit(
                "small", lambda columns: _WholeWrapper(columns).wrap(wlan.note)
            )
            self._wlan_wrapped = (wlan, lines, note)
        return self._wlan_wrapped[1], self._wlan_wrapped[2]

    def _draw_wlan(
        self, wlan: WlanPage | None, top: float, bottom: float
    ) -> None:
        """E8: mode, name, address (and password); the QR codes below in
        the room down to their captions above bottom, but no larger than
        _QR_MAX of the shorter side."""
        if wlan is None:
            return
        width, _ = self._logical
        margin = width * _MARGIN
        top = self._draw_wlan_lines(wlan, top)
        gap = width * _QR_GAP
        count = max(len(wlan.codes), 1)
        cell = (width - 2 * margin - (count - 1) * gap) / count
        # Room below for the captions: _draw_qr's gap, a line, a margin.
        bottom -= margin / 3 + self._fonts["small"].get_height() + margin / 2
        side = min(cell, bottom - top, min(self._logical) * _QR_MAX)
        textures = {}
        for index, code in enumerate(wlan.codes):
            texture = self._qr_textures.get(code.payload) or self._qr(code)
            textures[code.payload] = texture
            left = margin + index * (cell + gap)
            self._draw_qr(texture, code.caption, (left, top, cell, side))
        self._qr_textures = textures

    def _draw_wlan_lines(self, wlan: WlanPage, top: float) -> float:
        """The lines and the note under them, the IP address under the
        .local name; returns where the codes start."""
        margin = self._logical[0] * _MARGIN
        lines, note = self._wlan_parts(wlan)
        step = self._fonts["time"].get_height() * _WLAN_LINE_STEP
        for part in lines:
            self._text("time", part, 1.0, topleft=(margin, top))
            top += step
        codes_top = top + margin
        step = self._fonts["small"].get_height() * _WLAN_LINE_STEP
        for part in note:
            self._text("small", part, 1.0, topleft=(margin, top))
            top += step
        # The note takes the margin above the codes, as far as it goes.
        return max(codes_top, top + margin / 3) if note else codes_top

    def _draw_qr(
        self,
        texture: video.Texture,
        caption: str,
        cell: tuple[float, float, float, float],
    ) -> tuple[pygame.Rect, pygame.Rect]:
        """A code centred atop cell (left, top, width, height), its caption
        under the cell; returns the rects of both."""
        left, top, width, height = cell
        # Whole screen pixels per module keep the code sharp.
        size = max(1, int(min(width, height) // texture.width)) * texture.width
        code = pygame.Rect(left + (width - size) / 2, top, size, size)
        texture.draw(dstrect=code)
        # Under the cell, so captions under codes of other sizes line up.
        caption_top = top + height + self._logical[0] * _MARGIN / 3
        return code, self._text(
            "small", caption, 1.0, midtop=(left + width / 2, caption_top)
        )

    def _qr(self, code: QrCode) -> video.Texture:
        """A texture of one pixel per module, made once per payload."""
        # Dark modules on off-white, as the quiet zone needs light.
        pixels = np.where(code.modules[..., None], BLACK, OFF_WHITE)
        surface = pygame.surfarray.make_surface(
            pixels.astype(np.uint8).swapaxes(0, 1)
        )
        texture = video.Texture(
            self._renderer,
            surface.get_size(),
            scale_quality=video.SCALEQUALITY_NEAREST,
        )
        texture.update(surface)
        return texture

    def _legend_icon(self) -> float:
        """The diameter of a button's disc in the legend."""
        return self._fonts[_LEGEND_STYLE].get_height() * _LEGEND_ICON

    def _legend_height(self, legend: tuple[LegendItem, ...]) -> float:
        """From the top of the legend to the foot of the screen: its lines
        and the margin below them; the gap above is the margin that ended
        the screen without one."""
        if not legend:
            return 0.0
        step = self._legend_icon() * _LEGEND_LINE_STEP
        return len(self._legend_layout(legend)) * step + self._margin_y()

    def _piece_width(self, piece: _LegendPiece) -> float:
        buttons, text = piece
        diameter = self._legend_icon()
        width = 0.0
        if buttons:
            width = diameter * (
                len(buttons) + (len(buttons) - 1) * _LEGEND_ICON_GAP
            )
        if text:
            font = self._fonts[_LEGEND_STYLE]
            width += font.size(text.translate(_GLYPH_FALLBACK))[0]
            if buttons:
                width += diameter * _LEGEND_TEXT_GAP
        return width

    def _legend_layout(
        self, legend: tuple[LegendItem, ...]
    ) -> list[list[_LegendPiece]]:
        """The legend in lines within the margins, items never split. An
        item too wide for a line of its own loses its text, the discs
        alone still say which buttons; text without discs wraps."""
        if self._legend_lines[0] == legend:
            return self._legend_lines[1]
        room = self._logical[0] * (1 - 2 * _MARGIN)
        font = self._fonts[_LEGEND_STYLE]
        pieces: list[_LegendPiece] = []
        for item in legend:
            piece = (item.buttons, item.text)
            if self._piece_width(piece) <= room:
                pieces.append(piece)
            elif item.buttons:
                pieces.append((item.buttons, ""))
            else:
                words = len(item.text.split())
                pieces.extend(
                    ((), line)
                    for line in wrap_lines(
                        item.text.translate(_GLYPH_FALLBACK),
                        lambda text: font.size(text)[0],
                        room,
                        words,
                    )
                )
        gap = self._legend_icon() * _LEGEND_ITEM_GAP
        lines: list[list[_LegendPiece]] = []
        used = 0.0
        for piece in pieces:
            width = self._piece_width(piece)
            if lines and used + gap + width <= room:
                lines[-1].append(piece)
                used += gap + width
            else:
                lines.append([piece])
                used = width
        self._legend_lines = (legend, lines)
        return lines

    def _draw_legend(self, legend: tuple[LegendItem, ...]) -> None:
        """E6: what the buttons do now, at the foot of the screen, each
        line centred, a faint rule above."""
        if not legend:
            return
        width, height = self._logical
        margin = width * _MARGIN
        diameter = self._legend_icon()
        step = diameter * _LEGEND_LINE_STEP
        top = height - self._legend_height(legend)
        rule = max(1.0, diameter / 24)
        # Nearer the legend than to what ends above it: the WLAN captions
        # end only half a margin above the legend.
        self._fill(
            (
                margin,
                top - self._margin_y() / 4 - rule / 2,
                width - 2 * margin,
                rule,
            ),
            OFF_WHITE,
            _LEGEND_RULE_ALPHA,
        )
        for line in self._legend_layout(legend):
            self._draw_legend_line(line, top + step / 2)
            top += step

    def _draw_legend_line(
        self, line: list[_LegendPiece], centre_y: float
    ) -> None:
        """One legend line, centred across the screen."""
        diameter = self._legend_icon()
        gap = diameter * _LEGEND_ITEM_GAP
        used = sum(self._piece_width(piece) for piece in line)
        x = (self._logical[0] - used - gap * (len(line) - 1)) / 2
        for buttons, text in line:
            for button in buttons:
                self._button_icon(button, (x + diameter / 2, centre_y))
                x += diameter * (1 + _LEGEND_ICON_GAP)
            if buttons:
                x += diameter * (_LEGEND_TEXT_GAP - _LEGEND_ICON_GAP)
            if text:
                rect = self._text(
                    _LEGEND_STYLE, text, _LEGEND_ALPHA, midleft=(x, centre_y)
                )
                x = rect.right
            x += gap

    def _button_icon(self, button: Button, centre: tuple[float, float]) -> None:
        """An arcade button as on the machine (spec section 3): a lit disc
        with its symbol, ◀◀ ▶/❚❚ ▶▶ |◀ ▶|, drawn, as the font has none."""
        diameter = self._legend_icon()
        self._disc(centre, diameter / 2, _LEGEND_DISC, 1.0)
        self._set_colour(BLACK, 1.0)
        x, y = centre
        h = diameter * _LEGEND_SYMBOL
        top = y - h / 2
        stroke = h * 0.24
        if button in (Button.BACK, Button.FORWARD):
            w = h * 0.55
            right = button is Button.FORWARD
            self._triangle(x - w, top, w, h, pointing_right=right)
            self._triangle(x, top, w, h, pointing_right=right)
        elif button is Button.PLAY:
            tri, gap, stroke = h * 0.6, h * 0.16, h * 0.2
            left = x - (tri + 2 * gap + 2 * stroke) / 2
            self._triangle(left, top, tri, h, pointing_right=True)
            left += tri + gap
            self._fill((left, top, stroke, h), BLACK, 1.0)
            self._fill((left + stroke + gap, top, stroke, h), BLACK, 1.0)
        else:
            tri = h * 0.8
            left = x - (tri + stroke) / 2
            if button is Button.PREV:
                self._fill((left, top, stroke, h), BLACK, 1.0)
                self._triangle(left + stroke, top, tri, h, pointing_right=False)
            else:
                self._triangle(left, top, tri, h, pointing_right=True)
                self._fill((left + tri, top, stroke, h), BLACK, 1.0)

    def _draw_opening(self, progress: float) -> None:
        """E6: a ring fills while the scene buttons are held on, with a
        large hint below, its headline in amber, that it can be turned off
        for a festival. Ring, text and hint stand centred as one block."""
        width, height = self._logical
        margin = width * _MARGIN
        self._fill((0, 0, width, height), BLACK, _SCREEN_DIM)
        radius = width * _RING_RADIUS
        text = self._text_texture("time", OPENING_TEXT)
        head = self._text_texture("hint", OPENING_HINT_HEAD, AMBER)
        hint = self._text_texture("hint", OPENING_HINT)
        block = (
            2 * radius + 2 * margin + text.height + head.height + hint.height
        )
        centre = (width / 2, (height - block) / 2 + radius)
        self._ring(centre, radius, 1.0, _RING_TRACK_ALPHA)
        self._ring(centre, radius, min(max(progress, 0.0), 1.0), 1.0)
        below = self._blit(
            text, 1.0, midtop=(width / 2, centre[1] + radius + margin)
        )
        below = self._blit(head, 1.0, midtop=(width / 2, below.bottom + margin))
        self._blit(hint, 1.0, midtop=(width / 2, below.bottom))

    def _ring(
        self,
        centre: tuple[float, float],
        radius: float,
        fraction: float,
        alpha: float,
    ) -> None:
        """Clockwise from twelve o'clock, as quads along the circle."""
        self._set_colour(OFF_WHITE, alpha)
        inner = radius * (1 - _RING_WIDTH)
        steps = math.ceil(_RING_STEPS * fraction)
        x, y = centre
        for step in range(steps):
            start = 2 * math.pi * step / _RING_STEPS
            end = 2 * math.pi * min((step + 1) / _RING_STEPS, fraction)
            points = [
                (x + r * math.sin(angle), y - r * math.cos(angle))
                for r, angle in (
                    (inner, start),
                    (radius, start),
                    (radius, end),
                    (inner, end),
                )
            ]
            self._renderer.fill_quad(*points)

    def _choice(
        self,
        rect: tuple[float, float, float, float],
        label: str,
        selected: bool,
        left: float | None = None,
    ) -> None:
        """A menu entry, button or key name; the selected one is lit and
        marked amber. The label is centred, or left that far inside."""
        x, y, w, h = rect
        alpha = _UNSELECTED_ALPHA
        if selected:
            self._fill(rect, OFF_WHITE, _HIGHLIGHT_ALPHA)
            marker = max(2.0, self._logical[0] * _MARKER_WIDTH)
            self._fill((x, y, marker, h), AMBER, 1.0)
            alpha = 1.0
        if left is None:
            self._text("time", label, alpha, center=(x + w / 2, y + h / 2))
        else:
            self._text("time", label, alpha, midleft=(x + left, y + h / 2))

    def _outline(
        self, rect: tuple[float, float, float, float], alpha: float
    ) -> None:
        self._set_colour(OFF_WHITE, alpha)
        self._renderer.draw_rect(rect)

    def _symbol(  # pylint: disable=too-many-arguments
        self,
        symbol: Symbol,
        x: float,
        y: float,
        size: float,
        alpha: float,
        *,
        colour: tuple[int, int, int] = OFF_WHITE,
    ) -> None:
        if symbol is Symbol.PAUSE:
            self._pause(x, y, size, colour, alpha)
            return
        self._set_colour(colour, alpha)
        if symbol is Symbol.PLAY:
            self._triangle(x, y, size * 0.9, size, pointing_right=True)
            return
        half = size * 0.6
        right = symbol is Symbol.FORWARD
        self._triangle(x, y, half, size, pointing_right=right)
        self._triangle(x + half, y, half, size, pointing_right=right)

    def _disc(
        self,
        centre: tuple[float, float],
        radius: float,
        colour: tuple[int, int, int],
        alpha: float,
    ) -> None:
        """A filled circle, as a fan of triangles."""
        self._set_colour(colour, alpha)
        x, y = centre
        points = [
            (
                x + radius * math.cos(2 * math.pi * step / _DISC_STEPS),
                y + radius * math.sin(2 * math.pi * step / _DISC_STEPS),
            )
            for step in range(_DISC_STEPS + 1)
        ]
        for start, end in zip(points, points[1:]):
            self._renderer.fill_triangle(centre, start, end)

    def _triangle(
        self, x: float, y: float, w: float, h: float, pointing_right: bool
    ) -> None:
        if pointing_right:
            self._renderer.fill_triangle((x, y), (x, y + h), (x + w, y + h / 2))
        else:
            self._renderer.fill_triangle(
                (x + w, y), (x + w, y + h), (x, y + h / 2)
            )

    def _pause(
        self,
        x: float,
        y: float,
        size: float,
        colour: tuple[int, int, int],
        alpha: float,
    ) -> None:
        bar_w = size * 0.32
        self._fill((x, y, bar_w, size), colour, alpha)
        self._fill((x + size - bar_w, y, bar_w, size), colour, alpha)

    def _fill(
        self,
        rect: tuple[float, float, float, float],
        colour: tuple[int, int, int],
        alpha: float,
    ) -> None:
        self._set_colour(colour, alpha)
        self._renderer.fill_rect(rect)

    def _set_colour(self, colour: tuple[int, int, int], alpha: float) -> None:
        self._renderer.draw_color = (*colour, round(255 * alpha))

    def _text(
        self, style: str, text: str, alpha: float, **anchor
    ) -> pygame.Rect:
        return self._blit(self._text_texture(style, text), alpha, **anchor)

    @staticmethod
    def _blit(texture: video.Texture, alpha: float, **anchor) -> pygame.Rect:
        rect = texture.get_rect(**anchor)
        texture.alpha = round(255 * alpha)
        texture.draw(dstrect=rect)
        return rect

    def _text_texture(
        self,
        style: str,
        text: str,
        colour: tuple[int, int, int] = OFF_WHITE,
    ) -> video.Texture:
        key = (style, text, colour)
        texture = self._texts.get(key)
        if texture is None:
            # Centred wrapped text is as wide as the wrap length, so only
            # the centred card texts wrap; the others keep their anchors.
            wrap = 0
            if style in _WRAPPED_STYLES:
                wrap = round(self._logical[0] * (1 - 2 * _MARGIN))
            surface = self._fonts[style].render(
                text.translate(_GLYPH_FALLBACK),
                True,
                colour,
                wraplength=wrap,
            )
            if style == _CLOCK_STYLE:
                surface = _equal_digits(self._fonts[style], text, surface)
            texture = video.Texture.from_surface(self._renderer, surface)
            self._texts[key] = texture
            if len(self._texts) > _TEXT_CACHE_SIZE:
                self._texts.popitem(last=False)
        self._texts.move_to_end(key)
        return texture
