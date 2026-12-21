"""Slice 8 step 2 (rule 50, #17, #19, #28 Q4): every colour pair `page.css` draws, in both themes, read from the file itself.

Text needs 4.5:1 (WCAG 2.2 SC 1.4.3; all panel text is 11–13 px). Rings, hairlines and glyphs that carry meaning need 3:1
(SC 1.4.11). Decorative lines and disabled controls are listed with their ratios but not held to a threshold (#17's
"Required?" column). A translucent colour is composited over the surface under it first.

A colour token added to `page.css` must join a pair here, or the decorative list, in the step that adds it.

  python3 -m unittest tests.helper.test_contrast
  python3 tests/helper/test_contrast.py --table contrast.md   # writes the table
"""

import re
import sys
import unittest
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "plugins/live-edit/page/page.css"
TEXT, NON_TEXT = 4.5, 3.0
SURFACES = ["ground", "canvas", "tile", "well", "chip"]

# (foreground, background, threshold, where it is drawn). A name is a custom property; "#rrggbb" is a literal in page.css.
PAIRS = []


def pair(fg, bg, need, where):
    PAIRS.append((fg, bg, need, where))


# Text: the three readable levels, the accent and the two states on every surface a card, tile, well or chip gives.
for fg, where in [("ink", "text-1"), ("ink-2", "text-2: labels"), ("graphite", "text-3: muted, placeholders, paths"),
                  ("select", "accent: links, file line, current chip"), ("ok", "green: counts, done"),
                  ("bad", "red: errors, removed counts")]:
    for bg in SURFACES:
        pair(fg, bg, TEXT, where)
# Text on tinted fills.
pair("select", "select-wash", TEXT, "current chip, selected layer, Δ hover")
pair("ink", "select-wash", TEXT, "::selection, info notices")
pair("select-on", "select-fill", TEXT, "primary button (Send, Commit)")
pair("ink", "chip-h", TEXT, "a hovered chip")
pair("chip-cur-ink", "chip-cur", TEXT, "the current chip (step 11: frames 11 and 18)")
pair("chip-cur-line", "tile", NON_TEXT, "the current chip's edge: the ring in light, the fill in dark (step 11)")
pair("label", "tile", TEXT, "a row's name on its card (step 11)")
pair("label", "canvas", TEXT, "a row's name in Not editable here (step 11)")
pair("status-k", "ground", TEXT, "the status row's names and Copy of data (step 11)")
pair("label", "rev-fill", TEXT, "Rev in its pill (step 11)")
pair("ink", "rev-fill", TEXT, "the revision number in its pill (step 11)")
pair("ink", "layer-sel", TEXT, "the selected layer's name (step 11, frames 13 and 19)")
pair("select", "layer-sel", TEXT, "the selected layer's file (step 11)")
pair("ink", "well-h", TEXT, "tab count, Rev capsule")
pair("ok", "ok-wash", TEXT, "the on-screen pill")
pair("bad", "bad-wash", TEXT, "error toast")
pair("ink", "bad-wash", TEXT, "failure notices")
pair("diff-del", "diff-del-wash", TEXT, "removed line, its frame 16/17 wash (step 11)")
pair("diff-add", "diff-add-wash", TEXT, "added line, its frame 16/17 wash (step 11)")
pair("bad", "diff-del-wash", TEXT, "the − on a removed line (step 11)")
pair("ok", "diff-add-wash", TEXT, "the + on an added line (step 11)")
pair("diff-add", "canvas", TEXT, "the hero's +n (step 11, the user: the diff's green)")
pair("diff-del", "canvas", TEXT, "the hero's −n (step 11)")
pair("diff-add", "tile", TEXT, "a file row's +n (step 11)")
pair("diff-del", "tile", TEXT, "a file row's −n (step 11)")
pair("live", "live-wash", TEXT, "real data: status row, drawer line")
pair("live", "canvas", TEXT, "real data: drawer line")
pair("live", "tile", TEXT, "real data: status cell")
pair("ink", "live-wash", TEXT, "real data: confirm box")
pair("live-well-ink", "live-well", TEXT, "amber \"Back to copy\" button")
pair("#1c1203", "live-fill", TEXT, "real data: the amber Data cell")
pair("#3d2a08", "live-fill", TEXT, "real data: the Data cell's name")
pair("canvas", "ink", TEXT, "toast")
# Non-text that carries meaning (#17's "Required? Yes", #28 Q4).
for bg in ["canvas", "tile", "well", "select-wash"]:
    pair("select", bg, NON_TEXT, "a selected layer, the Δ mark")
for bg in ["canvas", "tile"]:
    pair("chip-dash", bg, NON_TEXT, "dashed chip border: token not applied")
for bg in ["canvas", "tile", "well", "chip"]:
    pair("graphite", bg, NON_TEXT, "glyphs: ⋯, disclosure, grip")
for bg in SURFACES + ["select-wash"]:
    pair("select-fill", bg, NON_TEXT, "focus ring")
pair("live", "canvas", NON_TEXT, "amber ring on real data (a --canvas gap keeps it off the blue fill)")
pair("live", "tile", NON_TEXT, "amber ring on the send button in the field (a --tile gap; slice 8 step 8)")
pair("chip-dash", "tile", NON_TEXT, "an unticked box's ring against its row (slice 8 step 8)")

# Drawn, but not held to a threshold: decoration, grouping surfaces, or a state the text already names (#17). Listed so the
# table shows them, and so every colour token is accounted for.
DECORATIVE = [
    ("canvas", "ground", "card on the ground: grouping"),
    ("tile", "canvas", "tile in a card: grouping"),
    ("well", "ground", "tab track on the ground: grouping"),
    ("canvas", "well", "current tab segment (dark: --chip): its ink, weight and aria-selected say it"),
    ("chip", "tile", "chip fill: its text names it"),
    ("chip-cur", "tile", "current chip fill in light, a wash: its ring says it (step 11)"),
    ("ro-dash", "tile", "a read-only field's subtle dashed edge (step 11): its value text carries it"),
    ("ro-dash", "canvas", "the same, in Not editable here (step 11)"),
    ("well", "tile", "recessed input: always shows a value"),
    ("hairline", "canvas", "light card ring, code block edge"),
    ("hairline-2", "canvas", "dashed out-of-scope border, breadcrumb ›"),
    ("select-line", "canvas", "Δ border, link underline: the text carries it"),
    ("bad-line", "bad-wash", "notice border"),
    ("live-line", "live-wash", "notice border"),
    ("ok-dot", "tile", "connected dot: the cell's text says it"),
    ("live-fill", "canvas", "real-data frame: the status row says it"),
    ("faint", "canvas", "disabled controls only (exempt)"),
]


# Slice 8 step 18 (rule 50): the In the app tile's outline is drawn on the app's own picture, so its backdrop is the app's colour,
# not a panel token. Tidepool's two windows stand for it: its light canvas and its dark one (the trial's `Surface` colours).
# the user chose option A (9 Dec): the ring is two fixed tones, not a theme token: the light theme's --select blue with a 1 px white
# halo outside it, so one of them reads on a light picture and the other on a dark one, whichever theme the panel is in.
APP_LIGHT, APP_DARK = "#ffffff", "#1c1c1c"
RING, HALO = "#2459d6", "#ffffff"
DIM = 0.45  # `.apppic.dim .appcrop`: the stale picture of a hidden window, over --well
PICTURE_PAIRS = [(RING, APP_LIGHT, NON_TEXT, "the outline's blue line on a light app's picture"),
                 (HALO, APP_DARK, NON_TEXT, "the outline's white halo on a dark app's picture"),
                 (RING, HALO, NON_TEXT, "the blue line against its own halo: the two tones stay apart on a mid-grey picture")]


def dimmed_ratio(theme: dict, fg: str, bg: str) -> float:
    """The outline against its picture when both are drawn at DIM over --well (the window is hidden)."""
    well = colour(theme, "well")
    mix = lambda c: tuple(DIM * x + (1 - DIM) * y for x, y in zip(colour(theme, c, under=colour(theme, bg))[:3], well[:3]))
    f, b = mix(fg), mix(bg)
    hi, lo = sorted((luminance(f), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# MARK: - page.css

def blocks(css: str) -> tuple[str, str]:
    """The light `:root` block and the dark one inside `prefers-color-scheme: dark`."""
    light = re.search(r"^:root\s*\{(.*?)^\}", css, re.S | re.M).group(1)
    dark_media = css[css.index("@media (prefers-color-scheme: dark)"):]
    dark = re.search(r":root\s*\{(.*?)\}", dark_media, re.S).group(1)
    return light, dark


def props(block: str) -> dict[str, str]:
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"--([\w-]+)\s*:\s*([^;]+);", block)}


def rgba(value: str):
    """(r, g, b, a) in 0–255 and 0–1, or None if the value isn't a single colour."""
    v = value.strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{6})([0-9a-f]{2})?", v)
    if m:
        h = m.group(1)
        a = int(m.group(2), 16) / 255 if m.group(2) else 1.0
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)", v)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4) or 1)
    return None


def themes(css: str) -> dict[str, dict[str, tuple]]:
    light_block, dark_block = blocks(css)
    light = props(light_block)
    dark = {**light, **props(dark_block)}  # dark overrides; the rest it inherits
    out = {}
    for name, values in (("light", light), ("dark", dark)):
        out[name] = {k: c for k, v in values.items() if (c := rgba(v))}
    return out


def colour(theme: dict, name: str, under=None) -> tuple:
    c = rgba(name) if name.startswith("#") else theme[name]
    r, g, b, a = c
    if a < 1:
        base = under if under is not None else theme["canvas"]
        r, g, b = (a * x + (1 - a) * y for x, y in zip((r, g, b), base[:3]))
    return r, g, b, 1.0


def luminance(c) -> float:
    def ch(x):
        x /= 255
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(x) for x in c[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(theme: dict, fg: str, bg: str) -> float:
    b = colour(theme, bg)
    f = colour(theme, fg, under=b)
    hi, lo = sorted((luminance(f), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def hexof(theme, name, under=None) -> str:
    r, g, b, _ = colour(theme, name, under)
    return "#%02x%02x%02x" % (round(r), round(g), round(b))


# MARK: - the tests

CSS = CSS_PATH.read_text()
HTML_NOTE = re.search(r'<p id="appNote" class="([^"]*)"', (CSS_PATH.parent / "index.html").read_text()).group(1)
THEMES = themes(CSS)


class Tokens(unittest.TestCase):
    def test_both_themes_parse_and_hold_19s_names(self):
        for theme in THEMES.values():
            for name in ["ground", "canvas", "tile", "chip", "chip-h", "well", "ok-wash", "live-well"] + SURFACES:
                self.assertIn(name, theme)
        self.assertIn("--r-xl: 20px", CSS)

    def test_no_chrome_left(self):
        self.assertNotIn("--chrome", CSS)

    def test_19s_values(self):
        light, dark = THEMES["light"], THEMES["dark"]
        want = {"ground": ("#ebebee", "#111114"), "tile": ("#f5f5f7", "#252525"), "chip": ("#e9e9ed", "#303030"),
                "canvas": ("#ffffff", "#1c1c1c"), "well": ("#ececf0", "#161616"), "graphite": ("#63636b", "#a1a1aa"),
                "select": ("#2459d6", "#7ea6ff"), "select-fill": ("#2563eb", "#7ea6ff"), "select-on": ("#ffffff", "#111111"),
                "ok": ("#047635", "#5ad283"), "chip-dash": ("#8d8d95", "#6e6e6e"),
                "diff-add": ("#047635", "#7fe0a0"), "diff-del": ("#b42323", "#ff9c9c"),
                "diff-add-wash": ("#e4f4ea", "#1e2b22"), "diff-del-wash": ("#fce9e9", "#2b2020"),
                "live-well": ("#fde7bf", "#3d2e15"), "live-well-ink": ("#5a2f00", "#ffe0a8")}
        for name, (lv, dv) in want.items():
            self.assertEqual((hexof(light, name), hexof(dark, name)), (lv, dv), name)

    def test_chip_h_is_one_step_past_chip(self):
        # #19 left --chip-h to the first hover drawn: one tonal step further from the card than --chip, in each theme.
        for name, theme in THEMES.items():
            card, chip, hover = (luminance(colour(theme, n)) for n in ("canvas", "chip", "chip-h"))
            self.assertGreater(abs(hover - card), abs(chip - card), name)
            self.assertLess(ratio(theme, "chip-h", "chip"), 1.25, name)  # a step, not a jump

    def test_every_colour_token_is_paired_or_listed(self):
        named = {n for fg, bg, *_ in PAIRS + DECORATIVE for n in (fg, bg) if not n.startswith("#")}
        for name, theme in THEMES.items():
            self.assertEqual(sorted(set(theme) - named), [], f"{name}: a colour token with no pair in test_contrast")


class OutlineOnThePicture(unittest.TestCase):
    """Step 18: the outline against the picture it sits on, the same in both themes (option A)."""

    def test_the_ring_is_held_on_a_light_and_a_dark_picture_in_both_themes(self):
        for t in THEMES:
            for fg, bg, need, where in PICTURE_PAIRS:
                self.assertGreaterEqual(ratio(THEMES[t], fg, bg), need, f"{t}: {where}")

    def test_the_ring_in_the_css_is_the_pair_tested(self):
        r = re.search(r"^\.appoutline \{([^}]*)\}", CSS, re.M).group(1)
        self.assertIn(f"border: 2px solid {RING}", r)
        self.assertIn(f"box-shadow: 0 0 0 1px {HALO}", r)
        self.assertEqual(hexof(THEMES["light"], "select"), RING)  # the ring is the light theme's --select, fixed

    def test_the_outline_on_its_wash(self):
        # the wash (40 % --select-wash) is over the picture; where the picture is the panel's own colour, the pair is
        # --select on --select-wash (held above).
        for t in THEMES:
            self.assertGreaterEqual(ratio(THEMES[t], "select", "select-wash"), NON_TEXT, t)

    def test_the_state_lines_are_text_on_the_tile(self):
        # the lines under the picture (hidden, scrolled out, off, empty) and the size line in the title row are --graphite
        # on --tile (`.appnote` is `.muted`, `.fold-sum` is --graphite); already held above, asserted here by the CSS.
        self.assertIn("color: var(--graphite)", re.search(r"^\.fold-sum \{([^}]*)\}", CSS, re.M).group(1))
        self.assertIn("muted", HTML_NOTE.split())
        for t in THEMES:
            self.assertGreaterEqual(ratio(THEMES[t], "graphite", "tile"), TEXT, t)

    def test_the_dimmed_outline_is_listed(self):
        # A hidden window's picture is the last one taken, dimmed: its outline is not held to a threshold (the line under it
        # says "hidden", and the size line has the numbers), but the ratio is measured so the table shows it.
        for bg in (APP_LIGHT, APP_DARK):
            self.assertGreater(dimmed_ratio(THEMES["light"], RING, bg), 1.0)


class Contrast(unittest.TestCase):
    def test_every_pair_passes_in_both_themes(self):
        fails = [f"{t} {fg} on {bg} ({where}): {ratio(THEMES[t], fg, bg):.2f} < {need}"
                 for t in THEMES for fg, bg, need, where in PAIRS if ratio(THEMES[t], fg, bg) < need]
        self.assertEqual(fails, [])

    def test_light_bad_on_chip(self):
        # #17 measured 4.45 against the frames' #E4E4E9 chip; #19's #E9E9ED lifts it over 4.5, so the pair is held, not
        # excluded (the plan's "not drawn" guard is no longer needed, and the test guards it either way).
        self.assertGreaterEqual(ratio(THEMES["light"], "bad", "chip"), TEXT)

    def test_the_current_chip_is_filled_and_bold(self):
        # Step 11 (the user's gate, frames 11 and 18): a filled chip in bold ink replaces #17's 1 px --select ring.
        self.assertRegex(CSS, r"\.opt\.cur \{[^}]*background: var\(--chip-cur\);[^}]*border-color: var\(--chip-cur-line\);"
                              r"[^}]*font-weight: 700;")

    def test_the_dashed_chip_uses_its_token(self):
        self.assertIn("border: 1px dashed var(--chip-dash)", CSS)

    def test_the_amber_ring_has_a_gap(self):
        # Slice 8 step 8 (#23): 1 px of amber after a gap of the surface it sits on: the card for the pill, the field for Send.
        self.assertIn("box-shadow: 0 0 0 2px var(--canvas), 0 0 0 3px var(--live);", CSS)
        self.assertIn("body.real #askSend { box-shadow: 0 0 0 2px var(--tile), 0 0 0 3px var(--live); }", CSS)

    def test_faint_is_for_disabled_only(self):
        uses = [l.strip() for l in CSS.splitlines() if "var(--faint)" in l]
        self.assertTrue(uses)
        for line in uses:
            self.assertIn(":disabled", line, line)


def table() -> str:
    rows = ["# Slice 8: contrast of every pair page.css draws",
            "",
            "Generated by `tests/helper/test_contrast.py --table` from `plugins/live-edit/page/page.css` (rule 50).",
            "Text needs 4.5:1, meaningful non-text 3:1; decorative pairs are listed without a threshold (#17).",
            "Translucent colours are composited over the surface under them.",
            "",
            "| Foreground | Background | Where | Need | Light | Dark |",
            "|---|---|---|---|---|---|"]

    def cell(t, fg, bg, need):
        th = THEMES[t]
        r = ratio(th, fg, bg)
        mark = "" if need is None or r >= need else " **fail**"
        return f"{r:.2f} (`{hexof(th, fg, colour(th, bg))}` on `{hexof(th, bg)}`){mark}"

    for fg, bg, need, where in PAIRS:
        rows.append(f"| `{fg}` | `{bg}` | {where} | {need:g}:1 | {cell('light', fg, bg, need)} | {cell('dark', fg, bg, need)} |")
    for fg, bg, where in DECORATIVE:
        rows.append(f"| `{fg}` | `{bg}` | {where} | — | {cell('light', fg, bg, None)} | {cell('dark', fg, bg, None)} |")
    n = len(PAIRS) * 2
    fails = sum(1 for t in THEMES for fg, bg, need, _ in PAIRS if ratio(THEMES[t], fg, bg) < need)
    rows += ["", f"{len(PAIRS)} held pairs × 2 themes = {n} checks, {fails} failing; {len(DECORATIVE)} decorative pairs listed.",
             "", "## The outline on the app's picture (step 18, the user's option A)", "",
             "The picture is the app's, so its backdrop is the app's colour: Tidepool's light canvas "
             f"`{APP_LIGHT}` and its dark one `{APP_DARK}`. The outline is a ring in two fixed tones, the same in both "
             f"themes: `{RING}` (the light theme's `--select`), 2 px, with a 1 px `{HALO}` halo outside it.", "",
             "| Pair | Need | Light panel | Dark panel | Status |", "|---|---|---|---|---|"]
    for fg, bg, need, where in PICTURE_PAIRS:
        rl, rd = ratio(THEMES["light"], fg, bg), ratio(THEMES["dark"], fg, bg)
        rows.append(f"| {where} (`{fg}` on `{bg}`) | {need:g}:1 | {rl:.2f} | {rd:.2f} | {'held' if min(rl, rd) >= need else '**fail**'} |")
    for bg in (APP_LIGHT, APP_DARK):
        rows.append(f"| the same ring when the window is hidden, on `{bg}` (picture and ring at {DIM:.0%} over `--well`; the line "
                    f"under it says so) | — | {dimmed_ratio(THEMES['light'], RING, bg):.2f} | {dimmed_ratio(THEMES['dark'], RING, bg):.2f} | listed, not held |")
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    if "--table" in sys.argv:
        out = Path(sys.argv[sys.argv.index("--table") + 1])
        out.write_text(table())
        print(f"wrote {out}")
    else:
        unittest.main()
