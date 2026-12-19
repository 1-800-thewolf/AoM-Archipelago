# =============================================================================
# Age of Mythology Retold — Kivy GUI overlay (kvui)
# =============================================================================
#
# Augments Archipelago's standard `GameManager` window (kvui) with a one-line
# status strip docked under the main tab bar: Atlantis progress, gem balance,
# trap queue.  Each readout hides when it has nothing to say, flashes when it
# changes, and the strip collapses when all are hidden.
#
# All updates flow through `update_atlantis_status`, `update_shop_status`,
# `update_trap_status`, which marshal onto the Kivy main thread via
# `Clock.schedule_once`.
#
# This file is purely cosmetic — disabling it does not break gameplay; the
# CLI client mode would still function.
# =============================================================================

import asyncio
import logging
import math
from pathlib import Path
from typing import TYPE_CHECKING

from kivy.animation import Animation
from kivy.clock import Clock
from kivy.graphics import (Color, Ellipse, InstructionGroup, Line, Rectangle, RoundedRectangle, StencilPop,
                           StencilPush, StencilUnUse, StencilUse, Triangle)
from kivy.metrics import dp
from kivy.properties import NumericProperty
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.progressbar import ProgressBar
from kivy.uix.scrollview import ScrollView
from kivy.uix.stacklayout import StackLayout
from kivy.uix.togglebutton import ToggleButton
from kivy.uix.widget import Widget
from kvui import GameManager, LogtoUI


def _hex_rgba(h: str, a: float = 1.0) -> tuple:
    """Convert '#RRGGBB' / 'RRGGBB' to a Kivy (r,g,b,a) tuple in 0..1."""
    h = h.lstrip("#")
    return (int(h[0:2], 16)/255.0, int(h[2:4], 16)/255.0, int(h[4:6], 16)/255.0, a)


def _sync_slashes(group, x, y, w, h, spacing, width) -> None:
    """Cover the rect with "/" lines held in `group` (an InstructionGroup that
    sits inside a stencil clip), adding lines as the rect gets wider."""
    lines = [c for c in group.children if isinstance(c, Line)]
    needed = math.ceil((w + h) / spacing) if w > 0 and h > 0 else 0
    for _ in range(needed - len(lines)):
        line = Line(points=[0, 0, 0, 0], width=width)
        group.add(line)
        lines.append(line)
    for i, line in enumerate(lines):
        if i < needed:
            x0 = x - h + i * spacing
            line.points = [x0, y, x0 + h, y + h]
        else:
            line.points = [0, 0, 0, 0]


# =============================================================================
# Tab system — Civilizations / Scenarios / Relics all share the same
# `_WrapTabBar` widget below.  Each tab bar holds an arbitrary number of
# `_BeveledToggleButton`s laid out in a wrapping GridLayout (cols=4 by default)
# so adding more civilizations or campaigns just means adding more tabs — the
# layout grows down rather than overflowing the available width.
#
# Adding a NEW CIVILIZATION (e.g. Japanese):
#   1. Add a "Japanese" entry to `_CIV_HEADER_HEX` below with the civ's color.
#   2. Add "Japanese" to the `_CIV_ORDER` list inside `update_civs_view`.
#   3. Add "Japanese" to `_GOD_TO_CIV` / civ-id sets in rules/Rules.py and
#      __init__.py so the world-side data agrees.
#   4. (Optional) Add age-tech mapping and per-god minor-god list in
#      __init__.py + archipelago.xs so the new civ plays correctly in-game.
#   No client GUI changes beyond steps 1-2 are needed; the tab bar auto-builds
#   one sub-tab per active civ, Summary auto-includes a strength row, and
#   `_civ_items_all()` auto-collects items tagged with the new culture.
#
# Adding a NEW CAMPAIGN (e.g. Aztec):
#   1. Add the Campaign enum entry to locations/Campaigns.py with a unique
#      campaign_name and stable `id`.
#   2. Add per-campaign scenarios to locations/Scenarios.py + Locations.py.
#   3. Add the campaign.name -> RGB triple to `_CAMPAIGN_TILE_COLORS` and
#      `_RELIC_CAMPAIGN_HEX` at module / class scope.
#   4. (Optional) Add a YAML option to enable/disable the campaign.
#   The Scenarios + Relics tabs both auto-pick up the new campaign as a new
#   sub-tab; the Overview/Summary rows auto-include it.
# =============================================================================


class _BeveledToggleButton(ToggleButton):
    """ToggleButton with painted top/left highlights and bottom/right shadows
    so unpressed state looks raised and pressed state looks recessed.  Also
    supports a `locked` overlay (muted background + diagonal black slashes)
    used for campaign tabs whose section isn't yet unlocked in the seed."""

    def __init__(self, **kw):
        kw.setdefault("bold", True)
        super().__init__(**kw)
        self._base_bg = tuple(kw.get("background_color", (1, 1, 1, 1)))
        self._locked  = False
        # Suppress Kivy's built-in Button background so we can layer:
        #   canvas.before  -> our own bg rect, then slashes (stencil-clipped)
        #   canvas (main)  -> Kivy renders the text texture on top
        #   canvas.after   -> bevel highlights/shadows
        # This puts the diagonal slashes IN FRONT of the bg but BEHIND the text.
        self.background_normal = ""
        self.background_down   = ""
        self.background_disabled_normal = ""
        self.background_disabled_down   = ""
        self.background_color = (0, 0, 0, 0)
        with self.canvas.before:
            self._own_bg_col  = Color(*self._base_bg)
            self._own_bg_rect = Rectangle(pos=(0, 0), size=(0, 0))
        # Two-layer bevel: outer thick highlight/shadow + inner thin pair for depth.
        with self.canvas.after:
            self._hi_col    = Color(1, 1, 1, 0.55)
            self._hi_top    = Line(points=[0, 0, 0, 0], width=2.4)
            self._hi_left   = Line(points=[0, 0, 0, 0], width=2.4)
            self._hi2_col   = Color(1, 1, 1, 0.18)
            self._hi2_top   = Line(points=[0, 0, 0, 0], width=1.2)
            self._hi2_left  = Line(points=[0, 0, 0, 0], width=1.2)
            self._sh_col    = Color(0, 0, 0, 0.65)
            self._sh_bot    = Line(points=[0, 0, 0, 0], width=2.4)
            self._sh_right  = Line(points=[0, 0, 0, 0], width=2.4)
            self._sh2_col   = Color(0, 0, 0, 0.30)
            self._sh2_bot   = Line(points=[0, 0, 0, 0], width=1.2)
            self._sh2_right = Line(points=[0, 0, 0, 0], width=1.2)
        # Slashes go on canvas.before so the button's text texture (rendered
        # by Kivy on the default canvas) sits *above* them and stays legible.
        with self.canvas.before:
            from kivy.graphics import StencilPush, StencilUse, StencilUnUse, StencilPop
            StencilPush()
            self._slash_clip1 = Rectangle(pos=(0, 0), size=(0, 0))
            StencilUse()
            self._slash_col = Color(0, 0, 0, 0.0)  # alpha 0 = hidden by default
            self._slashes = InstructionGroup()
            StencilUnUse()
            self._slash_clip2 = Rectangle(pos=(0, 0), size=(0, 0))
            StencilPop()
        self.bind(pos=self._update_edges, size=self._update_edges, state=self._update_edges)
        self._update_edges()

    def set_locked(self, locked: bool) -> None:
        """Toggle the locked overlay: desaturate the background to grayscale
        and draw diagonal black slashes across the face."""
        self._locked = bool(locked)
        if self._locked:
            r, g, b, a = self._base_bg
            lum = 0.30 * r + 0.59 * g + 0.11 * b
            gray = lum * 0.55
            self._own_bg_col.rgba = (gray, gray, gray, a)
            self._slash_col.rgba  = (0, 0, 0, 0.9)
        else:
            self._own_bg_col.rgba = self._base_bg
            self._slash_col.rgba  = (0, 0, 0, 0.0)
        self._update_edges()

    def _update_edges(self, *_):
        x, y, w, h = self.x, self.y, self.width, self.height
        if self.state == "down":
            # Pressed/selected: invert — dark on top/left, light on bottom/right.
            self._hi_col.rgba   = (0, 0, 0, 0.65)
            self._hi2_col.rgba  = (0, 0, 0, 0.30)
            self._sh_col.rgba   = (1, 1, 1, 0.35)
            self._sh2_col.rgba  = (1, 1, 1, 0.15)
        else:
            self._hi_col.rgba   = (1, 1, 1, 0.55)
            self._hi2_col.rgba  = (1, 1, 1, 0.18)
            self._sh_col.rgba   = (0, 0, 0, 0.65)
            self._sh2_col.rgba  = (0, 0, 0, 0.30)
        # Outer edges (1 px from outside).
        self._hi_top.points    = [x,         y + h - 1.5, x + w,       y + h - 1.5]
        self._hi_left.points   = [x + 1.5,   y,           x + 1.5,     y + h]
        self._sh_bot.points    = [x,         y + 1.5,     x + w,       y + 1.5]
        self._sh_right.points  = [x + w - 1.5, y,         x + w - 1.5, y + h]
        # Inner edges (3-4 px in) for added depth.
        self._hi2_top.points   = [x + 3,     y + h - 4,   x + w - 3,   y + h - 4]
        self._hi2_left.points  = [x + 4,     y + 3,       x + 4,       y + h - 3]
        self._sh2_bot.points   = [x + 3,     y + 4,       x + w - 3,   y + 4]
        self._sh2_right.points = [x + w - 4, y + 3,       x + w - 4,   y + h - 3]
        # Own background rectangle.
        self._own_bg_rect.pos  = (x, y); self._own_bg_rect.size = (w, h)
        # Stencil clip + diagonal slashes (hidden via alpha=0 when unlocked).
        self._slash_clip1.pos  = (x, y); self._slash_clip1.size = (w, h)
        self._slash_clip2.pos  = (x, y); self._slash_clip2.size = (w, h)
        _sync_slashes(self._slashes, x, y, w, h, dp(11), dp(2.5))


class _ShinyOverlay:
    """Adds a subtle 'glass card' shine to a button — two diagonal highlight
    bands, one tucked into the upper-right corner and one into the lower-left,
    drawn on `canvas.before` so the button's text renders above them.  Lines
    extend well past the button bounds; a stencil clip keeps the visible
    portion inside the rectangle.  Toggle with `set_visible(bool)`.
    """

    def __init__(self, btn, tint=(1, 1, 1)):
        from kivy.graphics import (
            StencilPush, StencilUse, StencilUnUse, StencilPop,
            Rectangle, Color, Line,
        )
        self.btn = btn
        # Band color.  Defaults to white; pass a darker grey for surfaces with
        # bright backgrounds (e.g. FotT Egyptian yellow / New Atlantis teal)
        # where a white shine washes out and is hard to see.
        self._tint = tint
        # canvas.before puts the shine BEHIND the button's text.  Order within
        # canvas.before matters — these instructions are appended after the
        # button's own bg/bevel layer, so they draw on top of the background
        # but still under the text rendered by the Button on canvas (default).
        with btn.canvas.before:
            StencilPush()
            self._clip1 = Rectangle(pos=(0, 0), size=(0, 0))
            StencilUse()
            # Two layered bands per corner: a thicker, very soft outer band
            # plus a thinner brighter inner band for a glass-edge feel.  All
            # off by default (alpha 0).
            self._col_soft   = Color(1, 1, 1, 0.0)
            self._band_ur_soft = Line(points=[0, 0, 0, 0], width=dp(10))
            self._band_ll_soft = Line(points=[0, 0, 0, 0], width=dp(10))
            self._col_bright = Color(1, 1, 1, 0.0)
            self._band_ur_brt  = Line(points=[0, 0, 0, 0], width=dp(3))
            self._band_ll_brt  = Line(points=[0, 0, 0, 0], width=dp(3))
            StencilUnUse()
            self._clip2 = Rectangle(pos=(0, 0), size=(0, 0))
            StencilPop()
        btn.bind(pos=self._update, size=self._update)
        self._update()

    def _update(self, *_):
        x, y, w, h = self.btn.x, self.btn.y, self.btn.width, self.btn.height
        self._clip1.pos = (x, y); self._clip1.size = (w, h)
        self._clip2.pos = (x, y); self._clip2.size = (w, h)

        # Both bands run anti-diagonally — slope (+1, -1), upper-left to
        # lower-right — so the shine reads distinctly from the lower-left→
        # upper-right "restricted / locked" slashes drawn elsewhere.  Each is
        # positioned to pass through its target corner; the stencil clip trims
        # anything beyond the button.

        # Lower-right band: enters above the top edge, sweeps down-right
        # through the lower-right corner, exiting along the right edge.
        lr_x0 = x + w - h * 1.2
        lr_y0 = y + h + h * 0.2
        lr_end = h * 2.0
        self._band_ur_soft.points = [
            lr_x0, lr_y0,
            lr_x0 + lr_end, lr_y0 - lr_end,
        ]
        self._band_ur_brt.points = [
            lr_x0 + dp(10), lr_y0,
            lr_x0 + dp(10) + lr_end, lr_y0 - lr_end,
        ]

        # Upper-left band: point-mirror of the lower-right band so it passes
        # through the upper-left corner and exits along the left edge.
        ul_x0 = x - h * 0.2
        ul_y0 = y + h + h * 0.2
        ul_end = h * 2.0
        self._band_ll_soft.points = [
            ul_x0, ul_y0,
            ul_x0 + ul_end, ul_y0 - ul_end,
        ]
        self._band_ll_brt.points = [
            ul_x0 + dp(10), ul_y0,
            ul_x0 + dp(10) + ul_end, ul_y0 - ul_end,
        ]

    def set_visible(self, on: bool, intensity: float = 1.0) -> None:
        r, g, b = self._tint
        if on:
            # Soft band ~22%, bright inner ~45%.  `intensity` scales both down
            # for secondary surfaces (e.g. campaign sub-tabs get a fainter shine
            # than the scenario tiles they summarize).
            self._col_soft.rgba   = (r, g, b, 0.22 * intensity)
            self._col_bright.rgba = (r, g, b, 0.45 * intensity)
        else:
            self._col_soft.rgba   = (r, g, b, 0.0)
            self._col_bright.rgba = (r, g, b, 0.0)


class _ClickThroughBox(BoxLayout):
    """BoxLayout whose touch events always propagate past it.  Used to overlay
    multi-line labels on top of a button face so each line can individually
    shorten/ellipsise — click still falls through to the button below."""
    def on_touch_down(self, touch): return False
    def on_touch_move(self, touch): return False
    def on_touch_up(self,   touch): return False


class _WrapTabBar(BoxLayout):
    """Light-weight tab system that wraps tab buttons across rows of fixed
    column count and swaps content below.  Replaces Kivy's TabbedPanel which
    only supports a single row of tabs.

    Usage:
        tb = _WrapTabBar(cols=4, btn_height=dp(44))
        tb.add_tab("Summary", (0.4,0.4,0.4,0.6), summary_widget)
        tb.add_tab("Greek",   (0.3,0.3,1.0,0.6), greek_widget)
        ...
        tb.select(0)
    """

    def __init__(self, cols: int = 4, btn_height: int = 44, **kw):
        super().__init__(orientation="vertical", spacing=4, **kw)
        self._cols       = cols
        self._btn_height = btn_height
        self._btn_group  = f"_aom_tab_{id(self)}"
        self._buttons: list = []
        self._contents: list = []

        self._btn_grid = GridLayout(cols=cols, size_hint_y=None, spacing=4)
        self._btn_grid.bind(minimum_height=self._btn_grid.setter("height"))
        self._content_holder = BoxLayout(orientation="vertical")
        self.add_widget(self._btn_grid)
        self.add_widget(self._content_holder)

    def clear_tabs(self) -> None:
        self._btn_grid.clear_widgets()
        self._content_holder.clear_widgets()
        self._buttons  = []
        self._contents = []

    def add_tab(self, text: str, rgba: tuple, content, text_color: tuple | None = None) -> int:
        idx = len(self._buttons)
        btn = _BeveledToggleButton(
            text=text, group=self._btn_group, markup=True,
            size_hint_y=None, height=self._btn_height,
            background_color=rgba, background_normal="", background_down="",
        )
        if text_color is not None:
            btn.color = text_color
        btn.bind(on_press=lambda _b, i=idx: self.select(i))
        self._btn_grid.add_widget(btn)
        self._buttons.append(btn)
        self._contents.append(content)
        return idx

    def select(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._buttons):
            return
        self._content_holder.clear_widgets()
        self._content_holder.add_widget(self._contents[idx])
        for i, b in enumerate(self._buttons):
            b.state = "down" if i == idx else "normal"

    def set_button_text(self, idx: int, text: str) -> None:
        if 0 <= idx < len(self._buttons):
            self._buttons[idx].text = text

    def set_tab_locked(self, idx: int, locked: bool) -> None:
        if 0 <= idx < len(self._buttons):
            self._buttons[idx].set_locked(locked)


# God-name -> civ-color hex used for the scenario tile god label.  Lighter than
# _CIV_HEADER_HEX on purpose: every value clears 4.5:1 contrast on the unlocked
# tile gray (#303036) with no outline, and the civs stay visually distinct
# (Norse brown vs Egyptian yellow vs Aztec orange in particular).  Add new DLC
# majors here when introduced.
_GOD_TO_CIV_COLOR: dict = {
    # Greek (blue)
    "Zeus": "8FA8FF", "Poseidon": "8FA8FF", "Hades": "8FA8FF", "Demeter": "8FA8FF",
    # Egyptian (yellow)
    "Isis": "FFE24D", "Ra": "FFE24D", "Set": "FFE24D",
    # Norse (brown)
    "Odin": "C7906B", "Thor": "C7906B", "Loki": "C7906B", "Freyr": "C7906B",
    # Atlantean (teal)
    "Kronos": "3FE6E6", "Oranos": "3FE6E6", "Gaia": "3FE6E6",
    # Chinese (pink)
    "Nuwa": "FF8AD0", "Fuxi": "FF8AD0", "Shennong": "FF8AD0",
    # Japanese (green)
    "Amaterasu": "7BD66A", "Tsukuyomi": "7BD66A", "Susanoo": "7BD66A",
    # Aztec (red-orange, kept apart from Norse brown)
    "Huitzilopochtli": "FF7438", "Tezcatlipoca": "FF7438", "Quetzalcoatl": "FF7438",
}

# RGB triples (0-1) per campaign for the Scenarios tab tiles.
# Matches the colors specified in the option spec.
_CAMPAIGN_TILE_COLORS: dict[str, tuple[float, float, float]] = {
    "FOTT_GREEK":    (0.3,   0.3,    1.0),
    "FOTT_EGYPTIAN": (1.0,   1.0,    0.0),
    "FOTT_NORSE":    (0.53,  0.31,   0.31),
    "FOTT_FINAL":    (1.0,   0.0,    0.0),
    "GOLDEN_GIFT":   (0.855, 0.65,   0.1255),
    "NEW_ATLANTIS":  (0.0,   1.0,    1.0),
}

# Campaigns whose tile/tab background is bright enough (yellow, teal) that a
# white shine washes out — these use a dark-grey shine instead for contrast.
_BRIGHT_SHINE_CAMPAIGNS = frozenset({"FOTT_EGYPTIAN", "NEW_ATLANTIS"})
_GREY_SHINE_TINT = (0.40, 0.40, 0.40)


def _shine_tint_for(campaign_name: str) -> tuple:
    """White shine by default; dark grey for bright-background campaigns."""
    return _GREY_SHINE_TINT if campaign_name in _BRIGHT_SHINE_CAMPAIGNS else (1, 1, 1)


def _e_stack_display_count(remaining: int, total: int, disp_max: int = 5) -> int:
    """How many cards to draw in a Shop E deck stack, distributing the
    reduction across the whole deck (not just at the bottom).

    Rules:
      * full deck shows up to `disp_max` cards;
      * the first purchase always drops the count by one;
      * exactly one card left shows a single card;
      * the in-between counts are spread evenly across the deck size.

    Example (total=12, disp_max=5): 12→5, 11→4, 7→3, 4→2, 1→1.
    """
    r, D = int(remaining), int(total)
    if r <= 1:
        return 1
    if r >= D:
        return max(1, min(disp_max, D))
    if D <= 2:
        return max(1, min(disp_max, r))
    # Map remaining 1..(D-1) onto display 1..(disp_max-1), rounding to nearest.
    d = 1 + round((r - 1) / (D - 2) * (disp_max - 2))
    return max(1, min(d, disp_max, r))


# Scenarios tab glance states (PopTracker-style).  Every check is one of:
# found (grey), green (in logic), yellow (scenario playable, check out of
# logic) or red (scenario not unlocked).  Each color carries a pattern so it
# reads without color vision: dot = in logic, stripes = out of logic, X = locked.
_LOGIC_RGB = {
    "green":  (0.18, 0.68, 0.29),
    "yellow": (0.95, 0.80, 0.18),
    "red":    (0.79, 0.21, 0.21),
    "grey":   (0.42, 0.42, 0.44),
}
_LOGIC_LEGEND = (
    ("green", "In logic"),
    ("yellow", "Out of logic"),
    ("red", "Locked"),
    ("grey", "Sent"),
)

# AP item classification colors (hinted pips, Gem Shop rarity).
_QUALITY_HEX = {
    "trap":        "C9695F",
    "filler":      "00CCCC",
    "useful":      "6D8BE8",
    "progression": "AF99EF",
}
_HINT_SHAPE = {"progression": "star", "useful": "diamond", "filler": "triangle", "trap": "triangle"}
_HINT_LEGEND = (
    (("progression", False), "Progression"),
    (("useful", False), "Useful / Gem"),
    (("filler", False), "Filler or trap"),
)


_QUALITY_RANK = {"progression": 3, "useful": 2, "filler": 1, "trap": 0}


def _best_hint(rows=()):
    """Highest-quality known item among unsent checks.  A victory gem only
    counts once it is all that is left."""
    left = [(k, h) for _n, k, st, h in rows if st != "found"]
    known = [h for k, h in left if h and not (k == "V" and h[1])]
    if not known and left and all(k == "V" and h and h[1] for k, h in left):
        known = [h for _k, h in left]
    return max(known, key=lambda h: _QUALITY_RANK.get(h[0], 0)) if known else None


def _logic_state(states) -> str:
    """Summary state for a scenario/campaign from its check states."""
    left = [s for s in states if s != "found"]
    if not left:
        return "grey"
    has_g = "green" in left
    has_y = "yellow" in left
    if has_g and has_y:
        return "split"
    if has_g:
        return "green"
    if has_y:
        return "yellow"
    return "red"


class _LogicSquare(Widget):
    """Patterned status square.  'split' = green upper-left / yellow
    lower-right, like the FF1 PSP map squares.  Drawn on canvas.before so
    child widgets (e.g. a number label) stay on top."""

    def __init__(self, side=dp(18), state="grey", hint=None, **kw):
        super().__init__(size_hint=(None, None), size=(side, side), **kw)
        self._state = state
        self._hint = hint
        self.bind(pos=self._redraw, size=self._redraw)
        self._redraw()

    def set_state(self, state="grey", hint=None) -> None:
        if state != self._state or hint != self._hint:
            self._state = state
            self._hint = hint
            self._redraw()

    @staticmethod
    def _shape(kind="", x=0.0, y=0.0, s=0.0):
        """Outline of a hinted pip: (flat points, fan center, green-dot spot)."""
        if kind == "star":
            cx, cy = x + s / 2, y + s * 0.47
            pts = []
            for i in range(10):
                ang = math.radians(90 + i * 36)
                rad = s * 0.525 if i % 2 == 0 else s * 0.236
                pts += [cx + rad * math.cos(ang), cy + rad * math.sin(ang)]
            return pts, (cx, cy), (cx, cy)
        if kind == "diamond":
            cx, cy = x + s / 2, y + s / 2
            return [cx, y + s, x + s, cy, cx, y, x, cy], (cx, cy), (cx, cy)
        cx = x + s / 2
        return [cx, y + s * 0.98, x + s, y + s * 0.05, x, y + s * 0.05], (cx, y + s * 0.38), (cx, y + s * 0.38)

    @staticmethod
    def _fan(pts=(), center=(0.0, 0.0)) -> None:
        cx, cy = center
        n = len(pts) // 2
        for i in range(n):
            j = (i + 1) % n
            Triangle(points=[cx, cy, pts[2 * i], pts[2 * i + 1], pts[2 * j], pts[2 * j + 1]])

    @staticmethod
    def _stripes(x=0.0, y=0.0, s=0.0, tri=None) -> None:
        StencilPush()
        if tri:
            Triangle(points=tri)
        else:
            Rectangle(pos=(x, y), size=(s, s))
        StencilUse()
        Color(0, 0, 0, 0.55)
        gap = max(dp(4.5), s / 5.0)
        k = -s
        while k < s:
            Line(points=[x + k, y + s, x + k + s, y], width=max(1.0, gap * 0.16))
            k += gap
        StencilUnUse()
        if tri:
            Triangle(points=tri)
        else:
            Rectangle(pos=(x, y), size=(s, s))
        StencilPop()

    def _redraw(self, *_):
        """Hinted pips take the item quality's shape (star / diamond /
        triangle); fill and pattern still show the logic state."""
        x, y = self.pos
        s = self.width
        cb = self.canvas.before
        cb.clear()
        kind = _HINT_SHAPE.get(self._hint[0], "triangle") if self._hint and self._state != "grey" else ""
        with cb:
            if not kind:
                self._draw_state(x, y, s, self._state)
                return
            pts, center, dot = self._shape(kind, x, y, s)
            StencilPush()
            self._fan(pts, center)
            StencilUse()
            self._draw_state(x, y, s, self._state, dot=dot, split_dot=(x + s * 0.4, y + s * 0.6))
            StencilUnUse()
            self._fan(pts, center)
            StencilPop()
            Color(0, 0, 0, 0.9)
            Line(points=pts, close=True, width=1, joint="miter")

    def _draw_state(self, x=0.0, y=0.0, s=0.0, st="grey", dot=None, split_dot=None) -> None:
        if st == "none":
            Color(0.72, 0.72, 0.76, 1)
            Rectangle(pos=(x, y), size=(s, s))
            return
        Color(0, 0, 0, 0.9)
        Rectangle(pos=(x - 1, y - 1), size=(s + 2, s + 2))
        if st == "split":
            Color(*_LOGIC_RGB["green"], 1)
            Rectangle(pos=(x, y), size=(s, s))
            tri = [x, y, x + s, y, x + s, y + s]
            Color(*_LOGIC_RGB["yellow"], 1)
            Triangle(points=tri)
            self._stripes(x, y, s, tri)
            d = max(dp(2.5), s * 0.18)
            dx, dy = split_dot or (x + s * 0.3, y + s * 0.7)
            Color(0, 0, 0, 0.55)
            Ellipse(pos=(dx - d / 2, dy - d / 2), size=(d, d))
            return
        Color(*_LOGIC_RGB.get(st, _LOGIC_RGB["grey"]), 1)
        Rectangle(pos=(x, y), size=(s, s))
        if st == "green":
            d = max(dp(3.5), s * 0.3)
            dx, dy = dot or (x + s / 2, y + s / 2)
            Color(0, 0, 0, 0.55)
            Ellipse(pos=(dx - d / 2, dy - d / 2), size=(d, d))
        elif st == "yellow":
            self._stripes(x, y, s)
        elif st == "red":
            w = max(1.0, s * 0.06)
            Color(0, 0, 0, 0.55)
            Line(points=[x + w, y + w, x + s - w, y + s - w], width=w)
            Line(points=[x + w, y + s - w, x + s - w, y + w], width=w)


class _PickBox(ButtonBehavior, BoxLayout):
    """Clickable BoxLayout that calls `on_pick()` on release."""

    def __init__(self, on_pick=None, **kw):
        super().__init__(**kw)
        self._on_pick = on_pick

    def on_release(self):
        if self._on_pick is not None:
            self._on_pick()


class _NumberedSquare(ButtonBehavior, _LogicSquare):
    """Clickable status square with the chapter number on a dark chip
    (Overview tab)."""

    def __init__(self, side=dp(44), number="", on_pick=None, **kw):
        super().__init__(side=side, **kw)
        self._on_pick = on_pick
        self._num = Label(text=f"[b]{number}[/b]", markup=True, font_size=dp(13),
                          size_hint=(None, None))
        with self._num.canvas.before:
            Color(0.06, 0.06, 0.07, 0.85)
            self._num_bg = Rectangle()
        self.add_widget(self._num)
        self._num.bind(texture_size=self._place_num)
        self.bind(pos=self._place_num, size=self._place_num)

    def _place_num(self, *_):
        tw, th = self._num.texture_size
        self._num.size = (max(dp(18), tw + dp(8)), th + dp(2))
        self._num.center = self.center
        self._num_bg.pos = self._num.pos
        self._num_bg.size = self._num.size

    def on_release(self):
        if self._on_pick is not None:
            self._on_pick()


class _ScenarioTile(_PickBox):
    """One scenario card: name, god, found count, summary square and one
    pip per check.  `apply()` recolors in place."""

    def __init__(self, sid=0, display="", stripe_rgb=(0.5, 0.5, 0.5), on_pick=None, **kw):
        super().__init__(on_pick=on_pick, orientation="vertical", size_hint_y=None,
                         padding=(dp(18), dp(8), dp(12), dp(10)), spacing=dp(6), **kw)
        self.sid = sid
        self._display = display
        from kivy.graphics import StencilPush as _SP, StencilUse as _SU, StencilUnUse as _SUU, StencilPop as _SPop
        with self.canvas.before:
            self._bg_col = Color(0.18, 0.18, 0.20, 1)
            self._bg = Rectangle()
            _SP()
            self._clip1 = Rectangle()
            _SU()
            self._slash_col = Color(0, 0, 0, 0)
            self._slashes = InstructionGroup()
            _SUU()
            self._clip2 = Rectangle()
            _SPop()
            self._stripe_col = Color(*stripe_rgb, 1)
            self._stripe = Rectangle()
            self._sel_col = Color(1, 1, 1, 0)
            self._sel = Line(rectangle=(0, 0, 0, 0), width=dp(1.5))
        self.bind(pos=self._sync, size=self._sync)
        self.bind(minimum_height=self.setter("height"))

        top = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(46), spacing=dp(10))
        names = BoxLayout(orientation="vertical")
        self.name_lbl = Label(markup=True, halign="left", valign="middle", shorten=True,
                              shorten_from="right", max_lines=1, font_size=dp(17))
        self.name_lbl.bind(size=self.name_lbl.setter("text_size"))
        sub = BoxLayout(orientation="horizontal", spacing=dp(10))
        self.god_lbl = Label(markup=True, size_hint_x=None, width=0, font_size=dp(14),
                             halign="left", valign="middle")
        self.god_lbl.bind(texture_size=lambda l, ts: setattr(l, "width", ts[0] + dp(4)))
        self.found_lbl = Label(markup=True, font_size=dp(13), halign="left", valign="middle",
                               shorten=True, shorten_from="right")
        self.found_lbl.bind(size=self.found_lbl.setter("text_size"))
        sub.add_widget(self.god_lbl)
        sub.add_widget(self.found_lbl)
        names.add_widget(self.name_lbl)
        names.add_widget(sub)
        sq_box = AnchorLayout(size_hint_x=None, width=dp(36))
        self.square = _LogicSquare(side=dp(34))
        sq_box.add_widget(self.square)
        top.add_widget(names)
        top.add_widget(sq_box)
        self.pip_row = StackLayout(orientation="lr-tb", spacing=dp(4), size_hint_y=None, height=dp(20))
        self.pip_row.bind(minimum_height=self.pip_row.setter("height"))
        self._pips: list = []
        self.add_widget(top)
        self.add_widget(self.pip_row)

    def _sync(self, *_):
        x, y, w, h = self.x, self.y, self.width, self.height
        self._bg.pos = (x, y)
        self._bg.size = (w, h)
        self._clip1.pos = self._clip2.pos = (x, y)
        self._clip1.size = self._clip2.size = (w, h)
        self._stripe.pos = (x, y)
        self._stripe.size = (dp(7), h)
        self._sel.rectangle = (x + 1, y + 1, w - 2, h - 2)
        _sync_slashes(self._slashes, x, y, w, h, dp(22), dp(1.5))

    def apply(self, rows=(), god_text="", selected=False) -> None:
        states = [st for _n, _k, st, _h in rows]
        summary = _logic_state(states)
        done = summary == "grey"
        self.square.set_state(summary, _best_hint(rows))
        # Pips grouped objectives | relics | victory, each group set apart by a gap.
        groups = [[(st, h) for _n, k, st, h in rows if k == kind] for kind in ("O", "R", "V")]
        groups = [g for g in groups if g]
        layout = tuple(len(g) for g in groups)
        if getattr(self, "_pip_layout", None) != layout:
            self._pip_layout = layout
            self.pip_row.clear_widgets()
            self._pips = [_LogicSquare(side=dp(18)) for _ in rows]
            i = 0
            for gi, g in enumerate(groups):
                if gi:
                    self.pip_row.add_widget(Widget(size_hint=(None, None), size=(dp(5), dp(18))))
                for _ in g:
                    self.pip_row.add_widget(self._pips[i])
                    i += 1
        for p, (st, h) in zip(self._pips, [c for g in groups for c in g]):
            p.set_state("grey" if st == "found" else st, h)
        self._bg_col.rgba = ((0.14, 0.14, 0.15, 1) if done
                             else (0.15, 0.15, 0.17, 1) if summary == "red"
                             else (0.19, 0.19, 0.21, 1))
        self._slash_col.a = 0.5 if summary == "red" else 0.0
        self._stripe_col.a = 0.35 if done else 1.0
        self._sel_col.a = 1.0 if selected else 0.0
        txt = "B5B5BA" if done else "F4F4F6"
        self.name_lbl.text = f"[b][color={txt}]{self._display}[/color][/b]"
        if done or not god_text:
            self.god_lbl.text = f"[i][color=B5B5BA]{god_text}[/color][/i]" if god_text else ""
        else:
            self.god_lbl.text = god_text
        prog = sum(1 for _n, _k, st, h in rows
                   if h and h[0] == "progression" and st != "found")
        self.found_lbl.text = (f"[color=B4B4BA]{states.count('found')}/{len(states)} found[/color]"
                               + (f"   [color={_QUALITY_HEX['progression']}]{prog} progression[/color]"
                                  if prog else ""))
        self.opacity = 0.7 if done else 1.0


class _StatusChip(ButtonBehavior, Label):
    """One readout in the status strip.  Empty text = hidden.  Flashes when
    its text changes, except during the first few seconds after its first
    update so the connect-time item sync doesn't light everything up."""
    flash = NumericProperty(0)

    def __init__(self, **kw):
        super().__init__(markup=True, size_hint_x=None, font_size=dp(13),
                         padding=(dp(8), 0), **kw)
        self._quiet_until = None
        with self.canvas.before:
            self._flash_color = Color(1, 1, 1, 0)
            self._flash_rect = RoundedRectangle(radius=[dp(4)])
        self.bind(texture_size=lambda w, ts: setattr(w, "width", ts[0]),
                  pos=self._sync_rect, size=self._sync_rect,
                  flash=lambda w, v: setattr(w._flash_color, "a", v))

    def _sync_rect(self, *_):
        self._flash_rect.pos = (self.x, self.y + dp(3))
        self._flash_rect.size = (self.width, self.height - dp(6))

    def set_value(self, label: str = "", hex_color: str = "FFFFFF") -> None:
        now = Clock.get_time()
        if self._quiet_until is None:
            self._quiet_until = now + 3
        text = f"[b][color={hex_color}]{label}[/color][/b]" if label else ""
        if text == self.text:
            return
        if label and now >= self._quiet_until:
            self._flash_color.rgb = _hex_rgba(hex_color)[:3]
            Animation.cancel_all(self, "flash")
            (Animation(flash=0.4, d=0.12) + Animation(flash=0, d=1.6, t="out_quad")).start(self)
        self.text = text


if TYPE_CHECKING:
    from .ApClient import AoMContext


class AoMManager(GameManager):
    """Custom Archipelago GameManager subclass — adds the AoMR status panel
    to the standard kvui chrome.  Instantiated by `start_ap_ui` (called from
    ApClient.py once the AoMContext is ready)."""
    base_title = "Archipelago Age of Mythology: Retold Client"
    icon = str(Path(__file__).parent.parent / "aom_icon.ico")

    def build(self):
        """Kivy entry — construct the widget tree.  Docks the status strip
        between kvui's MDNavigationBar and its screen manager (they share a
        one-column grid), so every tab's content sits below it."""
        main_content = super().build()

        strip = BoxLayout(orientation="horizontal", size_hint_y=None, height=0,
                          opacity=0, padding=(dp(6), 0), spacing=dp(10))
        with strip.canvas.before:
            Color(0, 0, 0, 1)
            bg = Rectangle()
            Color(1, 1, 1, 0.12)
            rule = Rectangle()

        def _sync_bg(*_):
            bg.pos, bg.size = strip.pos, strip.size
            rule.pos, rule.size = strip.pos, (strip.width, dp(1))
        strip.bind(pos=_sync_bg, size=_sync_bg)

        self._atlantis_chip = _StatusChip()
        self._gems_chip     = _StatusChip()
        self._traps_chip    = _StatusChip()
        self._atlantis_chip.bind(on_release=lambda *_: self._jump_to_tab("Scenarios", "FOTT_FINAL"))
        self._gems_chip.bind(on_release=lambda *_: self._jump_to_tab("Gem Shop"))
        self._status_strip = strip
        self._main_tab_items: dict = {}
        self.tabs.parent.add_widget(strip, index=1)
        return main_content

    def _refresh_status_strip(self) -> None:
        strip = self._status_strip
        shown = [c for c in (self._atlantis_chip, self._gems_chip, self._traps_chip) if c.text]
        strip.clear_widgets()
        for chip in shown:
            strip.add_widget(chip)
        strip.height  = dp(28) if shown else 0
        strip.opacity = 1 if shown else 0

    def _jump_to_tab(self, title: str = "", campaign: str = "") -> None:
        item = self._main_tab_items.get(title)
        if item is None:
            return
        self.tabs.set_active_item(item)
        self.screens.switch_screens(item)
        sub = getattr(self, "_campaign_subtabs", {}).get(campaign)
        if sub is not None:
            self._scenarios_tabbar.select(sub[0])

    def build_scenarios_tab(self) -> None:
        """Lazy-build 'Scenarios' tab: legend header, then an inner tab bar
        with Overview, Keys (when scenario keys are on) and one sub-tab per
        campaign."""
        if getattr(self, "_scenarios_tab", None) is not None:
            return
        root_box = BoxLayout(
            orientation="vertical",
            padding=(dp(6), dp(6), dp(6), dp(4)),
            spacing=dp(6),
        )
        legend = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(26),
                           spacing=dp(22), padding=(dp(4), 0))
        for st, text in _LOGIC_LEGEND:
            item = BoxLayout(orientation="horizontal", size_hint_x=None, spacing=dp(8))
            sq_box = AnchorLayout(size_hint_x=None, width=dp(22))
            sq_box.add_widget(_LogicSquare(side=dp(20), state=st))
            lbl = Label(text=text, size_hint_x=None, font_size=dp(14), halign="left", valign="middle")
            lbl.bind(texture_size=lambda l, ts: setattr(l, "width", ts[0]))
            item.add_widget(sq_box)
            item.add_widget(lbl)
            item.bind(minimum_width=item.setter("width"))
            legend.add_widget(item)
        legend.add_widget(Widget())
        root_box.add_widget(legend)
        hint_legend = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(26),
                                spacing=dp(22), padding=(dp(4), 0))
        head = Label(text="[color=A9A9B0]Hinted:[/color]", markup=True, size_hint_x=None,
                     font_size=dp(14), halign="left", valign="middle")
        head.bind(texture_size=lambda l, ts: setattr(l, "width", ts[0]))
        hint_legend.add_widget(head)
        for hint, text in _HINT_LEGEND:
            item = BoxLayout(orientation="horizontal", size_hint_x=None, spacing=dp(8))
            sq_box = AnchorLayout(size_hint_x=None, width=dp(22))
            sq_box.add_widget(_LogicSquare(side=dp(20), state="none", hint=hint))
            lbl = Label(text=text, size_hint_x=None, font_size=dp(14), halign="left", valign="middle")
            lbl.bind(texture_size=lambda l, ts: setattr(l, "width", ts[0]))
            item.add_widget(sq_box)
            item.add_widget(lbl)
            item.bind(minimum_width=item.setter("width"))
            hint_legend.add_widget(item)
        hint_legend.add_widget(Widget())
        root_box.add_widget(hint_legend)
        tabbar = _WrapTabBar(cols=4, btn_height=dp(50))
        root_box.add_widget(tabbar)
        try:
            self._main_tab_items["Scenarios"] = self.add_client_tab("Scenarios", root_box)
        except Exception as ex:
            logging.getLogger(__name__).warning(f"Could not add Scenarios tab: {ex}")
            return
        self._scenarios_tab        = root_box
        self._scenarios_tabbar     = tabbar
        self._scenarios_overview   = None
        self._campaign_subtabs: dict = {}     # camp.name -> (button_idx, short_name, camp_id)
        self._scenario_tile_widgets: dict = {}
        self._scen_filter = "all"
        self._scen_sel: dict = {}

    def reset_slot_views(self) -> None:
        """Invalidate every build-once view cache so the next update rebuilds
        from the current slot's data.  Called by the Connected handler: the
        tab skeletons (Scenarios, Relics, Civs, Gem Shop) are otherwise frozen
        for the process lifetime, so connecting to a different slot/seed in
        the same session would keep showing the previous slot's campaigns
        (e.g. a missing New Atlantis tab).  Only flags/dicts are touched here;
        the actual widget clearing happens inside each view's scheduled
        first-build branch, which calls clear_tabs() itself."""
        self._scenario_tile_widgets = None
        if hasattr(self, "_relics_built"):
            self._relics_built = False
            self._relic_campaign_subtabs  = {}
            self._relic_campaign_loc_ids  = {}
            self._relic_campaign_loc_scen = {}
            self._relic_tab_shine         = {}
        if hasattr(self, "_civ_section_widgets"):
            self._civ_section_widgets = {}
            self._civ_subtab_index    = {}
        if hasattr(self, "_gem_shop_built"):
            self._gem_shop_built = False
            self._gem_shop_sig   = None

    def update_scenarios_view(
        self,
        max_keys_on_keyrings: int,
        scenario_to_gate_id: dict,
        gate_display_names: dict,
        held_gates: set,
        campaign_unlocked_by_id: dict,
        disabled_campaign_ids: set,
        scenario_to_god: dict = None,
        scenario_checks: dict = None,
        excluded_scenarios: set = None,
    ) -> None:
        """Refresh the Scenarios tab.  Safe to call repeatedly; the first call
        builds the tiles, later calls recolor them.

        Args:
            max_keys_on_keyrings:     option value (0 = scenario keys off).
            scenario_to_gate_id:      scenario global_number -> gate item id.
            gate_display_names:       gate item id -> friendly name (Keys tab).
            held_gates:               gate item ids the player holds.
            campaign_unlocked_by_id:  campaign.id -> bool.
            disabled_campaign_ids:    campaign.id ints to omit entirely.
            scenario_to_god:          scenario global_number -> major god name.
            scenario_checks:          scenario global_number -> [(check name,
                "V"/"O"/"R", "found"|"green"|"yellow"|"red", hint)], victory
                first.  hint = None or (quality, is_gem, item text).
            excluded_scenarios:       scenario global_numbers to omit entirely.
        """
        self._scen_args = dict(
            mk=int(max_keys_on_keyrings),
            gate_of=scenario_to_gate_id or {},
            gate_names=gate_display_names or {},
            held=set(held_gates or ()),
            camp_open=campaign_unlocked_by_id or {},
            disabled=set(disabled_campaign_ids or ()),
            gods=scenario_to_god or {},
            checks=scenario_checks or {},
            excluded=set(excluded_scenarios or ()),
        )
        Clock.schedule_once(self._scen_render)

    def _scen_open(self, camp_name: str = "", sid: int = 0) -> None:
        self._scen_sel[camp_name] = sid
        self._scen_filter = "all"
        sub = self._campaign_subtabs.get(camp_name)
        if sub is not None:
            self._scenarios_tabbar.select(sub[0])
        self._scen_render()

    def _scen_pick(self, camp_name: str = "", sid: int = 0) -> None:
        self._scen_sel[camp_name] = sid
        self._scen_render()

    def _scen_set_filter(self, key: str = "all") -> None:
        self._scen_filter = key
        self._scen_render()

    @staticmethod
    def _scen_god_markup(god: str = "") -> str:
        if not god:
            return ""
        col = _GOD_TO_CIV_COLOR.get(god, "FFFFFF")
        return f"[i][color={col}]{god}[/color][/i]"

    def _scen_build_detail(self, box, s_obj=None, rows=(), god: str = "") -> None:
        box.clear_widgets()
        if s_obj is None:
            return
        states = [st for _n, _k, st, _h in rows]
        head = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(60), spacing=dp(12))
        sq_box = AnchorLayout(size_hint_x=None, width=dp(46))
        sq_box.add_widget(_LogicSquare(side=dp(44), state=_logic_state(states), hint=_best_hint(rows)))
        head.add_widget(sq_box)
        names = BoxLayout(orientation="vertical")
        title = Label(text=f"[b]{s_obj.display_name}[/b]", markup=True, font_size=dp(19),
                      halign="left", valign="bottom", shorten=True, shorten_from="right")
        title.bind(size=title.setter("text_size"))
        god_txt = self._scen_god_markup(god)
        sub = BoxLayout(orientation="horizontal", spacing=dp(10))
        god_lbl = Label(text=god_txt, markup=True, font_size=dp(14), size_hint_x=None, width=0,
                        valign="top")
        god_lbl.bind(texture_size=lambda l, ts: setattr(l, "width", ts[0]))
        found_lbl = Label(text=f"[color=A9A9B0]{states.count('found')}/{len(states)} found[/color]",
                          markup=True, font_size=dp(14), halign="left", valign="top")
        found_lbl.bind(size=found_lbl.setter("text_size"))
        sub.add_widget(god_lbl)
        sub.add_widget(found_lbl)
        names.add_widget(title)
        names.add_widget(sub)
        head.add_widget(names)
        box.add_widget(head)
        for kind, label in (("V", "Victory"), ("O", "Objectives"), ("R", "Relics")):
            sect = [(n, st, h) for n, k, st, h in rows if k == kind]
            if not sect:
                continue
            h = Label(text=f"[b][color=A9A9B0]{label.upper()}[/color][/b]", markup=True,
                      font_size=dp(12), halign="left", valign="bottom",
                      size_hint_y=None, height=dp(30))
            h.bind(size=h.setter("text_size"))
            box.add_widget(h)
            for name, st, h in sect:
                row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(30), spacing=dp(10))
                a = AnchorLayout(size_hint_x=None, width=dp(20))
                a.add_widget(_LogicSquare(side=dp(18), state="grey" if st == "found" else st, hint=h))
                row.add_widget(a)
                txt = (f"[s][color=8E8E95]{name}[/color][/s]" if st == "found"
                       else f"[color=EDEDF0]{name}[/color]")
                lbl = Label(text=txt, markup=True, font_size=dp(14), halign="left", valign="middle")
                lbl.bind(width=lambda l, w: setattr(l, "text_size", (w, None)))
                lbl.bind(texture_size=lambda l, ts, r=row: setattr(r, "height", max(dp(30), ts[1] + dp(10))))
                row.add_widget(lbl)
                if h and st != "found":
                    item_lbl = Label(text=f"[color={_QUALITY_HEX.get(h[0], 'D9D9E0')}]{h[2]}[/color]",
                                     markup=True, font_size=dp(13), size_hint_x=0.6,
                                     halign="right", valign="middle", shorten=True,
                                     shorten_from="right")
                    item_lbl.bind(size=item_lbl.setter("text_size"))
                    row.add_widget(item_lbl)
                box.add_widget(row)

    def _scen_render(self, *_dt) -> None:
        from ..locations.Scenarios import aomScenarioData

        a = getattr(self, "_scen_args", None)
        if a is None:
            return
        self.build_scenarios_tab()
        if getattr(self, "_scenarios_tabbar", None) is None:
            return
        mk, checks, excluded, disabled = a["mk"], a["checks"], a["excluded"], a["disabled"]

        # Rebuild when the Keys tab appears/disappears or the excluded set
        # changes: add_tab can only append, so tabs can't be slotted in later.
        keys_visible = mk > 0
        if getattr(self, "_scenarios_keys_visible", None) not in (None, keys_visible):
            self._scenario_tile_widgets = {}
        self._scenarios_keys_visible = keys_visible
        if getattr(self, "_scenarios_excluded", None) not in (None, excluded):
            self._scenario_tile_widgets = {}
        self._scenarios_excluded = set(excluded)

        by_campaign: dict = {}
        for s in aomScenarioData:
            if s.campaign.id in disabled or s.campaign.id == 7:   # Pillars of the Gods: not wired up
                continue
            if s.global_number in excluded:
                continue
            by_campaign.setdefault(s.campaign, []).append(s)

        if not getattr(self, "_scenario_tile_widgets", None):
            self._scenarios_tabbar.clear_tabs()
            self._scenario_tile_widgets = {}
            self._campaign_subtabs = {}
            self._scen_camp_views: dict = {}
            self._scen_tab_squares: dict = {}

            ov = BoxLayout(orientation="horizontal", spacing=dp(8))
            ov_scroll = ScrollView(do_scroll_x=False, always_overscroll=False)
            ov_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(10), padding=dp(8))
            ov_box.bind(minimum_height=ov_box.setter("height"))
            ov_scroll.add_widget(ov_box)
            now_scroll = ScrollView(do_scroll_x=False, always_overscroll=False, size_hint_x=None, width=dp(340))
            now_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4), padding=dp(10))
            now_box.bind(minimum_height=now_box.setter("height"))
            now_scroll.add_widget(now_box)
            ov.add_widget(ov_scroll)
            ov.add_widget(now_scroll)
            self._scenarios_tabbar.add_tab("Overview", (0.92, 0.92, 0.92, 0.95), ov,
                                           text_color=(0, 0, 0, 1))
            self._scenarios_overview = ov_box
            self._scen_now_box = now_box

            self._scenarios_keys_box = None
            if keys_visible:
                k_scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, always_overscroll=False, do_scroll_y=True)
                k_box = BoxLayout(orientation="vertical", size_hint_y=None,
                                  spacing=dp(2), padding=(dp(8), dp(8), dp(8), dp(8)))
                k_box.bind(minimum_height=k_box.setter("height"))
                k_scroll.add_widget(k_box)
                self._scenarios_tabbar.add_tab("Keys", (0.85, 0.70, 0.30, 0.85), k_scroll,
                                               text_color=(0, 0, 0, 1))
                self._scenarios_keys_box = k_box

            for campaign, scenarios in by_campaign.items():
                short = campaign.campaign_name.replace("Fall of the Trident", "FotT")
                base_rgb = _CAMPAIGN_TILE_COLORS.get(campaign.name, (0.5, 0.5, 0.5))
                content = BoxLayout(orientation="horizontal", spacing=dp(8))
                left = BoxLayout(orientation="vertical", spacing=dp(6))
                frow = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(34),
                                 spacing=dp(6), padding=(dp(4), 0))
                fl = Label(text="[color=9C9CA3]Show[/color]", markup=True, size_hint_x=None,
                           width=dp(44), font_size=dp(13))
                frow.add_widget(fl)
                fbtns = {}
                for key, text in (("all", "All"), ("open", "In logic"), ("hide", "Hide all-found")):
                    b = ToggleButton(text=text, group=f"_aom_scen_filter_{campaign.name}",
                                     allow_no_selection=False, size_hint_x=None, font_size=dp(13))
                    b.bind(texture_size=lambda w, ts: setattr(w, "width", ts[0] + dp(28)))
                    b.bind(on_press=lambda _b, k=key: self._scen_set_filter(k))
                    frow.add_widget(b)
                    fbtns[key] = b
                frow.add_widget(Widget())
                left.add_widget(frow)
                scroll = ScrollView(do_scroll_x=False, always_overscroll=False)
                grid = GridLayout(cols=2, size_hint_y=None, spacing=dp(8), padding=dp(4))
                grid.bind(minimum_height=grid.setter("height"))
                left.bind(width=lambda w, v, g=grid: setattr(g, "cols", 2 if v >= dp(620) else 1))
                scroll.add_widget(grid)
                left.add_widget(scroll)
                content.add_widget(left)

                d_scroll = ScrollView(do_scroll_x=False, always_overscroll=False, size_hint_x=None, width=dp(380))
                content.bind(width=lambda w, v, d=d_scroll: setattr(d, "width", max(dp(260), min(dp(380), v * 0.38))))
                with d_scroll.canvas.before:
                    Color(0.125, 0.125, 0.14, 1)
                    d_bg = Rectangle()
                d_scroll.bind(pos=lambda w, p, r=d_bg: setattr(r, "pos", p),
                              size=lambda w, sz, r=d_bg: setattr(r, "size", sz))
                d_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(2),
                                  padding=(dp(14), dp(12), dp(14), dp(16)))
                d_box.bind(minimum_height=d_box.setter("height"))
                d_scroll.add_widget(d_box)
                content.add_widget(d_scroll)

                idx = self._scenarios_tabbar.add_tab(
                    short, (base_rgb[0], base_rgb[1], base_rgb[2], 0.7), content,
                )
                self._campaign_subtabs[campaign.name] = (idx, short, campaign.id)
                btn = self._scenarios_tabbar._buttons[idx]
                btn.halign = "center"
                btn.valign = "middle"
                btn.bind(size=lambda b, sz: setattr(b, "text_size", (sz[0] - dp(44), sz[1])))
                tab_sq = _LogicSquare(side=dp(20))
                btn.add_widget(tab_sq)
                btn.bind(pos=lambda b, p, q=tab_sq: setattr(q, "pos", (b.x + dp(12), b.center_y - q.height / 2)),
                         size=lambda b, sz, q=tab_sq: setattr(q, "pos", (b.x + dp(12), b.center_y - q.height / 2)))
                self._scen_tab_squares[campaign.name] = tab_sq

                tiles = []
                for s in scenarios:
                    tile = _ScenarioTile(
                        sid=s.global_number, display=s.display_name, stripe_rgb=base_rgb,
                        on_pick=lambda cn=campaign.name, sid=s.global_number: self._scen_pick(cn, sid),
                    )
                    self._scenario_tile_widgets[s.global_number] = tile
                    tiles.append(tile)
                self._scen_camp_views[campaign.name] = (grid, tiles, d_box, fbtns)

        # --- Campaign sub-tabs: tiles, filter, detail panel ------------------
        flt = self._scen_filter
        camp_states: dict = {}
        for campaign, scenarios in by_campaign.items():
            view = self._scen_camp_views.get(campaign.name)
            if view is None:
                continue
            grid, tiles, d_box, fbtns = view
            for key, b in fbtns.items():
                b.state = "down" if key == flt else "normal"
            all_states = []
            all_rows = []
            shown = []
            for tile in tiles:
                rows = checks.get(tile.sid, [])
                states = [st for _n, _k, st, _h in rows]
                all_states.extend(states)
                all_rows.extend(rows)
                summary = _logic_state(states)
                if flt == "open" and "green" not in states:
                    continue
                if flt == "hide" and summary == "grey":
                    continue
                shown.append(tile)
            sel = self._scen_sel.get(campaign.name)
            if sel not in [t.sid for t in shown]:
                pick = next((t for t in shown if "green" in [r[2] for r in checks.get(t.sid, [])]),
                            shown[0] if shown else None)
                sel = pick.sid if pick else None
                self._scen_sel[campaign.name] = sel
            grid.clear_widgets()
            if not shown:
                grid.add_widget(Label(text="[color=9C9CA3]Nothing matches this filter.[/color]",
                                      markup=True, font_size=dp(15), size_hint_y=None, height=dp(60)))
            for tile in shown:
                god_txt = self._scen_god_markup(a["gods"].get(tile.sid, ""))
                tile.apply(checks.get(tile.sid, []), god_txt, tile.sid == sel)
                grid.add_widget(tile)
            s_obj = next((s for s in scenarios if s.global_number == sel), None)
            self._scen_build_detail(d_box, s_obj, checks.get(sel, []), a["gods"].get(sel, ""))

            summary = _logic_state(all_states)
            camp_states[campaign.name] = (summary, all_states)
            self._scen_tab_squares[campaign.name].set_state(summary, _best_hint(all_rows))
            idx, short, camp_id = self._campaign_subtabs[campaign.name]
            n_green = all_states.count("green")
            camp_locked = not bool(a["camp_open"].get(camp_id, False))
            sub = ("all found" if summary == "grey" else "locked" if camp_locked
                   else "no available checks" if summary == "red"
                   else f"{n_green} in logic" if n_green else "out of logic")
            self._scenarios_tabbar.set_button_text(idx, f"{short}\n[size={int(dp(12))}]{sub}[/size]")
            self._scenarios_tabbar.set_tab_locked(idx, camp_locked)
            if 0 <= idx < len(self._scenarios_tabbar._buttons):
                tab_btn = self._scenarios_tabbar._buttons[idx]
                base_rgb = _CAMPAIGN_TILE_COLORS.get(campaign.name, (0.5, 0.5, 0.5))
                new_base = ((0.35, 0.35, 0.35, 0.7) if summary == "grey"
                            else (base_rgb[0], base_rgb[1], base_rgb[2], 0.7))
                tab_btn._base_bg = new_base
                if not tab_btn._locked:
                    tab_btn._own_bg_col.rgba = new_base

        if self._scenarios_tabbar._buttons and \
           all(b.state == "normal" for b in self._scenarios_tabbar._buttons):
            self._scenarios_tabbar.select(0)

        # --- Overview: one numbered square per scenario + "in logic now" ----
        ov = self._scenarios_overview
        if ov is not None:
            ov.clear_widgets()
            for campaign, scenarios in by_campaign.items():
                base = _CAMPAIGN_TILE_COLORS.get(campaign.name, (0.7, 0.7, 0.7))
                hex_col = "{:02X}{:02X}{:02X}".format(int(base[0] * 255), int(base[1] * 255), int(base[2] * 255))
                _summary, states = camp_states.get(campaign.name, ("grey", []))
                head = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(28))
                nm = Label(text=f"[b][color={hex_col}]{campaign.campaign_name}[/color][/b]", markup=True,
                           font_size=dp(16), halign="left", valign="middle")
                nm.bind(size=nm.setter("text_size"))
                fd = Label(text=f"[color=B4B4BA]{states.count('found')}/{len(states)} found[/color]",
                           markup=True, font_size=dp(13), halign="right", valign="middle",
                           size_hint_x=None, width=dp(140))
                fd.bind(size=fd.setter("text_size"))
                head.add_widget(nm)
                head.add_widget(fd)
                ov.add_widget(head)
                sq_row = StackLayout(orientation="lr-tb", spacing=dp(6), size_hint_y=None)
                sq_row.bind(minimum_height=sq_row.setter("height"))
                for s in scenarios:
                    rows = checks.get(s.global_number, [])
                    st = _logic_state([r[2] for r in rows])
                    sq_row.add_widget(_NumberedSquare(
                        side=dp(44), number=str(s.chapter), state=st,
                        hint=_best_hint(rows),
                        on_pick=lambda cn=campaign.name, sid=s.global_number: self._scen_open(cn, sid),
                    ))
                ov.add_widget(sq_row)

            nb = self._scen_now_box
            nb.clear_widgets()
            now = []
            for campaign, scenarios in by_campaign.items():
                for s in scenarios:
                    rows = checks.get(s.global_number, [])
                    n = sum(1 for r in rows if r[2] == "green")
                    if n:
                        now.append((campaign, s, n, _logic_state([r[2] for r in rows])))
            total_now = sum(n for _c, _s, n, _st in now)
            t1 = Label(text="[color=9C9CA3]IN LOGIC NOW[/color]", markup=True, font_size=dp(12),
                       halign="left", valign="bottom", size_hint_y=None, height=dp(20))
            t1.bind(size=t1.setter("text_size"))
            t2 = Label(text=f"[b]{total_now} check{'' if total_now == 1 else 's'} in "
                            f"{len(now)} scenario{'' if len(now) == 1 else 's'}[/b]", markup=True,
                       font_size=dp(18), halign="left", valign="middle", size_hint_y=None, height=dp(34))
            t2.bind(size=t2.setter("text_size"))
            nb.add_widget(t1)
            nb.add_widget(t2)
            for campaign, s, n, st in now:
                row = _PickBox(orientation="horizontal", size_hint_y=None, height=dp(40), spacing=dp(10),
                               padding=(dp(8), 0),
                               on_pick=lambda cn=campaign.name, sid=s.global_number: self._scen_open(cn, sid))
                with row.canvas.before:
                    Color(0.16, 0.16, 0.18, 1)
                    rbg = Rectangle()
                row.bind(pos=lambda w, p, r=rbg: setattr(r, "pos", p),
                         size=lambda w, sz, r=rbg: setattr(r, "size", sz))
                aq = AnchorLayout(size_hint_x=None, width=dp(24))
                aq.add_widget(_LogicSquare(side=dp(22), state=st))
                row.add_widget(aq)
                lbl = Label(text=s.display_name, font_size=dp(14), halign="left", valign="middle",
                            shorten=True, shorten_from="right")
                lbl.bind(size=lbl.setter("text_size"))
                row.add_widget(lbl)
                cnt = Label(text=f"[b][color=6FE08A]{n}[/color][/b]", markup=True, font_size=dp(15),
                            size_hint_x=None, width=dp(30))
                row.add_widget(cnt)
                nb.add_widget(row)

        # --- Keys tab: scenario -> gate item, so a player can look up the
        # exact item name to !hint for the scenario they want to play. ------
        kb = getattr(self, "_scenarios_keys_box", None)
        if kb is not None:
            scenario_to_gate_id = a["gate_of"]
            gate_display_names = a["gate_names"]
            held_gates = a["held"]
            kb.clear_widgets()
            gate_to_scenarios: dict = {}
            for _sid, _gid in scenario_to_gate_id.items():
                gate_to_scenarios.setdefault(_gid, []).append(_sid)
            all_gates  = sorted(gate_to_scenarios)
            held_count = sum(1 for g in all_gates if g in held_gates)
            noun = "Scenario Keys" if mk == 1 else "Key Rings"

            kb.add_widget(Label(
                text=f"[b]{noun}[/b]   {held_count}/{len(all_gates)} found",
                markup=True, halign="center", valign="middle",
                size_hint_y=None, height=dp(40), font_size=dp(20),
            ))
            _hint = Label(
                text="[color=909090]Type [b]!hint <item name>[/b] in the server chat "
                     "to locate a key you are missing.[/color]",
                markup=True, halign="center", valign="middle",
                size_hint_y=None, height=dp(24), font_size=dp(12),
            )
            _hint.bind(size=_hint.setter("text_size"))
            kb.add_widget(_hint)

            # Example uses a gate that actually exists in this slot, so it
            # stays copy-pasteable under both key modes.
            _example = gate_display_names.get(
                all_gates[0], "Scenario Key Ring 2",
            ) if all_gates else "Scenario Key Ring 2"
            _ex_lbl = Label(
                text=f'[color=909090]"[b]!hint {_example}[/b]", for example[/color]',
                markup=True, halign="center", valign="middle",
                size_hint_y=None, height=dp(22), font_size=dp(12),
            )
            _ex_lbl.bind(size=_ex_lbl.setter("text_size"))
            kb.add_widget(_ex_lbl)

            current_campaign = None
            for s_obj in aomScenarioData:
                gid = scenario_to_gate_id.get(s_obj.global_number)
                if gid is None:
                    continue
                if s_obj.campaign.id in disabled or s_obj.campaign.id == 7:
                    continue
                if s_obj.campaign is not current_campaign:
                    current_campaign = s_obj.campaign
                    c_base = _CAMPAIGN_TILE_COLORS.get(current_campaign.name, (0.7, 0.7, 0.7))
                    c_hex  = "{:02X}{:02X}{:02X}".format(
                        int(c_base[0] * 255), int(c_base[1] * 255), int(c_base[2] * 255),
                    )
                    _ch = Label(
                        text=f"[b][color={c_hex}]{current_campaign.campaign_name}[/color][/b]",
                        markup=True, halign="left", valign="bottom",
                        size_hint_y=None, height=dp(30), font_size=dp(15),
                    )
                    _ch.bind(size=_ch.setter("text_size"))
                    kb.add_widget(_ch)

                held      = gid in held_gates
                gate_name = gate_display_names.get(gid, f"Gate {gid}")
                name_col  = "9FD79F" if held else "D0D0D0"
                gate_col  = "6FA86F" if held else "E8B44A"
                k_row = BoxLayout(
                    orientation="horizontal", size_hint_y=None,
                    height=dp(26), spacing=dp(8),
                )
                _kn = Label(
                    text=f"[color={name_col}]{'[b]v[/b]' if held else '  '}  "
                         f"{s_obj.display_name}[/color]",
                    markup=True, halign="left", valign="middle",
                    size_hint_x=0.55, shorten=True, shorten_from="right",
                )
                _kn.bind(size=_kn.setter("text_size"))
                _kg = Label(
                    text=f"[color={gate_col}]{gate_name}[/color]",
                    markup=True, halign="right", valign="middle",
                    size_hint_x=0.45, shorten=True, shorten_from="left",
                )
                _kg.bind(size=_kg.setter("text_size"))
                k_row.add_widget(_kn)
                k_row.add_widget(_kg)
                kb.add_widget(k_row)

    def update_atlantis_status(self, text: str = "", green: bool = False) -> None:
        """Atlantis readout: green when open, gold while in progress, hidden
        when `text` is empty.  Caller: `_update_atlantis_ui` in ApClient.py."""
        def _update(dt):
            self._atlantis_chip.set_value(text, "44FF44" if green else "FFD700")
            self._refresh_status_strip()
        Clock.schedule_once(_update)

    def update_shop_status(self, gems=None) -> None:
        """Gem readout; hidden when `gems` is None (gem shop off) or 0."""
        def _update(dt):
            self._gems_chip.set_value(f"Gems {gems}" if gems else "", "44FF44")
            self._refresh_status_strip()
        Clock.schedule_once(_update)

    def update_trap_status(self, queue_size: int = 0, next_trap_name: str = "") -> None:
        """Trap readout; hidden when the queue is empty."""
        def _update(dt):
            label = f"Traps {queue_size} · next: {next_trap_name}" if queue_size > 0 else ""
            self._traps_chip.set_value(label, "E0705F")
            self._refresh_status_strip()
        Clock.schedule_once(_update)

    # -------------------------------------------------------------------------
    # Civilizations Tab
    # -------------------------------------------------------------------------
    # One section per active civ: Generic first, then Greek/Egyptian/Norse/
    # Atlantean.  Skips civs that are excluded from the seed.  Rebuilds the
    # section skeleton on first call, then only rewrites item-row content on
    # every subsequent update so layout is stable.
    # -------------------------------------------------------------------------

    _AGE_HEX   = ["737373", "33BF33", "4D8CFF", "BF4DFF"]
    _AGE_NAMES = ["Archaic", "Classical", "Heroic", "Mythic"]

    _CIV_HEADER_HEX = {
        "Generic":   "FF4444",   # red
        "Greek":     "4D4DFF",   # blue
        "Egyptian":  "FFE033",   # yellow
        "Norse":     "CC7070",   # rusty red
        "Atlantean": "00FFFF",   # teal
        "Chinese":   "FF69B4",   # pink
        "Japanese":  "166E2D",   # forest green
        "Aztec":     "FF8C00",   # orange
    }

    def build_civs_tab(self) -> None:
        """Lazy-build the Civilizations tab (called from update_civs_view).
        Sub-tabs (Summary + one per civ) are added on the first update so the
        skeleton can be torn down and rebuilt when the active-civ set changes."""
        if getattr(self, "_civs_tab", None) is not None:
            return
        root_box = BoxLayout(
            orientation="vertical",
            padding=(dp(6), dp(6), dp(6), dp(4)),
            spacing=dp(4),
        )
        # Global "items still in multiworld" banner pinned above the sub-tabs.
        gml = Label(
            text="", markup=True, halign="left", valign="middle",
            size_hint_y=None, height=dp(36), font_size=dp(22),
        )
        gml.bind(size=gml.setter("text_size"))
        root_box.add_widget(gml)

        tabbar = _WrapTabBar(cols=4, btn_height=dp(44))
        root_box.add_widget(tabbar)

        try:
            self.add_client_tab("Civilizations", root_box)
        except Exception as ex:
            logging.getLogger(__name__).warning(f"Could not add Civilizations tab: {ex}")
            return
        self._civs_tab               = root_box
        self._civs_tabbar            = tabbar
        self._civs_global_missing_lbl = gml
        self._civ_section_widgets: dict = {}
        self._civ_subtab_index: dict  = {}   # civ -> int (button index)
        self._civs_summary_box        = None

    def update_civs_view(
        self,
        received_ids: list,
        excluded_civs,
        random_major_gods: bool,
        pool_counts: dict | None = None,
    ) -> None:
        """Refresh the Civilizations tab.

        Args:
            received_ids:      Full list of received AP item IDs (may have duplicates).
            excluded_civs:     Civs absent from this seed (their sections are omitted).
            random_major_gods: Whether Atlantean items exist in this seed.
            pool_counts:       Item ID -> copies in this seed (slot_data
                               item_pool_counts); older seeds count the catalog.
        """
        def _update(dt):
            from ..items.Items import (
                aomItemData,
                AgeUnlock,
                UnitUnlockProgression, UnitUnlockUseful,
                MythUnitUnlockProgression, MythUnitUnlockUseful, MythUnitUnlockFiller,
                AtlanteanUnitUnlockProgression, AtlanteanUnitUnlockUseful, AtlanteanMythUnitUnlock,
                ChineseUnitUnlockProgression, ChineseUnitUnlockUseful, ChineseMythUnitUnlock,
                JapaneseUnitUnlockProgression, JapaneseUnitUnlockUseful, JapaneseMythUnitUnlock,
                AztecUnitUnlockProgression, AztecUnitUnlockUseful, AztecMythUnitUnlock,
                VillagerCarryCapacity,
                TitanAgeUnlock,
                ProgressiveWonder,
                StartingResources, StartingResourcesLarge,
                PassiveIncome, PassiveIncomeLarge,
                RelicTrickle, RelicEffect,
                StartingArmy, StartingArmyUseful,
                UnitStatBonus,
                HeroStatBoost, HeroStatBoostFiller,
                HeroSpecialEffect, HeroActionBoost,
                ArkantosHousing, ChironSwimmingLessons,
                FavorOnHumanKill, FavorOnMythKill,
                GenericVillagerDiscount,
                StartingEconomyTech, StartingMilitaryTech,
                StartingDockTech, StartingBuildingsTech,
                Victory, Campaign, FinalUnlock, Trap, Gem, ProgressiveShopInfo, ScenarioKey,
            )
            from collections import Counter

            self.build_civs_tab()
            if not hasattr(self, "_civs_tabbar"):
                return

            counts     = Counter(received_ids)
            received_s = set(received_ids)

            # --- Determine active civs -------------------------------------------
            _CIV_ORDER  = ["Generic", "Greek", "Egyptian", "Norse", "Atlantean", "Chinese", "Japanese", "Aztec"]
            active_civs = []
            for _civ in _CIV_ORDER:
                if _civ in ("Atlantean", "Chinese", "Japanese", "Aztec") and not random_major_gods:
                    continue
                if _civ != "Generic" and _civ in excluded_civs:
                    continue
                active_civs.append(_civ)

            # --- Item-type sets ---------------------------------------------------
            _CIV_TYPES  = (
                AgeUnlock,
                UnitUnlockProgression, UnitUnlockUseful,
                MythUnitUnlockProgression, MythUnitUnlockUseful, MythUnitUnlockFiller,
                AtlanteanUnitUnlockProgression, AtlanteanUnitUnlockUseful, AtlanteanMythUnitUnlock,
                ChineseUnitUnlockProgression, ChineseUnitUnlockUseful, ChineseMythUnitUnlock,
                JapaneseUnitUnlockProgression, JapaneseUnitUnlockUseful, JapaneseMythUnitUnlock,
                AztecUnitUnlockProgression, AztecUnitUnlockUseful, AztecMythUnitUnlock,
                VillagerCarryCapacity,
            )
            # Types that are never counted as "in multiworld" items for display
            _SKIP_TYPES = (Victory, Campaign, FinalUnlock, Trap, Gem, ProgressiveShopInfo, ScenarioKey)
            # Unit/myth training unlocks — shown with checkmarks
            _UNIT_TYPES = (UnitUnlockProgression, UnitUnlockUseful,
                           AtlanteanUnitUnlockProgression, AtlanteanUnitUnlockUseful,
                           ChineseUnitUnlockProgression, ChineseUnitUnlockUseful,
                           JapaneseUnitUnlockProgression, JapaneseUnitUnlockUseful,
                           AztecUnitUnlockProgression, AztecUnitUnlockUseful)
            _MYTH_TYPES = (MythUnitUnlockProgression, MythUnitUnlockUseful,
                           MythUnitUnlockFiller, AtlanteanMythUnitUnlock,
                           ChineseMythUnitUnlock, JapaneseMythUnitUnlock, AztecMythUnitUnlock)
            # Misc: civ-specific but not unit/myth/age — shown only when received
            _MISC_TYPES = (VillagerCarryCapacity,)

            def _item_culture(item):
                t = item.type
                if isinstance(t, _CIV_TYPES):
                    c = getattr(t, "culture", None)
                    if c:
                        return c
                    un = getattr(t, "unit_name", "")
                    for _c in ("Greek", "Egyptian", "Norse", "Atlantean", "Chinese", "Japanese", "Aztec"):
                        if _c in un:
                            return _c
                return None

            def _is_generic(item):
                return (
                    not isinstance(item.type, _CIV_TYPES)
                    and not isinstance(item.type, _SKIP_TYPES)
                )

            def _get_age_item(culture):
                return next(
                    (it for it in aomItemData
                     if isinstance(it.type, AgeUnlock)
                     and getattr(it.type, "culture", None) == culture),
                    None,
                )

            def _civ_has_titan(culture):
                """True if the civ can research Secrets of the Titans — i.e. the
                player holds 4 Progressive Age Unlocks for the civ (the Titan
                tier), or, for pre-overhaul seeds, the retired per-civ Titan
                item."""
                age_it = _get_age_item(culture)
                if age_it and counts.get(age_it.id, 0) >= 4:
                    return True
                it = next(
                    (i for i in aomItemData
                     if isinstance(i.type, TitanAgeUnlock)
                     and getattr(i.type, "culture", None) == culture),
                    None,
                )
                return bool(it and counts.get(it.id, 0) > 0)

            def _civ_items_all(culture):
                """All non-AgeUnlock items that belong to `culture`."""
                return [
                    it for it in aomItemData
                    if not isinstance(it.type, AgeUnlock)
                    and _item_culture(it) == culture
                ]

            def _generic_items_all():
                return [it for it in aomItemData if _is_generic(it)]

            def _age_markup(age_count):
                """Four coloured age badges; past ages bright, future ages dim."""
                parts = []
                for i in range(4):
                    name  = self._AGE_NAMES[i]
                    hx    = self._AGE_HEX[i]
                    if i <= age_count:
                        parts.append(f"[b][color={hx}] {name} [/color][/b]")
                    else:
                        parts.append(f"[color=444444] {name} [/color]")
                return "  ".join(parts)

            def _in_seed(it):
                return pool_counts.get(it.id, 0) if pool_counts else 1

            def _got(it):
                return min(counts.get(it.id, 0), _in_seed(it))

            # --- Compute global missing count (no traps, no skip types) ----------
            # Count every copy of each non-skip item in this seed's pool; older
            # seeds count each catalog item of an active civ (or generic) once.
            all_countable = [
                it for it in aomItemData
                if not isinstance(it.type, _SKIP_TYPES)
                and (
                    pool_counts
                    or _is_generic(it)
                    or _item_culture(it) in active_civs
                    or isinstance(it.type, AgeUnlock)
                )
            ]
            global_in_seed  = sum(_in_seed(it) for it in all_countable)
            global_received = sum(_got(it) for it in all_countable)
            global_missing  = global_in_seed - global_received

            # --- Skeleton build (once per active-civ set) ----------------------
            cached_civs = set(k for k in self._civ_section_widgets.keys() if k != "_summary_")
            if cached_civs != set(active_civs):
                self._civs_tabbar.clear_tabs()
                self._civ_section_widgets = {}
                self._civ_subtab_index    = {}
                self._civs_summary_box    = None

                # --- Summary tab (default) ---
                summary_scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, always_overscroll=False, do_scroll_y=True)
                summary_box    = BoxLayout(
                    orientation="vertical", size_hint_y=None,
                    spacing=dp(6), padding=(dp(8), dp(8), dp(8), dp(8)),
                )
                summary_box.bind(minimum_height=summary_box.setter("height"))
                summary_scroll.add_widget(summary_box)
                self._civs_tabbar.add_tab("Summary", (0.35, 0.35, 0.35, 0.7), summary_scroll)
                self._civs_summary_box = summary_box
                self._civ_section_widgets["_summary_"] = {"section": summary_box}

                # --- One tab per active civ ---
                for civ in active_civs:
                    hdr_hex = self._CIV_HEADER_HEX.get(civ, "AAAAAA")
                    scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, always_overscroll=False, do_scroll_y=True)
                    section = BoxLayout(
                        orientation="vertical", size_hint_y=None,
                        spacing=dp(1), padding=(dp(8), dp(8), dp(8), dp(8)),
                    )
                    section.bind(minimum_height=section.setter("height"))
                    scroll.add_widget(section)
                    idx = self._civs_tabbar.add_tab(civ, _hex_rgba(hdr_hex, 0.7), scroll)
                    self._civ_subtab_index[civ] = idx

                    header = Label(
                        text=f"[b][color={hdr_hex}]{civ}[/color][/b]",
                        markup=True, halign="left", valign="middle",
                        size_hint_y=None, height=dp(41), font_size=dp(29),
                    )
                    header.bind(size=header.setter("text_size"))
                    section.add_widget(header)

                    age_lbl = None
                    if civ != "Generic":
                        age_lbl = Label(
                            text="", markup=True, halign="left", valign="middle",
                            size_hint_y=None, height=dp(29), font_size=dp(18),
                        )
                        age_lbl.bind(size=age_lbl.setter("text_size"))
                        section.add_widget(age_lbl)

                    items_box = BoxLayout(
                        orientation="vertical", size_hint_y=None, spacing=dp(0),
                    )
                    items_box.bind(minimum_height=items_box.setter("height"))
                    section.add_widget(items_box)

                    self._civ_section_widgets[civ] = {
                        "section":   section,
                        "age_lbl":   age_lbl,
                        "items_box": items_box,
                    }

                # Default to Summary tab
                self._civs_tabbar.select(0)

            # --- Update global missing label -------------------------------------
            if self._civs_global_missing_lbl is not None:
                if global_missing > 0:
                    self._civs_global_missing_lbl.text = (
                        f"[b][color=FF8844]{global_missing} item{'' if global_missing == 1 else 's'} "
                        f"still in the multiworld[/color][/b]"
                    )
                else:
                    self._civs_global_missing_lbl.text = (
                        "[b][color=44FF44]All items received![/color][/b]"
                    )

            # --- Per-update content refresh ------------------------------------
            def _mkrow(text_markup, h=dp(23), fs=dp(16)):
                lbl = Label(
                    text=text_markup, markup=True,
                    halign="left", valign="middle",
                    size_hint_y=None, height=h, font_size=fs,
                )
                lbl.bind(size=lbl.setter("text_size"))
                return lbl

            def _subhdr(title, color="CCCCCC"):
                return _mkrow(
                    f"[b][color={color}]  {title}[/color][/b]",
                    h=dp(26), fs=dp(17),
                )

            # Checkmark rows: green tick if received, dark red X if missing
            # Missing item text is very dark (363636 ≈ 20 % darker than 444444)
            def _itemrow(display_name, has_it):
                col      = "DDFFDD" if has_it else "363636"
                icon     = "\u2714" if has_it else "\u2718"
                icon_col = "44FF44" if has_it else "5C1A1A"
                return _mkrow(
                    f"[color={icon_col}]    {icon}[/color] [color={col}]{display_name}[/color]"
                )

            # Per-civ strength for Summary tab + sub-tab titles.
            strength: dict = {}

            for civ, refs in self._civ_section_widgets.items():
                if civ == "_summary_":
                    continue
                ib      = refs["items_box"]
                age_ref = refs["age_lbl"]
                ib.clear_widgets()

                # Compute received/total for tab title + Summary bars.
                if civ == "Generic":
                    _civset = _generic_items_all()
                else:
                    _civset = _civ_items_all(civ)
                _civ_total = sum(_in_seed(it) for it in _civset if not isinstance(it.type, _SKIP_TYPES))
                _civ_recv  = sum(_got(it) for it in _civset if not isinstance(it.type, _SKIP_TYPES))
                _civ_pct   = (_civ_recv * 100 // _civ_total) if _civ_total > 0 else 0
                strength[civ] = (_civ_recv, _civ_total, _civ_pct)

                # Update sub-tab title with %.
                _idx = self._civ_subtab_index.get(civ)
                if _idx is not None:
                    self._civs_tabbar.set_button_text(_idx, f"{civ} {_civ_pct}%")

                if civ == "Generic":
                    # ---- Generic: received non-civ items grouped by category ----
                    all_gen = _generic_items_all()
                    # (group_name, types, header_hex_color)
                    _GEN_GROUPS = [
                        ("Starting Resources",  (StartingResources, StartingResourcesLarge),   "FFD24D"),
                        ("Passive Income",       (PassiveIncome, PassiveIncomeLarge,
                                                  FavorOnHumanKill, FavorOnMythKill),           "55DD66"),
                        ("Relic Trickles",       (RelicTrickle,),                                "55C8E6"),
                        ("Relic Effects",        (RelicEffect,),                                 "C088FF"),
                        ("Starting Army",        (StartingArmy, StartingArmyUseful),             "FF9933"),
                        ("Unit Stat Bonuses",    (UnitStatBonus,),                               "FF6F6F"),
                        ("Villager Discounts",   (GenericVillagerDiscount,),                     "B8E04D"),
                        ("Starting Techs",       (StartingEconomyTech, StartingMilitaryTech,
                                                  StartingDockTech, StartingBuildingsTech),     "4DBFFF"),
                    ]
                    for grp_name, grp_types, hdr_col in _GEN_GROUPS:
                        grp = [
                            (it, counts.get(it.id, 0)) for it in all_gen
                            if isinstance(it.type, grp_types)
                            and counts.get(it.id, 0) > 0
                        ]
                        if not grp:
                            continue
                        ib.add_widget(_subhdr(grp_name, color=hdr_col))
                        if grp_name in ("Starting Resources", "Passive Income"):
                            # Consolidate duplicates/tiers sharing the same label,
                            # summing the leading "+N" amount * count.  e.g.
                            # +0.1 and +0.5 Favor trickle rate -> +0.6 Favor trickle rate
                            _sums: dict = {}
                            _plain: list = []
                            for it, n in grp:
                                if isinstance(it.type, (FavorOnHumanKill, FavorOnMythKill)):
                                    _plain.append((it, n))
                                    continue
                                _tok, _, _label = it.item_name.partition(" ")
                                try:
                                    _val = float(_tok.lstrip("+"))
                                except ValueError:
                                    _label, _val = it.item_name, 0.0
                                _sums[_label] = _sums.get(_label, 0.0) + _val * n
                            for _label, _total in _sums.items():
                                if abs(_total - round(_total)) < 1e-9:
                                    _num = str(int(round(_total)))
                                else:
                                    _num = ("%.2f" % _total).rstrip("0").rstrip(".")
                                ib.add_widget(
                                    _mkrow(f"[color=EEEEEE]    \u2022 +{_num} {_label}[/color]")
                                )
                        else:
                            _plain = grp
                        for it, n in _plain:
                            sfx = f" [color=AAAAAA]x{n}[/color]" if n > 1 else ""
                            ib.add_widget(
                                _mkrow(f"[color=EEEEEE]    \u2022 {it.item_name}[/color]{sfx}")
                            )

                    # Wonders: each Progressive Wonder received unlocks the
                    # next tier of wonder perks.  List every currently-unlocked
                    # upgrade (omit the section entirely when none are held).
                    _wonder_item = next(
                        (it for it in all_gen if isinstance(it.type, ProgressiveWonder)),
                        None,
                    )
                    _wonder_n = counts.get(_wonder_item.id, 0) if _wonder_item else 0
                    if _wonder_n > 0:
                        # Summarize cumulative perks rather than listing each tier:
                        # collapse age (Mythic vs any) and cost (20% vs 40%) into a
                        # single line apiece.  Order: age, cost, build speed, anywhere.
                        _wonder_lines = []
                        if _wonder_n >= 5:
                            _wonder_lines.append("Wonders can be built in any age")
                        else:
                            _wonder_lines.append("Wonders can be built at the Mythic Age")
                        if _wonder_n >= 6:
                            _wonder_lines.append("Wonders cost 40% less")
                        elif _wonder_n >= 2:
                            _wonder_lines.append("Wonders cost 20% less")
                        if _wonder_n >= 3:
                            _wonder_lines.append("Wonders build 35% faster")
                        if _wonder_n >= 4:
                            _wonder_lines.append("Wonders can be built anywhere")
                        ib.add_widget(_subhdr("Wonders", color="6A0DAD"))
                        for _wt in _wonder_lines:
                            ib.add_widget(
                                _mkrow(f"[color=EEEEEE]    \u2022 {_wt}[/color]")
                            )

                    # Hero Items: one sub-header per hero, Arkantos first then
                    # alphabetical.  Different gold shade so heroes stand out
                    # from category sub-headers above.
                    _HERO_TYPES = (HeroStatBoost, HeroStatBoostFiller,
                                   HeroSpecialEffect, HeroActionBoost, ArkantosHousing,
                                   ChironSwimmingLessons)
                    hero_items_all = [
                        it for it in all_gen
                        if isinstance(it.type, _HERO_TYPES)
                        and counts.get(it.id, 0) > 0
                    ]
                    if hero_items_all:
                        def _hero_name(it):
                            if isinstance(it.type, ArkantosHousing):
                                return "Kastor" if it.item_name.startswith("Kastor") else "Arkantos"
                            if isinstance(it.type, ChironSwimmingLessons):
                                return "Chiron"
                            h = getattr(it.type, "hero", "") or ""
                            return h[:-3] if h.endswith("SPC") else h
                        def _hero_sort_key(it):
                            h = _hero_name(it)
                            return (0, it.item_name) if h == "Arkantos" else (1, h, it.item_name)
                        hero_items_all.sort(key=_hero_sort_key)
                        # Group by hero, emit subheader per hero.
                        _last_hero = None
                        _HERO_HEX = "F2C84A"   # warm gold for hero subheaders
                        for it in hero_items_all:
                            h = _hero_name(it)
                            if h != _last_hero:
                                ib.add_widget(_subhdr(h, color=_HERO_HEX))
                                _last_hero = h
                            ib.add_widget(
                                _mkrow(f"[color=EEEEEE]    \u2022 {it.item_name}[/color]")
                            )

                else:
                    # ---- Civ section: age bar, unit unlocks, myth unlocks, misc --
                    age_item  = _get_age_item(civ)
                    age_count = counts.get(age_item.id, 0) if age_item else 0
                    if age_ref is not None:
                        _age_txt = "  " + _age_markup(min(age_count, 3))
                        # If the civ can research Secrets of the Titans, show a
                        # bright-orange "Titan" badge just past Mythic, using the
                        # same separation/padding as the other age badges;
                        # nothing while still Titan-locked.
                        if _civ_has_titan(civ):
                            _age_txt += "  [b][color=FF8C1A] Titan [/color][/b]"
                        age_ref.text = _age_txt

                    all_civ = _civ_items_all(civ)

                    # Unit Unlocks — checkmark rows (show all, dim if missing)
                    unit_items = [
                        (it, counts.get(it.id, 0)) for it in all_civ
                        if isinstance(it.type, _UNIT_TYPES)
                    ]
                    if unit_items:
                        ib.add_widget(_subhdr("Can Train"))
                        for it, n in unit_items:
                            _uname = it.item_name
                            if _uname.lower().startswith("can train "):
                                _uname = _uname[len("can train "):]
                            _has_u = n > 0
                            if _has_u:
                                ib.add_widget(_mkrow(
                                    f"[color=44FF44]    \u2714[/color] [b][color=DDFFDD]{_uname}[/color][/b]"
                                ))
                            else:
                                ib.add_widget(_mkrow(
                                    f"        [color=363636]{_uname}[/color]"
                                ))

                    # Myth Units: each age tier is a single checkmark row (no sub-bullets)
                    for age_name, age_hex in zip(
                        ["Classical", "Heroic", "Mythic"],
                        [self._AGE_HEX[1], self._AGE_HEX[2], self._AGE_HEX[3]],
                    ):
                        myth_age = [
                            (it, counts.get(it.id, 0)) for it in all_civ
                            if isinstance(it.type, _MYTH_TYPES)
                            and getattr(it.type, "age", None) == age_name
                        ]
                        if not myth_age:
                            continue
                        any_received = any(n > 0 for _, n in myth_age)
                        _myth_lbl_col = self._CIV_HEADER_HEX.get(civ, "CCCCCC") if any_received else "363636"
                        if any_received:
                            ib.add_widget(_mkrow(
                                f"[color=44FF44]    \u2714[/color]"
                                f" [b][color={_myth_lbl_col}]{age_name} Myth Units[/color][/b]"
                            ))
                        else:
                            ib.add_widget(_mkrow(
                                f"        [color={_myth_lbl_col}]{age_name} Myth Units[/color]"
                            ))

                    # Misc — civ-specific items that aren't unit/myth unlocks.
                    # Only show received items; omit the section entirely if none.
                    misc_received = [
                        it for it in all_civ
                        if isinstance(it.type, _MISC_TYPES)
                        and counts.get(it.id, 0) > 0
                    ]
                    if misc_received:
                        ib.add_widget(_subhdr("Misc"))
                        for it in misc_received:
                            ib.add_widget(
                                _mkrow(f"[color=EEEEEE]    \u2022 {it.item_name}[/color]")
                            )

            # --- Summary sub-tab: per-civ strength bars + overall ----------
            sb = self._civs_summary_box
            if sb is not None:
                sb.clear_widgets()
                sb.add_widget(Label(
                    text="[b]Civilization Strength[/b]",
                    markup=True, halign="center", valign="middle",
                    size_hint_y=None, height=dp(40), font_size=dp(22),
                ))
                # Overall = sum across civs.
                _tot_recv = sum(s[0] for s in strength.values())
                _tot_all  = sum(s[1] for s in strength.values())
                _tot_pct  = (_tot_recv * 100 // _tot_all) if _tot_all > 0 else 0
                _overall = BoxLayout(
                    orientation="horizontal", size_hint_y=None, height=dp(36), spacing=dp(8),
                )
                _ovl_lbl = Label(
                    text="[b]Overall[/b]", markup=True, halign="left", valign="middle",
                    size_hint_x=0.28,
                )
                _ovl_lbl.bind(size=_ovl_lbl.setter("text_size"))
                _overall.add_widget(_ovl_lbl)
                _overall.add_widget(ProgressBar(max=100, value=_tot_pct, size_hint_x=0.52))
                _ovl_pct = Label(
                    text=f"{_tot_recv}/{_tot_all}  ({_tot_pct}%)",
                    halign="right", valign="middle", size_hint_x=0.20,
                )
                _ovl_pct.bind(size=_ovl_pct.setter("text_size"))
                _overall.add_widget(_ovl_pct)
                sb.add_widget(_overall)

                # Thin separator.
                _sep = Label(
                    text="[color=303030]" + ("\u2500" * 80) + "[/color]",
                    markup=True, halign="left", valign="middle",
                    size_hint_y=None, height=dp(12), font_size=dp(10),
                )
                _sep.bind(size=_sep.setter("text_size"))
                sb.add_widget(_sep)

                for civ in active_civs:
                    recv, tot, pct = strength.get(civ, (0, 0, 0))
                    hdr_hex = self._CIV_HEADER_HEX.get(civ, "AAAAAA")

                    # Compute reachable-age and trainable-unit count for this civ.
                    # age_count caps at 3 (Mythic).  Trainable units = received
                    # UnitUnlock items (both regular and Atlantean variants).
                    if civ == "Generic":
                        # No age / trainable concept for Generic — skip extra rows.
                        _age_idx     = -1
                        _train_count = -1
                    else:
                        _aitem = _get_age_item(civ)
                        _age_idx = min(counts.get(_aitem.id, 0), 3) if _aitem else 0
                        _train_count = sum(
                            1 for it in _civ_items_all(civ)
                            if isinstance(it.type, _UNIT_TYPES)
                            and counts.get(it.id, 0) > 0
                        )

                    # Main row: name + bar + counts.
                    row = BoxLayout(
                        orientation="horizontal", size_hint_y=None, height=dp(36), spacing=dp(8),
                    )
                    _name = Label(
                        text=f"[b][color={hdr_hex}]{civ}[/color][/b]",
                        markup=True, halign="left", valign="middle", size_hint_x=0.28,
                    )
                    _name.bind(size=_name.setter("text_size"))
                    row.add_widget(_name)
                    row.add_widget(ProgressBar(max=100, value=pct, size_hint_x=0.52))
                    _pct_lbl = Label(
                        text=f"{recv}/{tot}  ({pct}%)",
                        halign="right", valign="middle", size_hint_x=0.20,
                    )
                    _pct_lbl.bind(size=_pct_lbl.setter("text_size"))
                    row.add_widget(_pct_lbl)
                    sb.add_widget(row)

                    # Indented age + trainable rows.
                    if _age_idx >= 0:
                        _age_name = self._AGE_NAMES[_age_idx]
                        _age_hex  = self._AGE_HEX[_age_idx]
                        age_row = Label(
                            text=f"      [b][color={_age_hex}]{_age_name} Age[/color][/b]",
                            markup=True, halign="left", valign="middle",
                            size_hint_y=None, height=dp(22), font_size=dp(15),
                        )
                        age_row.bind(size=age_row.setter("text_size"))
                        sb.add_widget(age_row)

                        train_row = Label(
                            text=f"      [color=DDDDDD]{_train_count} Trainable Unit"
                                 f"{'' if _train_count == 1 else 's'}[/color]",
                            markup=True, halign="left", valign="middle",
                            size_hint_y=None, height=dp(22), font_size=dp(15),
                        )
                        train_row.bind(size=train_row.setter("text_size"))
                        sb.add_widget(train_row)

                    # Small gap between civ entries.
                    _gap = Label(text="", size_hint_y=None, height=dp(6))
                    sb.add_widget(_gap)

                # Re-render Summary as 2-up grid (overwrites the per-civ rows
                # written above so we keep one canonical layout path).  Done as
                # a clear + rebuild so existing strength/_age_idx logic above
                # still computes for the per-civ tabs.
                self._build_summary_grid(sb, strength, active_civs, counts,
                                          _get_age_item, _civ_items_all,
                                          _UNIT_TYPES, _MYTH_TYPES)

        Clock.schedule_once(_update)

    # -------------------------------------------------------------------------
    # Civ Summary grid builder
    # -------------------------------------------------------------------------
    # Lays out the Summary sub-tab as a 2-column grid of cells, one cell per
    # civ + an "Overall" cell (top-left) and a "Generic" cell (top-right).
    # Each cell shows: civ name (in civ color), max reachable age (in age
    # color), trainable unit count (human-soldier + myth-unit items), and a
    # progress bar with x/n.  When new civilizations are added to
    # `_CIV_ORDER` / `_CIV_HEADER_HEX`, this grid auto-extends — each new civ
    # becomes another cell at the bottom.
    # -------------------------------------------------------------------------
    def _build_summary_grid(self, sb, strength, active_civs, counts,
                             _get_age_item, _civ_items_all,
                             _UNIT_TYPES, _MYTH_TYPES) -> None:
        sb.clear_widgets()

        # Assemble entries: (label, hex, age_idx_or_-1, train_count_or_-1, recv, tot).
        entries: list = []
        _tot_recv = sum(s[0] for s in strength.values())
        _tot_all  = sum(s[1] for s in strength.values())
        entries.append(("Overall", "DDDDDD", -1, -1, _tot_recv, _tot_all))

        # Generic shares the top row with Overall.
        if "Generic" in strength:
            g_recv, g_tot, _ = strength["Generic"]
            entries.append((
                "Generic", self._CIV_HEADER_HEX.get("Generic", "FF4444"),
                -1, -1, g_recv, g_tot,
            ))

        for civ in active_civs:
            if civ == "Generic":
                continue
            recv, tot, _ = strength.get(civ, (0, 0, 0))
            hdr_hex = self._CIV_HEADER_HEX.get(civ, "AAAAAA")
            _aitem = _get_age_item(civ)
            _age_idx = min(counts.get(_aitem.id, 0), 3) if _aitem else 0
            # Trainable = human-soldier unlock items + myth-unit-tier unlock
            # items received.  E.g. Greek with Hoplite + Peltast + Classical/
            # Heroic/Mythic Myth Units = 5.
            _train = sum(
                1 for it in _civ_items_all(civ)
                if isinstance(it.type, _UNIT_TYPES + _MYTH_TYPES)
                and counts.get(it.id, 0) > 0
            )
            entries.append((civ, hdr_hex, _age_idx, _train, recv, tot))

        grid = GridLayout(
            cols=2, size_hint_y=None,
            spacing=(dp(24), dp(16)),
            padding=(dp(8), dp(4), dp(8), dp(4)),
        )
        grid.bind(minimum_height=grid.setter("height"))

        def _make_cell(label_text, color_hex, age_idx, train_count, recv, tot, col_idx, row_idx, last_row):
            cell = BoxLayout(
                orientation="vertical", size_hint_y=None,
                spacing=dp(2), padding=(dp(10), dp(8), dp(10), dp(10)),
            )
            cell.bind(minimum_height=cell.setter("height"))
            # Dividers: right edge for left-column cells, bottom edge for
            # non-last-row cells.  Drawn on canvas.after so they sit above the
            # cell background but below any child labels.
            with cell.canvas.after:
                _div_col = Color(0.45, 0.45, 0.45, 0.5)
                _right   = Line(points=[0, 0, 0, 0], width=1.4)
                _bottom  = Line(points=[0, 0, 0, 0], width=1.4)
            def _redraw(*_):
                pad = dp(6)
                # Right divider only on left column (col_idx == 0).
                if col_idx == 0:
                    _right.points = [
                        cell.right + dp(12), cell.y + pad,
                        cell.right + dp(12), cell.top - pad,
                    ]
                else:
                    _right.points = [0, 0, 0, 0]
                # Bottom divider on every row except the last.
                if not last_row:
                    _bottom.points = [
                        cell.x + pad,           cell.y - dp(8),
                        cell.right - pad,       cell.y - dp(8),
                    ]
                else:
                    _bottom.points = [0, 0, 0, 0]
            cell.bind(pos=_redraw, size=_redraw)
            # Initial layout pass may not yet have correct cell pos/size when
            # this binding runs; schedule a redraw on the next Clock tick so
            # divider lines land in the right place without needing a window
            # resize to trigger pos/size events.
            Clock.schedule_once(_redraw, 0)
            Clock.schedule_once(_redraw, 0.05)
            _nm = Label(
                text=f"[b][color={color_hex}]{label_text}[/color][/b]",
                markup=True, halign="left", valign="middle",
                size_hint_y=None, height=dp(28), font_size=dp(18),
            )
            _nm.bind(size=_nm.setter("text_size"))
            cell.add_widget(_nm)
            if age_idx >= 0:
                _ahex  = self._AGE_HEX[age_idx]
                _aname = self._AGE_NAMES[age_idx]
                _age = Label(
                    text=f"[b][color={_ahex}]{_aname} Age[/color][/b]",
                    markup=True, halign="left", valign="middle",
                    size_hint_y=None, height=dp(22), font_size=dp(15),
                )
                _age.bind(size=_age.setter("text_size"))
                cell.add_widget(_age)
            if train_count >= 0:
                _tr = Label(
                    text=f"[color=DDDDDD]{train_count} Trainable Unit"
                         f"{'' if train_count == 1 else 's'}[/color]",
                    markup=True, halign="left", valign="middle",
                    size_hint_y=None, height=dp(22), font_size=dp(15),
                )
                _tr.bind(size=_tr.setter("text_size"))
                cell.add_widget(_tr)
            bar_row = BoxLayout(
                orientation="horizontal", size_hint_y=None,
                height=dp(22), spacing=dp(6),
            )
            bar_row.add_widget(ProgressBar(
                max=tot if tot > 0 else 1, value=recv, size_hint_x=0.65,
            ))
            _cnt = Label(
                text=f"{recv}/{tot}", halign="right", valign="middle",
                size_hint_x=0.35, font_size=dp(14),
            )
            _cnt.bind(size=_cnt.setter("text_size"))
            bar_row.add_widget(_cnt)
            cell.add_widget(bar_row)
            return cell

        # Determine the last row index for the "no bottom divider" rule.
        n_cells   = len(entries)
        n_rows    = (n_cells + 1) // 2
        for i, entry in enumerate(entries):
            col_idx  = i % 2
            row_idx  = i // 2
            last_row = (row_idx == n_rows - 1)
            grid.add_widget(_make_cell(*entry, col_idx, row_idx, last_row))
        if n_cells % 2 == 1:
            # Pad with an empty placeholder so the bottom row stays balanced.
            grid.add_widget(BoxLayout(size_hint_y=None, height=dp(1)))
        sb.add_widget(grid)

    # -------------------------------------------------------------------------
    # Relics Tab
    # -------------------------------------------------------------------------

    _RELIC_CAMPAIGN_HEX: dict = {
        "FOTT_GREEK":    "4D4DFF",
        "FOTT_EGYPTIAN": "FFFF00",
        "FOTT_NORSE":    "CC7070",
        "FOTT_FINAL":    "FF2222",
        "GOLDEN_GIFT":   "DAA520",
        "NEW_ATLANTIS":  "00FFFF",
    }

    def build_relics_tab(self) -> None:
        """Eagerly build the Relics tab.  Always called from on_start() so the
        tab exists in the nav bar from launch.  Content is populated by
        update_relics_view() once slot_data is received.

        Layout mirrors the Scenarios tab: a _WrapTabBar of campaign sub-tabs
        (color-coded with _RELIC_CAMPAIGN_HEX) sits at the top, each tab
        contains a ScrollView listing every relic location for that campaign.
        Adding a new campaign just means adding it to _RELIC_CAMPAIGN_HEX and
        ensuring SCENARIO_TO_LOCATIONS / aomCampaignData expose its scenarios."""
        if getattr(self, "_relics_tab", None) is not None:
            return
        root_box = BoxLayout(
            orientation="vertical",
            padding=(dp(6), dp(6), dp(6), dp(4)),
            spacing=dp(4),
        )
        # Placeholder shown before slot_data arrives or when relicsanity is off
        placeholder = Label(
            text="[color=666666]Relicsanity is not enabled for this seed.[/color]",
            markup=True, halign="left", valign="top",
            size_hint_y=None, height=dp(40), font_size=dp(18),
        )
        placeholder.bind(size=placeholder.setter("text_size"))
        root_box.add_widget(placeholder)

        tabbar = _WrapTabBar(cols=4, btn_height=dp(44))
        root_box.add_widget(tabbar)

        try:
            self._relics_tab_item = self.add_client_tab("Relics", root_box)
        except Exception as ex:
            logging.getLogger(__name__).warning(f"Could not add Relics tab: {ex}")
            return
        self._relics_tab         = root_box
        self._relics_tabbar      = tabbar
        self._relics_placeholder = placeholder
        # loc_id -> Label widget so we can update only the text on refresh
        self._relic_row_widgets: dict = {}
        # campaign.name -> (tab_index, campaign.id) for lock-state updates.
        self._relic_campaign_subtabs: dict = {}
        # campaign.name -> [loc_id, ...] for all-found gray-out detection.
        self._relic_campaign_loc_ids: dict = {}
        # campaign.name -> [(loc_id, scenario_global_number), ...] for shine.
        self._relic_campaign_loc_scen: dict = {}
        # campaign.name -> _ShinyOverlay on the relics sub-tab button.
        self._relic_tab_shine: dict = {}
        self._relics_built = False

    def update_relics_view(
        self,
        relicsanity: bool,
        checked_locs: set,
        disabled_campaign_ids: set,
        campaign_unlocked_by_id: dict = None,
        scenario_in_logic: dict = None,
        location_in_logic: dict = None,
    ) -> None:
        """Refresh the Relics tab.

        Only builds the tab when relicsanity is True.  Safe to call every
        update; on first call it constructs the full skeleton, on subsequent
        calls it only updates the checkmark state of each row.

        Args:
            relicsanity:           Whether the relicsanity option is on.
            checked_locs:          Set of location IDs the player has checked.
            disabled_campaign_ids: Campaign IDs excluded from this seed.
        """
        if scenario_in_logic is None:
            scenario_in_logic = {}
        if location_in_logic is None:
            location_in_logic = {}

        def _update(dt):
            if not relicsanity:
                tab_item = getattr(self, "_relics_tab_item", None)
                if tab_item is not None:
                    try:
                        self.remove_client_tab(tab_item)
                    except Exception as ex:
                        logging.getLogger(__name__).warning(f"Could not remove Relics tab: {ex}")
                        return
                    self._relics_tab_item = None
                    self._relics_tab = None
                    self._relics_built = False
                return
            # Relicsanity is on: hide the placeholder if it is still there.
            if hasattr(self, "_relics_placeholder") and self._relics_placeholder.parent:
                self._relics_tab.remove_widget(self._relics_placeholder)

            from ..locations.Locations import (
                aomLocationData, aomLocationType, SCENARIO_TO_LOCATIONS,
            )
            from ..locations.Scenarios import aomScenarioData
            from ..locations.Campaigns import aomCampaignData

            self.build_relics_tab()
            if not hasattr(self, "_relics_tabbar"):
                return

            # ---- Build skeleton once ----------------------------------------
            if not self._relics_built:
                self._relics_built = True
                self._relic_row_widgets = {}
                self._relics_tabbar.clear_tabs()

                # Collect all RELIC locations, grouped by campaign then scenario.
                # Preserve the natural enum order throughout.
                by_campaign: dict = {}
                for scenario, locs in SCENARIO_TO_LOCATIONS.items():
                    relic_locs = [l for l in locs if l.type == aomLocationType.RELIC]
                    if not relic_locs:
                        continue
                    campaign = scenario.campaign
                    by_campaign.setdefault(campaign, []).append((scenario, relic_locs))

                for campaign, scenario_groups in by_campaign.items():
                    # Pillars of the Gods (7) is not wired up yet — always hide.
                    if campaign.id in disabled_campaign_ids or campaign.id == 7:
                        continue
                    camp_hex = self._RELIC_CAMPAIGN_HEX.get(campaign.name, "AAAAAA")
                    _short = campaign.campaign_name.replace("Fall of the Trident", "FotT")

                    # Per-campaign ScrollView + content box.
                    scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, always_overscroll=False, do_scroll_y=True)
                    content = BoxLayout(
                        orientation="vertical", size_hint_y=None,
                        spacing=dp(2), padding=(dp(6), dp(6), dp(6), dp(6)),
                    )
                    content.bind(minimum_height=content.setter("height"))
                    scroll.add_widget(content)
                    _ridx = self._relics_tabbar.add_tab(_short, _hex_rgba(camp_hex, 0.7), scroll)
                    self._relic_campaign_subtabs[campaign.name] = (_ridx, campaign.id)
                    self._relic_campaign_loc_ids[campaign.name] = []
                    self._relic_campaign_loc_scen[campaign.name] = []
                    # Faint shine on the sub-tab, lit when an in-logic relic
                    # check is still available in this campaign.
                    self._relic_tab_shine[campaign.name] = _ShinyOverlay(
                        self._relics_tabbar._buttons[_ridx],
                        tint=_shine_tint_for(campaign.name),
                    )

                    for scenario, relic_locs in scenario_groups:
                        scen_lbl = Label(
                            text=f"[b][color={camp_hex}]{scenario.display_name}[/color][/b]",
                            markup=True, halign="left", valign="middle",
                            size_hint_y=None, height=dp(28), font_size=dp(18),
                        )
                        scen_lbl.bind(size=scen_lbl.setter("text_size"))
                        content.add_widget(scen_lbl)

                        for loc in relic_locs:
                            row_lbl = Label(
                                text="", markup=True,
                                halign="left", valign="middle",
                                size_hint_y=None, height=dp(23), font_size=dp(16),
                            )
                            row_lbl.bind(size=row_lbl.setter("text_size"))
                            content.add_widget(row_lbl)
                            self._relic_row_widgets[loc.id] = (row_lbl, loc.location_name)
                            self._relic_campaign_loc_ids[campaign.name].append(loc.id)
                            self._relic_campaign_loc_scen[campaign.name].append(
                                (loc.id, scenario.global_number)
                            )

                        sep = Label(
                            text="[color=252525]" + ("\u2500" * 80) + "[/color]",
                            markup=True, halign="left", valign="middle",
                            size_hint_y=None, height=dp(10), font_size=dp(9),
                        )
                        sep.bind(size=sep.setter("text_size"))
                        content.add_widget(sep)

                # Hide the placeholder once we have tabs.
                if hasattr(self, "_relics_placeholder") and self._relics_placeholder.parent:
                    self._relics_tab.remove_widget(self._relics_placeholder)
                # Default to first campaign tab.
                if self._relics_tabbar._buttons:
                    self._relics_tabbar.select(0)

            # ---- Update campaign-tab lock state on every call ----------------
            _unlock_map = campaign_unlocked_by_id or {}
            for cn, (idx, camp_id) in self._relic_campaign_subtabs.items():
                locked = not bool(_unlock_map.get(camp_id, False))
                self._relics_tabbar.set_tab_locked(idx, locked)
                # Gray out the tab when every relic in this campaign is checked.
                camp_loc_ids = self._relic_campaign_loc_ids.get(cn, [])
                all_found = bool(camp_loc_ids) and all(lid in checked_locs for lid in camp_loc_ids)
                if 0 <= idx < len(self._relics_tabbar._buttons):
                    tab_btn = self._relics_tabbar._buttons[idx]
                    if all_found:
                        new_base = (0.35, 0.35, 0.35, 0.7)
                    else:
                        camp_hex = self._RELIC_CAMPAIGN_HEX.get(cn, "AAAAAA")
                        new_base = _hex_rgba(camp_hex, 0.7)
                    tab_btn._base_bg = new_base
                    if not tab_btn._locked:
                        tab_btn._own_bg_col.rgba = new_base
                # Shine: an in-logic relic check is still available in this campaign.
                tab_shine = self._relic_tab_shine.get(cn)
                if tab_shine is not None:
                    shine_on = any(
                        (lid not in checked_locs)
                        and bool(location_in_logic.get(lid, scenario_in_logic.get(scen, False)))
                        for lid, scen in self._relic_campaign_loc_scen.get(cn, [])
                    )
                    tab_shine.set_visible(shine_on, intensity=0.6)

            # ---- Update checkmark state on every call -----------------------
            for loc_id, (row_lbl, loc_name) in self._relic_row_widgets.items():
                checked  = loc_id in checked_locs
                if checked:
                    # Collected: green tick, gray text (still legible).
                    row_lbl.text = (
                        f"[color=55AA55]    \u2714[/color]"
                        f" [color=4d4d4d]{loc_name}[/color]"
                    )
                else:
                    # Uncollected: blank indent, bold white text, no X.
                    row_lbl.text = (
                        f"        [b][color=FFFFFF]{loc_name}[/color][/b]"
                    )

        Clock.schedule_once(_update)

    # -------------------------------------------------------------------------
    # Gem Shop Tab
    # -------------------------------------------------------------------------
    # Mirrors Scenarios/Civilizations/Relics layout: one sub-tab per shop tier
    # (A-D, plus E when present in slot_data).  Each sub-tab is a grid of
    # buttons, one per shop slot.  Buttons show:
    #   - Slot id (e.g. "A_ITEM_3")
    #   - Item / hint label (obfuscated until enough Progressive Shop Info
    #     items have been received for that tier)
    #   - Gem cost (currently 1 per slot)
    #   - State: Purchased / Locked / Available
    # In-game shop UI has been removed; all purchases happen here.
    # -------------------------------------------------------------------------

    # AP-conventional item classification colors.  Trap matches the trap-queue
    # color already used elsewhere in the panel; the rest follow the standard
    # Archipelago palette (light purple for progression, light blue for useful,
    # teal for filler).
    _SHOP_RARITY_HEX = _QUALITY_HEX

    _SHOP_TIER_HEX = {
        "A": "4DBF4D",   # Marsh — green
        "B": "BFA94D",   # Desert — sand
        "C": "4D8CBF",   # Grass — blue (avoid clashing with A)
        "D": "8C4DBF",   # Hades — purple
        "E": "BF4D4D",   # Sink   — red (Phase 5)
    }
    def _make_shop_button_cell(
        self, height: int, n_rows: int, base_bg_rgba: tuple,
        font_size: int = 14,
    ):
        """Create a FloatLayout grid cell containing a _BeveledToggleButton
        (face) and N click-through Labels stacked vertically on top.  Each
        label individually shrinks/ellipsises so multi-line button text
        collapses gracefully when the window narrows.

        Returns (cell, btn, labels).  `labels[i].text` drives row i."""
        from kivy.uix.floatlayout import FloatLayout
        cell = FloatLayout(size_hint_y=None, height=dp(height))
        # `pos_hint={"x":0,"y":0}` anchors children to the FloatLayout's own
        # origin.  Without it FloatLayout leaves child.pos at the default
        # (0,0) absolute, stacking every cell's children at the window origin.
        btn = _BeveledToggleButton(
            text="", markup=True,
            size_hint=(1, 1), pos_hint={"x": 0, "y": 0},
            background_color=base_bg_rgba,
        )
        cell.add_widget(btn)
        rows = _ClickThroughBox(
            orientation="vertical",
            size_hint=(1, 1), pos_hint={"x": 0, "y": 0},
            padding=(dp(6), dp(6), dp(6), dp(6)),
        )
        labels = []
        for _ in range(n_rows):
            lbl = Label(
                text="", markup=True, halign="center", valign="middle",
                shorten=True, shorten_from="right", max_lines=1,
                font_size=dp(font_size),
            )
            lbl.bind(size=lbl.setter("text_size"))
            rows.add_widget(lbl)
            labels.append(lbl)
        cell.add_widget(rows)
        # Shine overlay starts hidden; refresh path toggles it on the obelisk
        # with the most items per tier (when the player has unlocked enough
        # Progressive Shop Info to see item counts).
        shine = _ShinyOverlay(btn)
        return cell, btn, labels, shine

    # Distinct background hue per slot kind — sub-tabs keep their tier color
    # but the buttons inside use a fixed palette so the type of purchase reads
    # at a glance regardless of which shop you're in.
    _SHOP_KIND_HEX = {
        "item":      "8C4DBF",    # purple — item obelisk
        "hint":      "4D8CBF",    # blue   — mission-hint slot
        "hint_info": "F2C84A",    # yellow — Progressive Shop Info slot
    }

    def build_gem_shop_tab(self) -> None:
        """Lazy-build 'Gem Shop' tab. Sub-tabs are added on first update_gem_shop_view
        call once slot_data is known.  Placeholder shown until then or when gem_shop
        is disabled for the seed."""
        if getattr(self, "_gem_shop_tab", None) is not None:
            return
        root_box = BoxLayout(
            orientation="vertical",
            padding=(dp(6), dp(6), dp(6), dp(4)),
            spacing=dp(6),
        )
        header = Label(
            text="", markup=True, halign="center", valign="middle",
            size_hint_y=None, height=dp(56), font_size=dp(20),
        )
        header.bind(size=header.setter("text_size"))
        root_box.add_widget(header)
        placeholder = Label(
            text="[color=666666]Gem Shop is not enabled for this seed.[/color]",
            markup=True, halign="left", valign="top",
            size_hint_y=None, height=dp(40), font_size=dp(18),
        )
        placeholder.bind(size=placeholder.setter("text_size"))
        root_box.add_widget(placeholder)

        tabbar = _WrapTabBar(cols=5, btn_height=dp(44))
        root_box.add_widget(tabbar)

        try:
            self._main_tab_items["Gem Shop"] = self.add_client_tab("Gem Shop", root_box)
        except Exception as ex:
            logging.getLogger(__name__).warning(f"Could not add Gem Shop tab: {ex}")
            return
        self._gem_shop_tab         = root_box
        self._gem_shop_tabbar      = tabbar
        self._gem_shop_header      = header
        self._gem_shop_placeholder = placeholder
        self._gem_shop_built       = False
        self._gem_shop_tier_subtabs: dict = {}   # tier -> (tab_idx, content_box)
        self._gem_shop_slot_buttons: dict = {}   # slot_id -> button widget

    def update_gem_shop_view(
        self,
        gem_shop_enabled: bool,
        gems_available: int,
        threshold: int,
        beaten_count: int,
        shop_item_details: dict,
        shop_hint_config: dict,
        shop_slot_order: list,
        shop_obelisk_assignments: dict,
        purchased_slots: set,
        info_level: int,
        shop_e_enabled: bool = False,
        shop_e_decks: list = None,
        on_buy_clicked=None,
        on_buy_e_card=None,
    ) -> None:
        """Refresh the Gem Shop tab.

        Args:
            gem_shop_enabled:        seed option.
            gems_available:          current gem balance (earned minus spent).
            threshold:               wins between shop openings (slot data).  0 = all open.
            beaten_count:            victories already cleared this run.
            shop_item_details:       loc_id -> {player, name, cls}.
            shop_hint_config:        slot_id -> {type:"progressive_info"|"mission_hints", ...}.
            shop_slot_order:         ordered list of slot id strings, e.g. ["A_ITEM_1", ..., "A_HINT_1", ...].
            shop_obelisk_assignments: slot_id -> [loc_id, ...]  (one ITEM slot = an obelisk bundling
                                     multiple locations).
            purchased_slots:         set of slot_id strings the player has already bought.
            info_level:              global Progressive Shop Info reveal level 0..4.
                                     0 — nothing; 1 — count; 2 — +rarest class; 3 — +main recipient;
                                     4 — +rarest count.  Applied to every tier.
            on_buy_clicked:          callable(slot_id, tier_unlocked, gems_avail) invoked on click.
                                     Implementations may show lock-message dialog or do the buy.
        """
        def _update(dt):
            if not gem_shop_enabled:
                return
            self.build_gem_shop_tab()
            if not hasattr(self, "_gem_shop_tabbar"):
                return
            if hasattr(self, "_gem_shop_placeholder") and self._gem_shop_placeholder.parent:
                self._gem_shop_tab.remove_widget(self._gem_shop_placeholder)

            # Header — global gem balance only.  Per-button "Costs 1 gem"
            # badge replaces the cost-reminder line.
            hdr = getattr(self, "_gem_shop_header", None)
            if hdr is not None:
                hdr.text = (
                    f"[b][color=44FF44]Gems available: {int(gems_available)}[/color][/b]"
                )

            from collections import defaultdict
            from ..locations.Locations import TIER_ITEM_IDS

            # The skeleton (sub-tabs + slot buttons + Shop E decks) is built
            # once and cached.  When the client reconnects to a *different* slot
            # in the same window, the new slot may have a different slot layout
            # or toggle Shop E on/off.  Force a rebuild whenever that signature
            # changes so Shop E appears/disappears to match the active slot.
            _shop_sig = (tuple(shop_slot_order), bool(shop_e_enabled))
            if getattr(self, "_gem_shop_sig", None) != _shop_sig:
                self._gem_shop_sig   = _shop_sig
                self._gem_shop_built = False

            # Skeleton build — tiers A-D, plus Shop E when enabled.
            if not self._gem_shop_built:
                self._gem_shop_built          = True
                self._gem_shop_tabbar.clear_tabs()
                self._gem_shop_tier_subtabs   = {}
                self._gem_shop_slot_buttons   = {}
                self._gem_shop_slot_labels    = {}   # sid -> [Label, ...]
                self._gem_shop_slot_shine     = {}   # sid -> _ShinyOverlay
                self._gem_shop_tier_lock_msgs = {}   # tier -> Label

                tier_slots: dict = defaultdict(list)
                for sid in shop_slot_order:
                    tier_slots[sid.split("_", 1)[0]].append(sid)
                # Display order within each tier: PSI first (yellow Better
                # Shop Information), then ITEM slots, then mission-hint slots.
                # Shop A has no PSI button — its HINT slots are all mission
                # hints and live at the bottom.  Bucket selection consults the
                # hint config so PSI detection works regardless of slot index.
                def _slot_sort_key(sid: str) -> tuple:
                    t, _, rest = sid.partition("_")
                    is_hint = rest.startswith("HINT_")
                    try:
                        idx = int(rest.split("_")[-1])
                    except ValueError:
                        idx = 0
                    is_psi = (is_hint and
                              shop_hint_config.get(sid, {}).get("type") == "progressive_info")
                    if is_psi:
                        bucket = 0
                    elif not is_hint:
                        bucket = 1
                    else:
                        bucket = 2
                    return (bucket, idx)
                for _t in tier_slots:
                    tier_slots[_t].sort(key=_slot_sort_key)

                for tier in ("A", "B", "C", "D"):
                    if not tier_slots.get(tier):
                        continue
                    hex_col = self._SHOP_TIER_HEX.get(tier, "AAAAAA")
                    scroll  = ScrollView(size_hint=(1, 1), do_scroll_x=False, always_overscroll=False, do_scroll_y=True,
                                          scroll_y=1.0)
                    # Force scroll position to top after Kivy lays out the
                    # content.  Without this, tiers whose content overflows the
                    # viewport sometimes end up positioned at the bottom
                    # (especially Shop A which now has 8+ buttons).
                    Clock.schedule_once(lambda _dt, s=scroll: setattr(s, "scroll_y", 1.0), 0)
                    Clock.schedule_once(lambda _dt, s=scroll: setattr(s, "scroll_y", 1.0), 0.05)
                    content = BoxLayout(
                        orientation="vertical", size_hint_y=None,
                        spacing=dp(6), padding=(dp(8), dp(8), dp(8), dp(8)),
                    )
                    content.bind(minimum_height=content.setter("height"))
                    scroll.add_widget(content)
                    idx = self._gem_shop_tabbar.add_tab(
                        f"Shop {tier}", _hex_rgba(hex_col, 0.7), scroll,
                    )

                    # Unlock countdown, inserted above the buttons only while
                    # the tier is locked (see the refresh pass below).
                    lock_msg = Label(
                        text="", markup=True, halign="center", valign="middle",
                        size_hint_y=None, height=dp(48), font_size=dp(16),
                    )
                    lock_msg.bind(size=lock_msg.setter("text_size"))
                    self._gem_shop_tier_lock_msgs[tier] = lock_msg

                    grid = GridLayout(cols=3, size_hint_y=None, spacing=dp(6))
                    grid.bind(minimum_height=grid.setter("height"))
                    content.add_widget(grid)

                    for sid in tier_slots[tier]:
                        # 5 stacked labels: item summary lines 1-4 (or hint
                        # title/subtitles), status badge.
                        cell, btn, lbls, shine = self._make_shop_button_cell(
                            height=180, n_rows=5,
                            base_bg_rgba=_hex_rgba(hex_col, 0.35),
                        )
                        grid.add_widget(cell)
                        self._gem_shop_slot_buttons[sid] = btn
                        self._gem_shop_slot_labels[sid] = lbls
                        self._gem_shop_slot_shine[sid] = shine

                    self._gem_shop_tier_subtabs[tier] = (idx, content)

                # Shop E sub-tab — 4 deck buttons with stack visuals.
                self._gem_shop_e_deck_buttons: list = []
                self._gem_shop_e_deck_labels:  list = []   # per deck: [Label,...]
                if shop_e_enabled:
                    hex_col = self._SHOP_TIER_HEX.get("E", "BF4D4D")
                    e_scroll  = ScrollView(size_hint=(1, 1), do_scroll_x=False, always_overscroll=False, do_scroll_y=True)
                    e_content = BoxLayout(
                        orientation="vertical", size_hint_y=None,
                        spacing=dp(10), padding=(dp(8), dp(8), dp(8), dp(8)),
                    )
                    e_content.bind(minimum_height=e_content.setter("height"))
                    e_scroll.add_widget(e_content)
                    e_idx = self._gem_shop_tabbar.add_tab(
                        "Shop E", _hex_rgba(hex_col, 0.7), e_scroll,
                    )
                    intro = Label(
                        text="",
                        markup=True, halign="center", valign="middle",
                        size_hint_y=None, height=dp(48), font_size=dp(16),
                    )
                    intro.bind(size=intro.setter("text_size"))
                    e_content.add_widget(intro)
                    self._gem_shop_e_intro = intro
                    self._gem_shop_e_content = e_content
                    deck_row = GridLayout(cols=4, size_hint_y=None, spacing=dp(10),
                                          row_default_height=dp(255),
                                          row_force_default=True)
                    deck_row.bind(minimum_height=deck_row.setter("height"))
                    _E_MAX_BACK = 4            # max peeking cards (top card → 5 shown)
                    _E_STEP     = dp(4)       # per-card offset (up + right)
                    # Back cards are ALWAYS the (darkened) item purple, regardless
                    # of whether the front card is an item (purple) or hint (blue).
                    # Only the front face button takes the per-card kind hue.
                    _E_CARD_DARKEN = 0.5
                    _e_base_rgb = tuple(c * _E_CARD_DARKEN
                                        for c in _hex_rgba(self._SHOP_KIND_HEX["item"], 1.0)[:3])
                    self._gem_shop_e_max_back = _E_MAX_BACK
                    self._gem_shop_e_cells: list = []   # deck_idx -> FloatLayout
                    self._gem_shop_e_syncs: list = []   # deck_idx -> sync callable
                    for deck_idx in range(4):
                        # Card-stack visual: up to _E_MAX_BACK solid "back cards"
                        # painted in canvas.before — each offset up-and-right from
                        # the one in front, progressively darker, with a 1px dark
                        # border (also darker further back).  The face button is
                        # the bright, clickable top card anchored at lower-left.
                        cell = FloatLayout(size_hint=(1, 1))
                        cell._e_back_count = _E_MAX_BACK
                        cell._e_base_rgb   = _e_base_rgb
                        _fills, _rects, _borders, _lines = [], [], [], []
                        with cell.canvas.before:
                            for _i in range(_E_MAX_BACK):
                                _fills.append(Color(0, 0, 0, 1))
                                _rects.append(Rectangle())
                                _borders.append(Color(0, 0, 0, 1))
                                _lines.append(Line(width=1.0))
                        face_btn = _BeveledToggleButton(
                            text="", markup=True,
                            size_hint=(None, None),
                            background_color=(*_e_base_rgb, 1),
                        )
                        # 6 click-through labels stacked on top of the button:
                        # title / item name / recipient / classification /
                        # remaining-count / state badge.  Each shortens
                        # individually so multi-line text collapses cleanly.
                        face_rows = _ClickThroughBox(
                            orientation="vertical",
                            size_hint=(None, None),
                            padding=(dp(6), dp(6), dp(6), dp(6)),
                        )
                        deck_labels = []
                        for _ in range(6):
                            lbl = Label(
                                text="", markup=True,
                                halign="center", valign="middle",
                                shorten=True, shorten_from="right", max_lines=1,
                                font_size=dp(14),
                            )
                            lbl.bind(size=lbl.setter("text_size"))
                            face_rows.add_widget(lbl)
                            deck_labels.append(lbl)
                        self._gem_shop_e_deck_labels.append(deck_labels)

                        def _sync_cards(_w=None, _v=None, _cell=cell,
                                        _fills=_fills, _rects=_rects,
                                        _borders=_borders, _lines=_lines,
                                        _btn=face_btn, _rows=face_rows,
                                        _base=_e_base_rgb, _step=_E_STEP,
                                        _maxb=_E_MAX_BACK):
                            x, y, w, h = _cell.x, _cell.y, _cell.width, _cell.height
                            back = max(0, min(_maxb, getattr(_cell, "_e_back_count", _maxb)))
                            # Card size shrinks so the whole stack fits the cell;
                            # the backmost card's top-right touches the cell edge.
                            cw = max(1, w - _step * back)
                            ch = max(1, h - _step * back)
                            br, bg, bb = getattr(_cell, "_e_base_rgb", _base)
                            for i in range(_maxb):
                                if i < back:
                                    b = back - i          # i=0 → backmost card
                                    f  = max(0.30, 1.0 - 0.13 * b)   # darker further back
                                    gv = max(0.06, 0.30 - 0.045 * b) # border darker further back
                                    px, py = x + _step * b, y + _step * b
                                    _fills[i].rgba   = (br * f, bg * f, bb * f, 1)
                                    _rects[i].pos    = (px, py)
                                    _rects[i].size   = (cw, ch)
                                    _borders[i].rgba = (gv, gv, gv, 1)
                                    _lines[i].rectangle = (px, py, cw, ch)
                                else:
                                    _rects[i].size = (0, 0)
                                    _lines[i].rectangle = (0, 0, 0, 0)
                            # Top card = the face button + label overlay, anchored
                            # at the lower-left so back cards peek up and right.
                            _btn.pos  = (x, y); _btn.size  = (cw, ch)
                            _rows.pos = (x, y); _rows.size = (cw, ch)
                        cell.bind(pos=_sync_cards, size=_sync_cards)
                        cell.add_widget(face_btn)
                        cell.add_widget(face_rows)
                        deck_row.add_widget(cell)
                        self._gem_shop_e_deck_buttons.append(face_btn)
                        self._gem_shop_e_cells.append(cell)
                        self._gem_shop_e_syncs.append(_sync_cards)
                    e_content.add_widget(deck_row)
                    self._gem_shop_e_deck_row = deck_row
                    self._gem_shop_tier_subtabs["E"] = (e_idx, e_content)

                if self._gem_shop_tabbar._buttons:
                    self._gem_shop_tabbar.select(0)

            # ---- Compute per-tier unlock state -----------------------------
            # A is always open.  B/C/D open at threshold * tier-index wins
            # (threshold 0 = all open), or, once at least 1 item is bought, as
            # soon as every earlier shop is open and at most 2 of their buttons
            # are left unbought.
            tier_open: dict = {}
            tier_lock_msg: dict = {}
            unbought_before = 0
            earlier_open = True
            bought_any = any(str(s).split("_", 1)[0] in "ABCD" for s in purchased_slots)
            for tier_idx, t in enumerate("ABCD"):
                need = 0 if (t == "A" or threshold == 0) else threshold * tier_idx
                wins_left = max(0, need - beaten_count)
                tier_open[t] = wins_left == 0 or (
                    earlier_open and bought_any and unbought_before <= 2)
                if not tier_open[t]:
                    buys_left = max(unbought_before - 2, 0 if bought_any else 1)
                    tier_lock_msg[t] = (
                        f"Beat {wins_left} more mission{'' if wins_left == 1 else 's'}, "
                        f"or buy {buys_left} more item{'' if buys_left == 1 else 's'}, "
                        f"to unlock Shop {t}."
                    )
                earlier_open = earlier_open and tier_open[t]
                unbought_before += sum(1 for s in shop_slot_order
                                       if s.split("_", 1)[0] == t
                                       and s not in purchased_slots)

            def _tier_unlocked(t: str) -> bool:
                return tier_open.get(t, True)

            for tier, lock_msg in getattr(self, "_gem_shop_tier_lock_msgs", {}).items():
                _content = self._gem_shop_tier_subtabs[tier][1]
                if tier in tier_lock_msg:
                    lock_msg.text = f"[b][color=DDDDDD]{tier_lock_msg[tier]}[/color][/b]"
                    if lock_msg.parent is None:
                        _content.add_widget(lock_msg, index=len(_content.children))
                elif lock_msg.parent is not None:
                    _content.remove_widget(lock_msg)

            # ---- Compute Shop E unlock state (only when E is enabled) -----
            # E unlocks once A-D is down to its last 2 unbought buttons.
            ad_slot_count   = len([s for s in shop_slot_order
                                    if s.split("_", 1)[0] in "ABCD"])
            ad_purchased    = len([s for s in purchased_slots
                                    if s.split("_", 1)[0] in "ABCD"])
            e_remaining_ad  = max(0, ad_slot_count - ad_purchased)
            e_buys_left     = max(0, e_remaining_ad - 2)
            e_unlocked      = shop_e_enabled and e_buys_left == 0

            def _tier_unlocked_e_aware(t: str) -> bool:
                if t == "E":
                    return e_unlocked
                return _tier_unlocked(t)

            # ---- Refresh sub-tab titles + lock state -----------------------
            for tier, (idx, _content) in self._gem_shop_tier_subtabs.items():
                unlocked = _tier_unlocked_e_aware(tier)
                base_label = f"Shop {tier}"
                self._gem_shop_tabbar.set_button_text(
                    idx, base_label if unlocked else f"{base_label} (locked)"
                )
                # Gray out the tab button when every slot in this tier is bought.
                tier_slots_for_tab = [s for s in shop_slot_order
                                      if s.split("_", 1)[0] == tier]
                all_bought = bool(tier_slots_for_tab) and all(
                    s in purchased_slots for s in tier_slots_for_tab
                )
                if 0 <= idx < len(self._gem_shop_tabbar._buttons):
                    tab_btn = self._gem_shop_tabbar._buttons[idx]
                    hex_col = self._SHOP_TIER_HEX.get(tier, "AAAAAA")
                    new_base = (0.35, 0.35, 0.35, 0.7) if all_bought else _hex_rgba(hex_col, 0.7)
                    tab_btn._base_bg = new_base
                    if not tab_btn._locked:
                        tab_btn._own_bg_col.rgba = new_base
                self._gem_shop_tabbar.set_tab_locked(idx, not unlocked)

            # ---- Per-obelisk summary helpers (mirror archipelago.xs labels)
            from collections import Counter
            _CLS_RANK = {"trap": -1, "filler": 0, "useful": 1, "progression": 2}
            _CLS_DISP = {"trap": "Trap", "filler": "Filler",
                         "useful": "Useful", "progression": "Progression"}

            def _items_word(n: int) -> str:
                return "item" if n == 1 else "items"

            def _rarest_markup(cls_key: str, disp: str) -> str:
                col = self._SHOP_RARITY_HEX.get(cls_key)
                if col is None:
                    return disp
                return f"[b][color={col}]{disp}[/color][/b]"

            def _obelisk_summary(det_list: list, level: int) -> str:
                if not det_list or level <= 0:
                    return "? items\n? is rarest\n?: main recipient"
                n = len(det_list)
                rarest_cls = max(
                    (d.get("classification", "filler") for d in det_list),
                    key=lambda c: _CLS_RANK.get(c, -1),
                )
                rarest_disp = _CLS_DISP.get(rarest_cls, "?")
                rarest_n    = sum(1 for d in det_list
                                  if d.get("classification", "filler") == rarest_cls)
                main_player = Counter(
                    d.get("player_name", "?") for d in det_list
                ).most_common(1)[0][0]
                n_w  = _items_word(n)
                rn_w = _items_word(rarest_n)
                # Color the rarest classification with the AP item palette
                # once the player has unlocked rarity reveal (level >= 2).
                rarest_text = _rarest_markup(rarest_cls, rarest_disp)
                if level == 1:
                    return f"{n} {n_w}\n? is rarest\n?: main recipient"
                if level == 2:
                    return f"{n} {n_w}\n{rarest_text} is rarest\n?: main recipient"
                if level == 3:
                    return f"{n} {n_w}\n{rarest_text} is rarest\n{main_player}: main recipient"
                return (f"{n} {n_w}\n{rarest_text} is rarest\n"
                        f"{rarest_n} {rarest_text} {rn_w}\n{main_player}: main recipient")

            # ---- Per-tier "most items" obelisk for shine effect --------------
            # When info_level >= 1 (item counts revealed) and the obelisk has
            # not been purchased yet, the obelisk with the most items in each
            # tier gets a glassy shine to highlight the best gem deal.
            tier_max_item_sid: dict = {}
            if int(info_level or 0) >= 1:
                _per_tier: dict = {}
                for _sid in self._gem_shop_slot_buttons.keys():
                    if "_ITEM_" not in _sid:
                        continue
                    _t = _sid.split("_", 1)[0]
                    _n = len(shop_obelisk_assignments.get(_sid, []) or [])
                    if _sid in purchased_slots:
                        continue
                    prev = _per_tier.get(_t)
                    if prev is None or _n > prev[1]:
                        _per_tier[_t] = (_sid, _n)
                tier_max_item_sid = {t: pair[0] for t, pair in _per_tier.items()}

            # ---- Refresh each button face ----------------------------------
            # Each button face is split across 5 stacked labels so individual
            # lines collapse/ellipsise when the window narrows.  rows[0..4]:
            #   item slot       — summary line 1 / 2 / 3 / 4 / state badge
            #   shop info slot  — title / subtitle a / subtitle b / blank / state badge
            #   hint slot       — title / subtitle / blank / blank / state badge
            for sid, btn in self._gem_shop_slot_buttons.items():
                rows = self._gem_shop_slot_labels.get(sid) or []
                if len(rows) < 5:
                    continue
                tier      = sid.split("_", 1)[0]
                unlocked  = _tier_unlocked(tier)
                purchased = sid in purchased_slots

                if "_ITEM_" in sid:
                    loc_ids = shop_obelisk_assignments.get(sid, []) or []
                    det     = [shop_item_details.get(int(l), {}) for l in loc_ids]
                    det     = [d for d in det if d]
                    summary = _obelisk_summary(det, int(info_level or 0))
                    parts   = summary.split("\n")
                    row_texts = [
                        parts[0] if len(parts) > 0 else "",
                        parts[1] if len(parts) > 1 else "",
                        parts[2] if len(parts) > 2 else "",
                        parts[3] if len(parts) > 3 else "",
                    ]
                    kind = "item"
                else:
                    hcfg  = shop_hint_config.get(sid, {}) or {}
                    htype = hcfg.get("type", "")
                    if htype == "progressive_info":
                        row_texts = [
                            "[b][color=F2C84A][font=DejaVuSans]★[/font] Better Shop Information[/color][/b]",
                            "[color=DDDDDD]Reveals more about every[/color]",
                            "[color=DDDDDD]shop item[/color]",
                            "",
                        ]
                        kind = "hint_info"
                    else:
                        # Prefer the new static missions_count (rolled at gen);
                        # fall back to the legacy missions_range for older slots.
                        count = hcfg.get("missions_count")
                        if count is None:
                            rng = hcfg.get("missions_range")
                            if rng and rng[0] == rng[1]:
                                count = rng[0]
                        if count is not None:
                            word = "mission" if count == 1 else "missions"
                            subtitle = f"Hints for {count} {word}"
                        else:
                            rng = hcfg.get("missions_range")
                            subtitle = f"Hints for {rng[0]}-{rng[1]} missions" if rng else "Hints"
                        row_texts = [
                            "[b][color=44CCFF][font=DejaVuSans]❖[/font] Mission Hints[/color][/b]",
                            f"[color=DDDDDD]{subtitle}[/color]",
                            "",
                            "",
                        ]
                        kind = "hint"

                if purchased:
                    state_badge = "[color=AAAAAA]Purchased[/color]"
                elif not unlocked:
                    state_badge = "[color=AA4444]Shop locked[/color]"
                else:
                    state_badge = "[color=44FF44]Costs 1 gem[/color]"

                if purchased:
                    import re as _re
                    _strip = lambda s: _re.sub(r'\[/?(?:b|color(?:=[^\]]*)?)\]', '', s)
                    row_texts = [_strip(t) for t in row_texts]

                rows[0].text = row_texts[0]
                rows[1].text = row_texts[1]
                rows[2].text = row_texts[2]
                rows[3].text = row_texts[3]
                rows[4].text = state_badge

                # Background color is keyed off slot kind, not tier — sub-tabs
                # carry the tier color so buttons can show purpose at a glance.
                base_hex = self._SHOP_KIND_HEX.get(kind, "8C4DBF")
                alpha    = 0.55 if kind == "hint_info" else 0.45
                btn._base_bg = _hex_rgba(base_hex, alpha)

                btn.set_locked(purchased or not unlocked)

                # Shine highlight on the item-count champion of each tier.
                shine = self._gem_shop_slot_shine.get(sid)
                if shine is not None:
                    shine.set_visible(tier_max_item_sid.get(tier) == sid
                                       and not purchased and unlocked)

                # Re-bind click handler each refresh so it captures the *latest*
                # tier-unlock / gems-available / purchased state by closure.  Cheap
                # rebind avoids stale-context bugs at the cost of one fbind per slot.
                btn.unbind(on_release=getattr(btn, "_aom_buy_handler", lambda *a: None))
                def _make_handler(s=sid, t=tier, _unl=unlocked, _av=gems_available,
                                  _pur=purchased, _msg=tier_lock_msg.get(tier, "")):
                    def _h(_b):
                        self._on_gem_shop_slot_clicked(
                            slot_id=s, tier=t,
                            tier_unlocked=_unl,
                            gems_available=_av,
                            purchased=_pur,
                            locked_msg=_msg,
                            on_buy_clicked=on_buy_clicked,
                        )
                    return _h
                _h = _make_handler()
                btn._aom_buy_handler = _h
                btn.bind(on_release=_h)

            # ---- Refresh Shop E deck buttons -------------------------------
            if shop_e_enabled and getattr(self, "_gem_shop_e_deck_buttons", None):
                deck_row = getattr(self, "_gem_shop_e_deck_row", None)
                e_content = getattr(self, "_gem_shop_e_content", None)
                intro     = getattr(self, "_gem_shop_e_intro", None)
                if not e_unlocked:
                    # Hide deck entirely.  Only show the "purchase X more"
                    # message in the intro — no cards visible, no clicks fire.
                    if deck_row is not None and deck_row.parent is not None:
                        e_content.remove_widget(deck_row)
                    if intro is not None:
                        intro.text = (
                            f"[b][color=DDDDDD]Purchase {e_buys_left} more "
                            f"item{'' if e_buys_left == 1 else 's'} from "
                            f"the shop to unlock this shop.[/color][/b]"
                        )
                else:
                    # Unlocked — show deck + brief instructions (no "Gem Sink").
                    if deck_row is not None and deck_row.parent is None and e_content is not None:
                        e_content.add_widget(deck_row)
                    if intro is not None:
                        intro.text = (
                            "[color=DDDDDD]Each deck reveals one card at a time. "
                            "Buy the top card to flip the next.[/color]"
                        )
                    e_decks = shop_e_decks or []
                    for deck_idx, face_btn in enumerate(self._gem_shop_e_deck_buttons):
                        rows = (self._gem_shop_e_deck_labels[deck_idx]
                                if deck_idx < len(self._gem_shop_e_deck_labels) else [])
                        if len(rows) < 6:
                            continue
                        deck = e_decks[deck_idx] if deck_idx < len(e_decks) else []
                        # Find first unpurchased card.  Slot id format for E:
                        # "E_<loc_id>" — matches what on_buy_e_card persists.
                        top_card  = None
                        remaining = 0
                        for card in deck:
                            sid = f"E_{card.get('loc_id')}"
                            if sid not in purchased_slots:
                                if top_card is None:
                                    top_card = card
                                remaining += 1
                        if top_card is None:
                            row_texts = [
                                "[color=AAAAAA]Empty[/color]",
                                "", "", "", "", "",
                            ]
                        elif top_card.get("kind", "filler") == "hint":
                            # Hint cards carry no item reward — they reveal a
                            # random unbeaten mission's checks on purchase.
                            row_texts = [
                                "[b][font=DejaVuSans]❖[/font] Mission Hint[/b]",
                                "[color=DDDDDD]Reveals a random[/color]",
                                "[color=DDDDDD]unbeaten mission's checks[/color]",
                                "",
                                "[color=44FF44]Costs 1 gem[/color]",
                                "",
                            ]
                        else:
                            # E unlocking requires every PSI bought, so always
                            # show full info — no obfuscation.
                            item_name = top_card.get("item_name") or "???"
                            player    = top_card.get("player_name") or ""
                            cls       = (top_card.get("classification") or "filler").lower()
                            cls_disp  = {"trap": "Trap", "filler": "Filler",
                                         "useful": "Useful", "progression": "Progression"}.get(
                                            cls, cls.title())
                            # Match the rest of the shop's rarity palette
                            # (filler teal, useful blue, etc.).
                            cls_col   = self._SHOP_RARITY_HEX.get(cls, "AAAAAA")
                            row_texts = [
                                f"[b]{item_name}[/b]",
                                f"[color=DDDDDD]→ {player}[/color]" if player else "",
                                f"[color={cls_col}]{cls_disp}[/color]",
                                f"[color=DDDDDD]{remaining} card{'' if remaining == 1 else 's'} left[/color]",
                                "[color=44FF44]Costs 1 gem[/color]",
                                "",
                            ]
                        for _i in range(6):
                            rows[_i].text = row_texts[_i]

                        cells = getattr(self, "_gem_shop_e_cells", [])
                        syncs = getattr(self, "_gem_shop_e_syncs", [])

                        # Front face-button color: purple for item cards, blue for
                        # hint cards — matching the shop A-D item/hint button hues.
                        # Back cards keep their fixed purple base (set at creation);
                        # only the front face button changes with the card kind.
                        if top_card is not None:
                            _kind = top_card.get("kind", "filler")
                            _base_hex = self._SHOP_KIND_HEX["hint"] if _kind == "hint" \
                                        else self._SHOP_KIND_HEX["item"]
                            # Shop E cards render the kind hue at full size with no
                            # alpha muting (unlike the A-D buttons at alpha 0.45), so
                            # darken the base hue here.  This keeps useful-blue rarity
                            # text legible against the card and matches the dimmer
                            # look of the other shops.
                            _E_CARD_DARKEN = 0.5
                            _base_rgb = tuple(c * _E_CARD_DARKEN
                                              for c in _hex_rgba(_base_hex, 1.0)[:3])
                            face_btn._base_bg = (*_base_rgb, 1)
                        face_btn.set_locked(top_card is None)

                        # Distribute the stack-height reduction across the whole
                        # deck (not just the bottom), then re-sync geometry.
                        if deck_idx < len(cells):
                            _disp = _e_stack_display_count(remaining, len(deck), disp_max=5)
                            cells[deck_idx]._e_back_count = max(0, _disp - 1)
                            syncs[deck_idx]()

                        # Rebind click for this deck button.
                        face_btn.unbind(on_release=getattr(face_btn, "_aom_buy_handler",
                                                           lambda *a: None))
                        def _make_e_handler(_di=deck_idx, _unl=e_unlocked, _av=gems_available,
                                            _top=top_card, _rem_ad=e_buys_left):
                            def _h(_b):
                                self._on_gem_shop_e_clicked(
                                    deck_idx=_di,
                                    unlocked=_unl,
                                    gems_available=_av,
                                    top_card=_top,
                                    remaining_ad=_rem_ad,
                                    on_buy_e_card=on_buy_e_card,
                                )
                            return _h
                        _eh = _make_e_handler()
                        face_btn._aom_buy_handler = _eh
                        face_btn.bind(on_release=_eh)

        Clock.schedule_once(_update)

    def _check_gem_shop_click_lockout(self, key: str, period_s: float) -> bool:
        """Anti-double-click guard.  Returns True if the click should proceed
        (and records the click), False if the same `key` was clicked less
        than `period_s` seconds ago.  Tracked per-key so different buttons
        don't block each other."""
        import time
        if not hasattr(self, "_gem_shop_click_lockout"):
            self._gem_shop_click_lockout: dict = {}
        now  = time.monotonic()
        last = self._gem_shop_click_lockout.get(key, 0.0)
        if now - last < period_s:
            return False
        self._gem_shop_click_lockout[key] = now
        return True

    def _on_gem_shop_slot_clicked(
        self, slot_id: str, tier: str, tier_unlocked: bool,
        gems_available: int, purchased: bool,
        locked_msg: str,
        on_buy_clicked,
    ) -> None:
        """Dispatch a click on a gem-shop button.

          * purchased         → toast: already bought
          * tier locked       → popup: the tier's unlock countdown (locked_msg)
          * no gems           → popup: earn gems by beating scenarios
          * otherwise         → invoke on_buy_clicked(slot_id) (ApClient does the buy)

        Always reset the source ToggleButton back to the normal state — Kivy's
        ToggleButton keeps state="down" after a click otherwise, which left
        un-buyable buttons looking pressed.
        """
        logger = logging.getLogger(__name__)
        btn = self._gem_shop_slot_buttons.get(slot_id)
        if btn is not None:
            btn.state = "normal"

        # 5s double-click guard per slot.  Purchases that take a moment to
        # round-trip to the server otherwise get duplicated when impatient
        # players click again.
        if not self._check_gem_shop_click_lockout(slot_id, 5.0):
            return

        if purchased:
            self._show_shop_message("Already purchased.")
            return
        if not tier_unlocked:
            self._show_shop_message(locked_msg, title=f"Shop {tier} locked")
            return
        if gems_available <= 0:
            self._show_shop_message(
                "Earn gems by beating scenarios.", title="Not enough gems",
            )
            return
        if on_buy_clicked is None:
            logger.info(f"Gem Shop clicked (no-op): {slot_id}")
            return
        try:
            on_buy_clicked(slot_id)
        except Exception as ex:
            logger.warning(f"Gem Shop buy callback failed for {slot_id}: {ex}")

    def _on_gem_shop_e_clicked(
        self, deck_idx: int, unlocked: bool, gems_available: int,
        top_card, remaining_ad: int, on_buy_e_card,
    ) -> None:
        """Click handler for a Shop E deck button.

          * deck empty       → toast
          * E locked         → "Purchase X more items from the shop to unlock"
          * no gems          → popup: earn gems by beating scenarios
          * otherwise        → on_buy_e_card(deck_idx, loc_id, kind)
        """
        # Reset visual press state regardless of outcome.
        if 0 <= deck_idx < len(getattr(self, "_gem_shop_e_deck_buttons", [])):
            self._gem_shop_e_deck_buttons[deck_idx].state = "normal"

        # Lighter 0.5s lockout per deck — long enough to swallow accidental
        # double-clicks but short enough to support rapid sequential buys
        # of the next card up.
        if not self._check_gem_shop_click_lockout(f"E_deck_{deck_idx}", 0.5):
            return

        if top_card is None:
            self._show_shop_message("Deck is empty.", title="Shop E")
            return
        if not unlocked:
            msg = (f"Purchase {remaining_ad} more item"
                   f"{'s' if remaining_ad != 1 else ''} from the shop "
                   f"to unlock this shop.")
            self._show_shop_message(msg, title="Shop E locked")
            return
        if gems_available <= 0:
            self._show_shop_message(
                "Earn gems by beating scenarios.", title="Not enough gems",
            )
            return
        if on_buy_e_card is None:
            logging.getLogger(__name__).info(
                f"Shop E deck {deck_idx+1} clicked (no-op)")
            return
        try:
            on_buy_e_card(
                deck_idx, int(top_card.get("loc_id", 0)),
                top_card.get("kind", "filler"),
            )
        except Exception as ex:
            logging.getLogger(__name__).warning(
                f"Shop E buy callback failed for deck {deck_idx+1}: {ex}")

    def _show_shop_message(self, message: str, title: str = "Gem Shop") -> None:
        """Modal popup for shop notices (locked tier, already bought, etc.).
        Auto-dismisses on Close-button click; click outside also closes."""
        from kivy.uix.popup import Popup
        from kivy.uix.button import Button
        body = BoxLayout(
            orientation="vertical",
            spacing=dp(8), padding=(dp(10), dp(10), dp(10), dp(10)),
        )
        lbl = Label(
            text=message, markup=True, halign="center", valign="middle",
            font_size=dp(16),
        )
        lbl.bind(size=lbl.setter("text_size"))
        body.add_widget(lbl)
        close_btn = Button(
            text="OK", size_hint_y=None, height=dp(40),
        )
        body.add_widget(close_btn)
        popup = Popup(
            title=title, content=body,
            size_hint=(None, None), size=(dp(380), dp(180)),
            auto_dismiss=True,
        )
        close_btn.bind(on_release=lambda _b: popup.dismiss())
        popup.open()

    def show_aomr_restart_offer(self, on_restart, updated: bool = False) -> None:
        """Asks once per session, while AoM is in its menus, to restart it so the
        client can set up its copy of the Archipelago mod (live items, notices,
        labels), or bring that copy up to date after a mod update (`updated`)."""
        from kivy.uix.popup import Popup
        from kivy.uix.button import Button
        body = BoxLayout(
            orientation="vertical",
            spacing=dp(8), padding=(dp(10), dp(10), dp(10), dp(10)),
        )
        if updated:
            why = ("Your Archipelago Randomizer mod was updated, but AoM still loads the "
                   "client's older copy of it until AoM restarts.")
        else:
            why = ("AoM needs one restart so the client can set up the Archipelago mod.\n\n"
                   "Until then, items that arrive during a mission take effect only after "
                   "you restart that mission.")
        lbl = Label(
            text=why + "\n\nRestart AoM now? It closes and starts again by itself.",
            halign="center", valign="middle", font_size=dp(15),
        )
        lbl.bind(size=lbl.setter("text_size"))
        body.add_widget(lbl)
        buttons = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(40))
        yes_btn = Button(text="Restart AoM")
        no_btn = Button(text="Not now")
        buttons.add_widget(yes_btn)
        buttons.add_widget(no_btn)
        body.add_widget(buttons)
        popup = Popup(
            title="Restart Age of Mythology", content=body,
            size_hint=(None, None), size=(dp(440), dp(280)),
            auto_dismiss=False,
        )

        def restart(_b):
            popup.dismiss()
            on_restart()

        def later(_b):
            popup.dismiss()
            logging.getLogger("Client").info(
                "The client updates the Archipelago mod the next time AoM is closed.")

        yes_btn.bind(on_release=restart)
        no_btn.bind(on_release=later)
        from kivy.clock import Clock
        from kivy.core.window import Window

        def recenter(*_a):
            Clock.schedule_once(lambda _dt: setattr(popup, "center", Window.center))
        Window.bind(on_resize=recenter)
        popup.bind(on_dismiss=lambda *_a: Window.unbind(on_resize=recenter))
        popup.open()

    def on_start(self) -> None:
        logging.getLogger(__name__).addHandler(LogtoUI(self.log_panels["All"].on_log))
        logger = logging.getLogger("Client")
        logger.info("Age of Mythology: Retold client commands:")
        logger.info("  /status              - show connection info and Atlantis Key progress")
        logger.info("  /scenarios (/progress) - list beaten, in-progress, and untouched scenarios")
        logger.info("  /keys (/keyrings)    - show which key ring unlocks which scenarios")
        # Build all custom tabs eagerly on startup so they always appear in the
        # nav bar.  add_client_tab must be called from the main Kivy thread
        # before the MDNavigationBar layout finalises; calling it mid-session
        # from inside Clock.schedule_once is not guaranteed to work in every
        # version of KivyMD.  Tabs whose data depends on slot_data will show a
        # placeholder until the first update call populates them.
        self.build_scenarios_tab()
        self.build_civs_tab()
        self.build_relics_tab()
        self.build_gem_shop_tab()

    @staticmethod
    def start_ap_ui(ctx: "AoMContext") -> None:
        """Bootstrap the Kivy UI alongside the running asyncio loop.
        Stores both the manager and its task on `ctx` so the client can
        cancel them on shutdown.

        Caller: `main()` in ApClient.py.
        """
        ctx.ui = AoMManager(ctx)
        ctx.ui_task = asyncio.create_task(ctx.ui.async_run(), name="UI")
