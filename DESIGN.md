---
name: Swift Live Edit
description: The inspector panel beside a running SwiftUI app: select, nudge, see it land, commit. Floating cards on a ground, tiles inside them.
colors:
  ground: "#ebebee"
  canvas: "#ffffff"
  tile: "#f5f5f7"
  well: "#ececf0"
  well-h: "#e4e4e8"
  chip: "#e9e9ed"
  chip-h: "#dedee3"
  chip-dash: "#8d8d95"
  ro-dash: "#cdcdd2"
  layer-sel: "#f0f0f4"
  chip-cur: "#eef3ff"
  chip-cur-line: "#6189e6"
  chip-cur-ink: "#18181b"
  label: "#52525b"
  status-k: "#63636b"
  rev-fill: "#dedee3"
  hairline: "rgba(24, 24, 27, .09)"
  hairline-2: "rgba(24, 24, 27, .16)"
  ink: "#18181b"
  ink-2: "#3f3f46"
  graphite: "#63636b"
  faint: "#9a9aa2"
  select: "#2459d6"
  select-fill: "#2563eb"
  select-on: "#ffffff"
  select-wash: "#eef3ff"
  select-line: "#b9cdfb"
  ok: "#047635"
  ok-dot: "#22c55e"
  ok-wash: "#e4f4ea"
  bad: "#c42b2b"
  bad-wash: "#fdf0f0"
  bad-line: "#f2c2c2"
  diff-add: "#047635"
  diff-del: "#b42323"
  diff-add-wash: "#e4f4ea"
  diff-del-wash: "#fce9e9"
  live: "#9a4a00"
  live-fill: "#f59e0b"
  live-wash: "#fff6e6"
  live-line: "#f0c36b"
  live-well: "#fde7bf"
  live-well-ink: "#5a2f00"
typography:
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.45
  title:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, sans-serif"
    fontSize: "22px"
    fontWeight: 600
    lineHeight: 28px
    letterSpacing: "-0.01em"
  name:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, sans-serif"
    fontSize: "13px"
    fontWeight: 600
    lineHeight: 19px
  label:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 17px
  code:
    fontFamily: "ui-monospace, SF Mono, Menlo, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.45
  caption:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, sans-serif"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: 16px
  section-label:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, sans-serif"
    fontSize: "11px"
    fontWeight: 600
    letterSpacing: "0.04em"
rounded:
  r-s: "6px"
  r: "8px"
  r-l: "14px"
  r-xl: "20px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  card-edge: "8px"
components:
  card:
    backgroundColor: "{colors.canvas}"
    rounded: "{rounded.r-xl}"
  tile:
    backgroundColor: "{colors.tile}"
    rounded: "{rounded.r-l}"
  folding-tile-head:
    textColor: "{colors.ink}"
    typography: "{typography.name}"
    height: "36px"
    padding: "0 8px"
  hero-chip:
    backgroundColor: "{colors.tile}"
    textColor: "{colors.ink}"
    typography: "{typography.name}"
    rounded: "12px"
    padding: "6px 14px 6px 6px"
    height: "36px"
  row:
    backgroundColor: "{colors.tile}"
    rounded: "12px"
    padding: "6px 6px 6px 12px"
  field-input:
    backgroundColor: "{colors.well}"
    textColor: "{colors.ink}"
    typography: "{typography.code}"
    rounded: "{rounded.r}"
    padding: "0 10px"
    height: "28px"
  field-input-readonly:
    textColor: "{colors.graphite}"
  chip:
    backgroundColor: "{colors.chip}"
    textColor: "{colors.ink-2}"
    typography: "{typography.code}"
    rounded: "{rounded.r}"
    padding: "0 9px"
    height: "28px"
  chip-current:
    backgroundColor: "{colors.chip-cur}"
    textColor: "{colors.chip-cur-ink}"
  menu:
    backgroundColor: "{colors.canvas}"
    rounded: "{rounded.r}"
    padding: "4px"
    width: "240px"
  inset-panel:
    backgroundColor: "{colors.well}"
    rounded: "{rounded.r}"
    padding: "8px"
  pair-shot:
    backgroundColor: "{colors.tile}"
    rounded: "{rounded.r-l}"
    padding: "6px"
  file-tile:
    backgroundColor: "{colors.tile}"
    rounded: "{rounded.r-l}"
  tab-track:
    backgroundColor: "{colors.well}"
    rounded: "{rounded.r}"
    padding: "2px"
    height: "36px"
  tab-selected:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    rounded: "{rounded.r-s}"
    height: "28px"
  dock:
    backgroundColor: "{colors.canvas}"
    rounded: "{rounded.r-xl}"
    padding: "8px 8px 10px"
  pill:
    backgroundColor: "{colors.select-fill}"
    textColor: "{colors.select-on}"
    typography: "{typography.name}"
    rounded: "{rounded.r-l}"
    height: "44px"
    width: "100%"
  button-primary:
    backgroundColor: "{colors.select-fill}"
    textColor: "{colors.select-on}"
    rounded: "{rounded.r-s}"
    height: "28px"
  sheet-file:
    backgroundColor: "{colors.tile}"
    rounded: "12px"
    padding: "10px 14px"
    height: "44px"
  toast:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.canvas}"
    typography: "{typography.label}"
    rounded: "{rounded.r}"
    padding: "8px 12px"
---

# Design System: Swift Live Edit

This file is written from `plugins/live-edit/page/page.css` as it stands in plugin 0.10.0 (slice 8a), not from the plan. Where the two differ, the CSS is the record. `tools/design-check` fails if a custom property in `page.css` is missing from the tables below or carries a different value, in either theme; `tests/helper/test_design_md.py` runs it with the suite.

## Overview

**Creative North Star: "The Quiet Instrument"**

The Swift Live Edit inspector is a design-tool inspector taken from the category and made softer: a narrow pane of floating cards on a ground, with tiles inside the cards, in neutral greys and the Mac's selection blue. A card is a surface that floats on the ground (`--canvas` on `--ground`). A tile (`--tile`) is a surface inside a card: a value row, a folding section, the selection chip, a file. A well (`--well`) is a recess that takes a value. A chip (`--chip`) is a raised control. Its tokens are named for that bench: the ground, the canvas, tiles, wells, chips, hairlines, ink and graphite, and amber that means live.

It is dense and exact. Value rows come in groups (Text, Layout, Appearance), each row a tile with a label, a value and a ⋯, and the result of a write shows under its own row. Everything else waits behind a tab, a folding tile or a menu. It is designed for a 300 to 450 pt Browser pane first and spreads into two columns in a wide window.

The panel says little until something changes, and when a write lands it answers in place: the row washes in selection blue once and its label gains a Δ with the session step, which leads straight to that file in Changes. Colour carries meaning, not decoration: blue marks selection, the current choice and the primary action; green is connected and added; red is failure and removed; amber belongs to real data and the rebuild mark. Light and dark are equals. Every token has a value in each theme with the same role, and `tests/helper/test_contrast.py` holds every pair the file draws (text at 4.5:1, meaningful lines and glyphs at 3:1).

The page's CSP blocks web fonts, so the type is the system UI face throughout, with ui-monospace for code values: file paths, token names, numbers in inputs, diff lines. Numbers are tabular wherever they count or compare. Every icon is drawn by hand as inline SVG on one 16 px grid, and it stays that way.

**Inspect follows frames 11 and 18.** At the step 11 gate the user chose them over frames 33 and 34 for Inspect: the selection is a chip with ⌥↑, ⌥↓ and Details at its right, each value row is its own tile, and Details opens from the chip's panel button. Slice 7, the settled tokens and the decisions on the map win over the frames wherever they disagree.

**Key Characteristics:**
- A ground, floating cards on it, tiles inside the cards, wells and chips on the tiles. No dividers between rows; tiles and air do that work.
- One blue accent (the Mac's selection blue), used for selection, the file line, links, the Δ receipt, the filled primary action and a checked box.
- System UI type on four sizes (11, 12, 13 and the 22 px Changes title), monospace only for code, tabular numbers.
- A 4 px grid with 6, 10 and 12 px steps inside cards: an 8 px edge around a card, 6 px inside it, 4 px between row tiles.
- Soft corners in five steps (6, 8, 14 and 20 px, with 12 px for rows) and shadows only on what floats.
- One authored motion, the write receipt; everything else is a 160 ms state change on one ease-out curve.
- Real data reframes the whole panel in amber; a stale app dims what it shows.

## Colors

A neutral palette with one blue accent and three semantic hues (green, red, amber) that appear only when they mean something. Each token below has a light and a dark value, copied from `page.css`; "same" means the dark theme does not override it. Dark is not an inversion: the ground is darker than the card, tiles are lighter than the card, and wells are darker than the ground, so a value reads as recessed in both themes.

### Tokens

#### Ground, cards, tiles and wells

| Token | Light | Dark | Where |
|---|---|---|---|
| `--ground` | `#ebebee` | `#111114` | The window behind the floating cards, the top block and the dock's gutter |
| `--canvas` | `#ffffff` | `#1c1c1c` | A card: the pane, the drawer, menus, the dock, the selected tab in light |
| `--tile` | `#f5f5f7` | `#252525` | A tile inside a card: a value row, a folding tile, the hero chip, a file tile, the request field |
| `--well` | `#ececf0` | `#161616` | A recessed value: inputs, the tab track, the inset panel, hover on cells and links |
| `--well-h` | `#e4e4e8` | `#0b0b0d` | A well pressed or hovered, and the count capsule |
| `--chip` | `#e9e9ed` | `#303030` | A raised chip: shortcut and token chips, glyph boxes, the selected tab in dark |
| `--chip-h` | `#dedee3` | `#3b3b3b` | A chip hovered, and the Rev pill hovered |
| `--chip-dash` | `#8d8d95` | `#6e6e6e` | The dashed edge of a shortcut chip and the checkbox ring (3:1 on a tile) |
| `--ro-dash` | `#cdcdd2` | `#404040` | The dashed edge of a read-only field: decorative, under 3:1 by decision |
| `--layer-sel` | `#f0f0f4` | `#2e2e2e` | The selected row in Layers |
| `--rev-fill` | `#dedee3` | `#252525` | The Rev pill's fill |

#### Text

| Token | Light | Dark | Where |
|---|---|---|---|
| `--ink` | `#18181b` | `#f4f4f5` | Primary text, the Changes title, the toast's ground |
| `--ink-2` | `#3f3f46` | `#d4d4d8` | Secondary text: chip labels, code in notes, status values |
| `--graphite` | `#63636b` | `#a1a1aa` | Hints, group labels, locations, placeholders, the idle glyphs (4.5:1 on card, tile and well) |
| `--label` | `#52525b` | `#b4b4b4` | A value row's name; Rev's name |
| `--status-k` | `#63636b` | `#b4b4b4` | The status row's names and quiet values |
| `--faint` | `#9a9aa2` | `#6e6e76` | A disabled control's text, and nothing else |

#### Selection (the one accent)

| Token | Light | Dark | Where |
|---|---|---|---|
| `--select` | `#2459d6` | `#7ea6ff` | Text-strength blue: the file line, links, the Δ receipt, Claude's marks in Changes |
| `--select-fill` | `#2563eb` | `#7ea6ff` | Action blue: the primary button, a checked box, the focus outline, the spinner head |
| `--select-on` | `#ffffff` | `#111111` | Text and ticks on the action blue |
| `--select-wash` | `#eef3ff` | `#1d2840` | The landed-row wash, the focus halo, info notices, hover on Δ |
| `--select-line` | `#b9cdfb` | `#34508f` | The edge of the Δ, info notices, the focus ring on the request field, the flash on a file tile |
| `--chip-cur` | `#eef3ff` | `#676f7f` | The current chip's fill: a blue wash in light, a slate in dark |
| `--chip-cur-line` | `#6189e6` | `#676f7f` | The current chip's ring (3:1 on a tile) |
| `--chip-cur-ink` | `#18181b` | `#ffffff` | The current chip's text, in bold |

#### Meaning: connected, failed, changed

| Token | Light | Dark | Where |
|---|---|---|---|
| `--ok` | `#047635` | `#5ad283` | Text-strength green: on-screen pills, a result's check |
| `--ok-dot` | `#22c55e` | `#34d06b` | The connected dot |
| `--ok-wash` | `#e4f4ea` | `#1e2b22` | The on-screen pill's fill |
| `--bad` | `#c42b2b` | `#ff8a8a` | Failure text: failed writes, the red App cell, a removed line's mark |
| `--bad-wash` | `#fdf0f0` | `#3a1d1f` | A failure notice's and the error toast's fill |
| `--bad-line` | `#f2c2c2` | `#6e3034` | A failure notice's and the error toast's edge |
| `--diff-add` | `#047635` | `#7fe0a0` | Added-line counts and code |
| `--diff-del` | `#b42323` | `#ff9c9c` | Removed-line counts and code |
| `--diff-add-wash` | `#e4f4ea` | `#1e2b22` | The block behind an added line |
| `--diff-del-wash` | `#fce9e9` | `#2b2020` | The block behind a removed line |

#### Live (amber)

| Token | Light | Dark | Where |
|---|---|---|---|
| `--live` | `#9a4a00` | `#ffc266` | Text-strength amber: the Data cell's word, the real-data confirm, the ring on Commit and Send |
| `--live-fill` | `#f59e0b` | same | The 3 px real-data frame and the Data cell's fill |
| `--live-wash` | `#fff6e6` | `#2c2112` | The top block's wash on real data, and the confirm box |
| `--live-line` | `#f0c36b` | `#7a5718` | The confirm box's edge |
| `--live-well` | `#fde7bf` | `#3d2e15` | The "needs a rebuild" mark's fill |
| `--live-well-ink` | `#5a2f00` | `#ffe0a8` | The "needs a rebuild" mark's text |

#### Hairlines

| Token | Light | Dark | Where |
|---|---|---|---|
| `--hairline` | `rgba(24, 24, 27, .09)` | `rgba(255, 255, 255, .07)` | A 1 px edge: buttons, pills, notices, the selected layer's inset ring |
| `--hairline-2` | `rgba(24, 24, 27, .16)` | `rgba(255, 255, 255, .13)` | A strong edge: marks, dashed outside-file tiles, the breadcrumb ›, the scrollbar thumb |

#### Elevation

| Token | Light | Dark | Where |
|---|---|---|---|
| `--float` | `0 0 0 1px rgba(24, 24, 27, .06), 0 1px 2px -1px rgba(24, 24, 27, .08), 0 8px 24px rgba(24, 24, 27, .08)` | `0 0 0 1px rgba(255, 255, 255, .08), 0 12px 28px rgba(0, 0, 0, .5)` | Menus, popovers and the toast (a 1 px ring and a soft drop) |
| `--float-sm` | `0 1px 2px rgba(24, 24, 27, .08)` | `0 0 0 1px rgba(255, 255, 255, .06)` | The filled primary button and the selected tab |
| `--float-card` | `var(--float)` | `0 0 0 0 transparent` | A card on the ground: the pane, the drawer, the dock's card. Light only |
| `--sheet` | `0 -1px 0 rgba(24, 24, 27, .06), 0 -10px 28px rgba(24, 24, 27, .10)` | `0 -1px 0 rgba(255, 255, 255, .08), 0 -12px 32px rgba(0, 0, 0, .55)` | The dock cast up over the content: a top edge and a shadow |

#### Shapes

| Token | Light | Dark | Where |
|---|---|---|---|
| `--r-s` | `6px` | same | Buttons, tab segments, icon buttons, the row ⋯ trigger |
| `--r` | `8px` | same | Inputs, chips, menus, notices, the tab track, the inset panel |
| `--r-l` | `14px` | same | Tiles, the drawer, Before/After shots, the request field, the commit pill |
| `--r-xl` | `20px` | same | The pane (a card) and the dock's top corners |

#### Type

| Token | Light | Dark | Where |
|---|---|---|---|
| `--sans` | `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif` | same | The system face, for everything but code |
| `--mono` | `ui-monospace, "SF Mono", Menlo, monospace` | same | Code: values, paths, token names, counts |

#### Motion

| Token | Light | Dark | Where |
|---|---|---|---|
| `--ease` | `cubic-bezier(.23, 1, .32, 1)` | same | The one curve, a strong ease-out |
| `--t` | `160ms var(--ease)` | same | The state change: 160 ms on the curve |

#### Local

| Token | Light | Dark | Where |
|---|---|---|---|
| `--tm` | `6px` | `4px` at 380 pt and under | The Component tile's side margin: 6 px, 4 px at 380 pt and under (declared on #compTile, not on :root) |

### Roles

- **Selection Blue** (`--select`) is text-strength blue; **Action Blue** (`--select-fill`) is the fill. In light the current chip is a blue wash with a deeper ring; in dark it is a slate (`--chip-cur`) with white text, because a blue fill on a dark tile fails 3:1. Selection Wash and Selection Line are the tint and edge of the landed row, the Δ, info notices and the request field's focus halo.
- **Connected Green** (`--ok-dot`) with its text-strength **Ok Green** (`--ok`): the App cell's dot (with a 3 px 20% halo), "on screen" pills, a result's check. Added lines use the diff pair (`--diff-add`, `--diff-add-wash`) with their own greens and reds, set apart from the status colours.
- **Failure Red** (`--bad`, `--bad-wash`, `--bad-line`): failed writes, rebuild and branch notices, the error toast, a removed line's mark.
- **Live Amber** (`--live-fill`, `--live`, `--live-wash`, `--live-line`): the panel-wide frame, the Data cell's fill and the top block's wash when the app runs on real data, and the real-data confirm box. `--live-well` and `--live-well-ink` colour the one pill beside Send that says a change needs a rebuild. Two literals sit in the CSS with the amber fill: `#1c1203` (the Data cell's text on it) and `#3d2a08` (its name).
- **Ground, canvas, tile, well, chip:** see the first table. The selected tab is a raised segment: `--canvas` in light, `--chip` in dark, since the card is too close to the dark track.
- **Hairline / Strong Hairline** (`--hairline`, `--hairline-2`): translucent ink (9% and 16% black in light, 7% and 13% white in dark), so an edge reads the same over a card, a tile or a wash.
- **Ink, Ink 2, Graphite, Label, Faint:** three readable text levels (Ink, Ink 2, Graphite) and a name colour (`--label`, a row's name), plus Faint for a disabled control only. `--status-k` is the status row's names, the same grey as Graphite in light and a lighter one in dark.

### Named Rules

**The One Accent Rule.** Blue is the only hue that marks interaction: selection, the current choice, the write receipt, links and the primary action. Nothing decorative is blue, and no second accent exists. In dark the current chip is a slate, not a blue; the rule is about hue, and the slate is neutral.

**The Amber Means Live Rule.** Amber belongs to real data: the 3 px fixed frame, the amber Data cell and the washed top block appear together and only together. The one other amber is the "needs a rebuild" pill beside Send (`--live-well`), which says the running app is out of step with the code. No row, tile, mark or other pill is amber; a value outside the design system is tagged with a neutral mark. *The old rule said "real data alone"; the shipped page also uses amber for the rebuild pill.*

**The Meaning-Only Colour Rule.** Green, red and amber appear only as state (connected, added, failed, removed, live). A neutral surface is never tinted for variety.

**The Faint Is Disabled Rule.** Faint is the colour of a control that cannot be used and nothing else; it never carries readable information. Disabled controls change colour, not opacity.

## Typography

**Body Font:** System UI (`-apple-system`, `BlinkMacSystemFont`, "SF Pro Text", "Helvetica Neue", `sans-serif`)
**Mono Font:** `ui-monospace` ("SF Mono", Menlo, `monospace`)

**Character:** The platform's own face, set small and even, as a native inspector would. Hierarchy comes from weight and colour more than size; monospace marks anything that is literally code.

### Hierarchy
- **Title** (600, 22px, 28px line, -0.01em): the Changes hero's title ("This session" sits over it in Caption).
- **Name** (600, 13px, 19px line): the selected view's name in the hero chip (its text value follows in 400), folding-tile titles, the commit pill.
- **Body** (400, 13px, 1.45): the page base, tabs (500, 600 when selected), layer rows, ⋯ menu items, the request field, text buttons.
- **Label** (400, 12px, 17px line): status cells, a row's name (in `--label`), crumbs, notices, hints, results, the origin line.
- **Code** (mono 12px): input values, chips, token names, paths, the Claude cell, an edit line's old and new values. The file line is mono 11 px; diff lines and the hunks (− and +) are mono 11px on 16px.
- **Caption** (11px, 16px line; 500 for group labels, 600 for counts, the Δ and step numbers; tabular where it counts): the group labels (Text, Layout, Appearance), "This session", pair captions, count capsules, the Rev pill, marks and pills at 400.
- **Section Label** (600, 11px, 0.04em, uppercase, Graphite): defined for the pane's own title; Layers' own heading (`.layers-pane .pane-h`) overrides it to 500, no tracking and no capitals, as the group labels read.

### Named Rules
**The Four Sizes Rule.** 11, 12 and 13 px, and 22 px for the Changes title. No other sizes. *The old 1.2 Ramp Rule (11, 12, 13, 15, 18) is retired: the build has no 15 or 18.*

**The 11 px Floor Rule.** No text is smaller than 11px, in either appearance.

**The Code Is Mono Rule.** A value that is literally Swift (a token name, a number in an input, a path, a line count, a diff line) is set in monospace; prose about it is not. Counts and step numbers are tabular.

## Layout

A vertical shell of four parts on the ground: a top block (the 36 px status row, an optional drawer and notices, the tabs), a scrolling work area, and the dock docked at the bottom as a sheet.

- **Widths.** A narrow pane is the design size (301 to 450 pt). At 760 px and wider the shell is a two-column grid: Layers (220 to 280 px, its own card, the full height) on the left; Inspect or Changes in the right column, capped at 780 px, with the dock under it. Each column scrolls on its own, and inputs cap at 420 px.
- **The card and its tab bar.** Below 760 px, the tab track sits inside the top of the card (`.cardtop`: 20 px top corners, 6 px padding, a 36 px track of 30 px segments), so rows scroll under a fixed tab bar. The card has an 8 px edge (4 px at 380 pt and under).
- **Rows.** Each row is a tile: an 84 px label (68 px at 380 pt and under), a flexible value and a 28 px ⋯ slot, 4 px apart. A group has its name as a small label above its rows (a lone group hides it). A side row (Padding's sides) is indented 12 px and takes its own columns.
- **The hero.** One chip (glyph box, name and text) with ⌥↑, ⌥↓ and Details at its right; the breadcrumb and the file line under it. The name wraps and never truncates.
- **The Component tile.** A sticky row at the top of Inspect (the glyph in a 28 px box, the component's name over its summary, a chevron), so the folding line stays pinned while the rows scroll; open, its scope box sits under it with a 46 px left inset.
- **The dock.** A sheet over the content: flush with the window's sides and bottom, 20 px top corners, a shadow cast up, lying 20 px over the card; the scroll ends 20 px higher so nothing stays hidden.
- **Hit areas.** Crumbs and chips extend to a 28 px target with an invisible `::after`; the ⋯ trigger and icon buttons are 28 px, the hero's buttons 32 px.
- **Status row at narrow widths.** At 520 px and under every cell keeps a visible name or value; at 400 px the Claude cell drops its session id; under 340 px each cell keeps one word and Rev's name gives way.

## Elevation & Depth

A card floats on the ground in light, with `--float-card` (the same ring-and-drop as `--float`); in dark a card carries no shadow, because the ground is darker than the card. Tiles inside a card are flat. Shadows are otherwise reserved for what floats over the work: the dock sheet (`--sheet`), the ⋯ menu and the toast (`--float`). The filled primary button and the selected tab carry `--float-sm`. Focus adds a 3 px Selection Wash halo rather than lift.

### Named Rules
**The Only-Floaters-Cast Rule.** A surface casts a shadow only if it floats: a card on the ground, the dock sheet, a menu, the toast. Tiles, rows, notices and the top block stay flat and rely on tone and air.

## Shapes

Soft, consistent corners. **`--r-xl` (20 px)** for the card and the dock's top corners. **`--r-l` (14 px)** for tiles, the drawer, Before/After shots, the request field, the commit pill and sheet buttons. **12 px** for a value row, the hero chip, a sheet file tile and the Component tile's head. **`--r` (8 px)** for inputs, chips, menus, notices, the tab track, the inset panel and the toast. **`--r-s` (6 px)** for buttons, tab segments, icon buttons and the row ⋯ trigger. 4 px for inline code, the Δ receipt and breadcrumb hit areas. A few optical steps (9 to 11 px) sit inside the hero, layer rows and the dock's chips. Counts, pills, marks and the Rev number are capsules; status dots and the send button are circles. Borders are 1 px; a dashed border means "empty" or "outside" (a shortcut chip, a read-only field, an outside-file tile).

## Components

### Card
The panel's surface: `--canvas` on the ground, `--r-xl`, the card shadow in light. Every tab's content is a card; the drawer is a smaller one (`--r-l`). The dock is a sheet, not a card (see Dock).

### Tile
A surface inside a card: `--tile`, `--r-l` for a section, 12 px for a row or a chip-sized tile. Never shadowed, never divided by lines.

### Folding tile
- **Head:** a 36 px button, a 12 px drawn chevron in Graphite that turns 90° over 160 ms, a 13 px 600 title, and a 12 px Graphite summary at the right.
- **Plain variants:** More (n) and Not editable here (n) are 40 px rows on the card (title 400 in Ink 2, 16 px chevron); open, More's rows are tiles. The Write log is a folding tile, closed. The same drawn chevron leads every disclosure.

### Hero
The selection chip: `--tile`, 12 px radius, a 24 px glyph box on `--chip`, the name (13 px 600) and its text (400, Graphite); ⌥↑, ⌥↓ and Details are 32 px icon buttons, transparent, Graphite, Well on hover; Details open is `--chip`. Under it the breadcrumb (12 px Graphite, › in Strong Hairline, the current crumb Ink 500) and the file line (11 px mono, Selection Blue, underline on hover). Empty: the sentence at 13 px in Ink 2, then ⌥ and click as keycaps (11 px mono on Well, 4 px radius, a 1 px inset at the bottom).

### In the app
A folding tile under the hero, open by default, 6 px from the card's sides. Its head is the folding tile's, with the size line ("356 × 36 at 12, 208") as the summary; one 12 px Graphite line under the body says why there is no picture or why it may be old (pictures off, scrolled out of sight, window hidden, empty).
- **The well:** the picture is a button (it takes the picture again) on `--well`, `--r`, 120 px tall (160 px from 760 px wide). The crop of the view's part of the window sits centred in it; a hover keeps the well's tone and does not scale.
- **The outline:** the visible part of the view is ringed in two fixed tones, not the panel's theme, because the picture follows the app's appearance: a 2 px `#2459d6` ring (2 px radius) with a 1 px white halo outside it, over the Selection Wash at 40%. A view scrolled out has no outline.
- **Dimmed:** while the app's window is hidden, the crop drops to 45% opacity and the line says it is the last picture taken.
- **Pictures off** (the default since 0.11.0): the well is hidden; the tile is the size line and its line.

### Value row
A tile: label (`--label`, 12 px) · value · ⋯. While writing, the input dims to 60% and the result line reads "Writing…"; after, it shows a check or a red message under the value.
- **Input:** 28 px, mono 12 px, `--well`, `--r`, a transparent border; hover `--well-h`; focus turns `--canvas` with an Action Blue border and the 3 px Selection Wash halo. Unset values stay in their field, italic in Graphite. **Read-only:** transparent, a dashed 1 px `--ro-dash` border, Graphite text; still a Tab stop with the page's focus ring.
- **Ternary card:** one tile with a line per branch sharing three columns (when `cond`, the value, ⋯); under each value a quiet dot and "on screen" or "not on screen" (a state, not a button). A code branch is its text in full, quiet.
- **Scrubbing:** a scrubbable label leads with a 12 px drawn ↔ handle in Graphite, takes an ew-resize cursor, and goes Ink on hover.
- **The inset panel:** ⋯'s other place opens under the row's value: `--well`, `--r`, 8 px padding; its field carries a `--select` ring, then the "Writes at…" line and Close. At 380 pt and under it takes the whole row.

### Chips
28 px, mono 12 px, `--chip`, `--r`, Ink 2, with a hover of `--chip-h`. The **current** chip is `--chip-cur` with a `--chip-cur-line` ring and `--chip-cur-ink` bold text (700). A **shortcut** chip is transparent with a dashed `--chip-dash` border and Graphite text; its border is its only edge, so it keeps 3:1. "More colours (n)" is a Selection Blue text chip.

### Pills, marks and the Δ receipt
- **Pills:** 11 px outlined capsules; "on screen" is green on `--ok-wash`, "not on screen" is Graphite on a Hairline.
- **Marks:** ("hardcoded", "no token") a neutral outlined pill, 18 px tall, Ink 2 on a Strong Hairline, no fill.
- **Δn:** the landed row's label gains a small outlined button (Caption 600, tabular, 18 px tall, 4 px radius, Selection Line border, Selection Blue text, Selection Wash on hover). It stays until the session is committed or that step is undone, and opens Changes at that file.

### The write receipt (signature)
When a write lands, its row washes in Selection Wash and fades to transparent over 600 ms on the curve; the Δn appears. Clicking it opens Changes at the file, scrolls it into view and flashes the file tile with a 3 px Selection Line ring over 900 ms. This is the one authored motion in the panel.

### Row menu (⋯)
A 28 px trigger (Graphite, Well when open) opening a menu: `--canvas`, `--r`, `--float`, 4 px inset, 240 to 300 px wide. It grows from its top-right corner (scale .96 → 1 with a fade, 160 ms). Items are borderless 13 px rows, 30 px tall, Well on hover. While it is open, bare digits pick items, each showing its digit at the right in 12 px mono Graphite; Esc closes it.

### Ask Claude…
A quiet text button on the card: a 40 px row, Selection Blue 13 px 500 with a drawn plus, underlined on hover.

### Status row
A 36 px row of borderless cells on the ground: 12 px, Ink 2, names in `--status-k`. The App cell grows and leads with a 7 px connection dot (green with a halo when connected, red when it fails); Rev is a 20 px pill (`--rev-fill`, `--chip-h` on hover) with its name in `--label` and its number in Ink 600, tabular. The Claude cell's value is mono; busy turns it Selection Blue. Hover and open take Well; opening a cell drops a drawer below (fade and a 4 px drop). When the App cell is in trouble (its dot red), its sentence wraps and the row grows past 36 px to show it whole, the other cells centred beside it; 18 px lines with 9 px above and below, so one line still fills 36 px (slice 10 step 14: the lost-link sentence was cut off in a narrow pane).

### Tabs
A segmented track on `--well` (`--r`, 2 px padding, 2 px gap); each tab is a 28 px segment, 13 px 500 Graphite; the selected one is raised (`--canvas`, `--chip` in dark, `--float-sm`), Ink 600. Changes carries a tabular count capsule. Below 760 px the track sits inside the card's top.

### Notices
One strip each under the status row: `--canvas`, `--r`, 1 px Hairline, 8 px padding, 12 px text, actions at the right. Failures take the red wash and line; info (rebuilt, reset) takes the blue wash and line.

### Layers
A quiet "Layers" label as the group labels, then 36 px rows (10 px radius, 13 px on 19 px, a 16 px kind glyph) with the file at the right edge in 11 px mono Graphite. The selected row is `--layer-sel` with an inset Hairline and a semibold name; only its file turns Selection Blue. The file gives way first at narrow widths; a name too long ends in an ellipsis.

### Changes
- **Hero:** "This session" over a 22 px title; the counts line at 13 px (added in `--diff-add`, removed in `--diff-del`, mono, tabular) and Undo, a 32 px button in Ink 2, on that line.
- **Before/After pairs:** two shots side by side, each a tile (`--r-l`, 6 px padding) with a 12 px Graphite caption; a missing picture is a well with a centred note; a screen's name sits above as a Caption.
- **File tile:** a folding tile per file: the path in 12 px mono (the file's name bold in Ink, its folder in Graphite), the +/− counts, then its edit lines as parts. A line shows who made it (a 16 px glyph, Selection Blue for Claude), old value → new value as chips (the new one styled as the current chip), the place in mono 11 px and the step number. Claude's bigger changes show as a block per side (− on `--diff-del-wash`, + on `--diff-add-wash`, 11 px mono, 6 px radius). Show the diff opens the full diff, 11 px mono.
- **Outside files:** a dashed Strong Hairline tile, transparent, name in Ink 2. **Write log:** a folding tile, closed.
- **Empty:** a quiet sentence in the hero's place; no dashed box.

### Dock
One sheet at the bottom: `--canvas`, 20 px top corners, `--sheet` cast up, flush with the window's sides and bottom, 8 px padding.
- **Slim lines:** the turn line (a 12 px blue spinner while Claude works) and the About chip (a 22 px glyph box on `--chip`, 12 px text on `--tile`, 11 px radius).
- **Request field:** `--tile`, `--r-l`, one line until it is focused, typed in or prepared; focus adds a 1 px Selection Line inset and the 3 px halo. The Send button is a 28 px blue circle, a drawn arrow, with ⌘↩ named in the footer at 11 px Graphite.
- **Commit pill:** on Changes, a full-width 44 px primary (`--r-l`, 13 px 600) in the field's place.
- **Commit sheet:** the same place: the branch chip with a 32 px close button; a note; the files as tiles (44 px, 12 px radius, a mono path, a count and an 18 px checkbox with a 1.5 px `--chip-dash` ring, filled `--select-fill` with a drawn tick when ticked), scrolling past 45 vh; then Close (on `--tile`) and the primary, 44 px, `--r-l`.
- **Rebuild pill:** beside Send, `--live-well` with `--live-well-ink`, 11 px 600, a capsule; on its own line under 380 pt.

### Buttons
Quiet and outlined until they are the one thing to do: 28 px (13 px text), 4 × 8 px padding, `--r-s`, a 1 px Hairline border on `--canvas`; hover `--well`, active `--well-h` and a .97 scale over 100 ms. Disabled: Faint text, no hover; the primary goes to a Well fill, loses its shadow. Never an opacity fade. **Primary:** `--select-fill` fill and border, `--select-on` 500 text, `--float-sm`, hover brightens 8%; one per context. **Icon button:** 28 px on `--well`, no border, a 14 px stroked drawn icon (16 px grid, 1.5 stroke, round caps and joins). The drawn set is up, down, more (⋯), chevron, drag handle (↔), check, cross, plus and the kind glyphs; no text glyph stands in for an icon. **Text link:** `--select`, underlined in `--select-line`, the line darkens on hover.

### Toast
A centred `--ink` card with `--canvas` text, 12 px, 8 × 12 px padding, `--r`, `--float`, rising 6 px on entry; failures use the red wash and Failure Red text with a red edge.

### Real-data and stale modes
- **Real data:** a fixed 3 px `--live-fill` frame around the whole panel, the top block on `--live-wash`, the Data cell filled amber, and a gap then 1 px of `--live` around Send and Commit.
- **Stale (app not connected):** the selection, file line and values drop to 45% opacity and layers to 60%, so last-known never reads as live.

### Motion
One curve, `--ease` (`cubic-bezier(.23, 1, .32, 1)`), a strong ease-out. State changes (background, border, colour, chevron rotation) take `--t` (160 ms); presses scale to .97 over 100 ms; the drawer drops 4 px, menus grow from their trigger's corner, the toast rises 6 px. The landed wash (600 ms) and the file-tile flash (900 ms) are the receipt. Under reduced motion every duration collapses to 1 ms and the spinner becomes a static dot.

## Do's and Don'ts

### Do:
- **Do** put each value row on its own tile, grouped into Text, Layout and Appearance, with the write's result under its own value.
- **Do** answer a landed write with the receipt: one 600 ms Selection Wash on its row and a Δn that leads to the file in Changes.
- **Do** use Action Blue for exactly one filled primary per context, and Selection Blue for links, the file line and the Δ.
- **Do** keep the nesting: ground, card, tile, then well or chip. A surface one level in is lighter than its parent in dark and a step off it in light.
- **Do** float only the cards, the dock sheet, menus and the toast.
- **Do** set token names, numbers, paths and diffs in ui-monospace, and everything else in the system UI face.
- **Do** define every new colour as a token with a value in both themes, and join it to a pair in `tests/helper/test_contrast.py`.
- **Do** frame the whole panel in amber whenever the app runs on real data, and dim last-known content when the app is stale.
- **Do** draw icons by hand as inline SVG on the 16 px grid with a 1.5 stroke; lead every disclosure with the one drawn chevron.
- **Do** give small controls (chips, crumbs) a 28 px hit area.

### Don't:
- **Don't** load web fonts or image files for the page's own look; the CSP blocks them, and the system face is the choice.
- **Don't** introduce a second accent hue or tint neutral surfaces for decoration.
- **Don't** use amber outside real-data mode and the rebuild pill.
- **Don't** divide value rows with lines; tiles and air do that work.
- **Don't** add a second authored motion; state changes use the one 160 ms ease-out.
- **Don't** fade a disabled control with opacity, or use Faint for anything readable.
- **Don't** use a text glyph (▸, ⋯, ↔) as an icon; breadcrumb separators, keycaps and the Δ step label are typography, not icons.
- **Don't** set text below 11 px or between the four sizes.
- **Don't** stack equal-weight sections; secondary detail goes behind a tab, a folding tile or the ⋯ menu.
