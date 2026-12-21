# Design: Swift Live Edit

The look of the inspector panel. The source is `plugins/live-edit/page/page.css`; where this file and the CSS differ, the CSS is right.
`tools/design-check` (run by the test suite) fails when a custom property in `page.css` is missing from the tables under
[Tokens](#tokens), or has a different value in either theme.

## Principles

- **A quiet tool.** A narrow pane of cards floating on a ground, with tiles inside the cards and inputs or chips on the tiles. Tone and space separate things; there are no dividers between rows.
- **Say little until something changes.** Detail waits behind a tab, a folding tile or the ⋯ menu. A write's result shows under its own row.
- **Colour means state.** Blue is selection, the current choice, links and the primary action. Green is connected or added. Red is failed or removed. Amber is real data, or a change that needs a rebuild. Nothing decorative is coloured.
- **Light and dark are equals.** Every colour has a role in both. In dark, tiles are lighter than the card and wells are darker than the ground.

## Rules

- Add a colour as a token with a value in both themes, and add its pair to `tests/helper/test_contrast.py` (text 4.5:1, meaningful lines and glyphs 3:1).
- `--faint` is for disabled controls only. A disabled control changes colour, not opacity.
- One filled primary button per context.
- Text sizes are 11, 12 and 13 px, plus 22 px for the Changes title. Nothing is smaller than 11 px.
- The system UI face everywhere; monospace for code (token names, input numbers, paths, diffs). Numbers that count or compare are tabular. The page's CSP blocks web fonts.
- Icons are hand-drawn inline SVG on a 16 px grid, 1.5 stroke, round caps and joins. No text character stands in for an icon.
- Small controls (chips, crumbs) have a hit area of at least 28 px.
- Only floating surfaces cast a shadow: the card (light theme only), the dock, menus and the toast, plus the primary button and selected tab (`--float-sm`).

## Layout

From top to bottom: the status row and tabs, the scrolling work area, and the dock.

- **Narrow (the design size, 301 to 450 pt):** one column. The tabs sit inside the top of the card.
- **760 px and wider:** Layers in its own column on the left (220 to 280 px); Inspect or Changes on the right (up to 780 px), with the dock under it.
- **380 pt and under:** tighter card edges and row labels.

## Components

- **Card:** `--canvas`, `--r-xl`. **Tile:** `--tile`, `--r-l` (12 px for a row). Tiles are flat.
- **Value row:** a tile with a label, a value and a ⋯. While writing, the input dims and the result line reads "Writing…"; then a check, or a red message. A read-only value has a dashed `--ro-dash` edge and stays reachable by Tab.
- **Chips:** 28 px on `--chip`. The current one has `--chip-cur`, a ring and bold text. A shortcut chip is transparent with a dashed edge.
- **Folding tile:** a 36 px head with a chevron, a title and a summary. Every disclosure uses the same chevron.
- **Selection:** a chip naming the selected view, with up, down and Details buttons, then its breadcrumb and file line. The name wraps and never truncates.
- **In the app:** a picture of the view with a two-tone outline that does not follow the panel's theme, because the picture follows the app's. Pictures are off by default.
- **Changes:** a title and counts with Undo, Before and After pictures, then one folding tile per file with each edit as old value → new value.
- **Dock:** the request field with Send; on Changes, the Commit button, which opens a sheet to choose the branch and files.
- **Real data:** a 3 px amber frame around the panel, an amber wash on the top block, a filled Data cell, and a ring on Send and Commit. All appear together.
- **App not connected:** the last known selection and values dim, so they never read as live.

## Motion

State changes take `--t` (160 ms, one ease-out curve). Menus, the drawer and the toast have small entrances. The one
expressive motion is the write receipt: the landed row washes blue and fades over 600 ms, and a Δ appears that opens
that file in Changes. Under reduced motion, durations drop to 1 ms and the spinner stops.

## Tokens

"same" means the dark theme does not override the value.

### Ground, cards, tiles and wells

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

### Text

| Token | Light | Dark | Where |
|---|---|---|---|
| `--ink` | `#18181b` | `#f4f4f5` | Primary text, the Changes title, the toast's ground |
| `--ink-2` | `#3f3f46` | `#d4d4d8` | Secondary text: chip labels, code in notes, status values |
| `--graphite` | `#63636b` | `#a1a1aa` | Hints, group labels, locations, placeholders, the idle glyphs (4.5:1 on card, tile and well) |
| `--label` | `#52525b` | `#b4b4b4` | A value row's name; Rev's name |
| `--status-k` | `#63636b` | `#b4b4b4` | The status row's names and quiet values |
| `--faint` | `#9a9aa2` | `#6e6e76` | A disabled control's text, and nothing else |

### Selection (the one accent)

| Token | Light | Dark | Where |
|---|---|---|---|
| `--select` | `#2459d6` | `#7ea6ff` | Blue text: the file line, links, the Δ, Claude's marks in Changes |
| `--select-fill` | `#2563eb` | `#7ea6ff` | Action blue: the primary button, a checked box, the focus outline, the spinner head |
| `--select-on` | `#ffffff` | `#111111` | Text and ticks on the action blue |
| `--select-wash` | `#eef3ff` | `#1d2840` | The landed-row wash, the focus halo, info notices, hover on Δ |
| `--select-line` | `#b9cdfb` | `#34508f` | The edge of the Δ, info notices, the focus ring on the request field, the flash on a file tile |
| `--chip-cur` | `#eef3ff` | `#676f7f` | The current chip's fill: a blue wash in light, a slate in dark |
| `--chip-cur-line` | `#6189e6` | `#676f7f` | The current chip's ring (3:1 on a tile) |
| `--chip-cur-ink` | `#18181b` | `#ffffff` | The current chip's text, in bold |

### Meaning: connected, failed, changed

| Token | Light | Dark | Where |
|---|---|---|---|
| `--ok` | `#047635` | `#5ad283` | Green text: on-screen pills, a result's check |
| `--ok-dot` | `#22c55e` | `#34d06b` | The connected dot |
| `--ok-wash` | `#e4f4ea` | `#1e2b22` | The on-screen pill's fill |
| `--bad` | `#c42b2b` | `#ff8a8a` | Failure text: failed writes, the red App cell, a removed line's mark |
| `--bad-wash` | `#fdf0f0` | `#3a1d1f` | A failure notice's and the error toast's fill |
| `--bad-line` | `#f2c2c2` | `#6e3034` | A failure notice's and the error toast's edge |
| `--diff-add` | `#047635` | `#7fe0a0` | Added-line counts and code |
| `--diff-del` | `#b42323` | `#ff9c9c` | Removed-line counts and code |
| `--diff-add-wash` | `#e4f4ea` | `#1e2b22` | The block behind an added line |
| `--diff-del-wash` | `#fce9e9` | `#2b2020` | The block behind a removed line |

### Live (amber)

| Token | Light | Dark | Where |
|---|---|---|---|
| `--live` | `#9a4a00` | `#ffc266` | Amber text: the Data cell's word, the real-data confirm, the ring on Commit and Send |
| `--live-fill` | `#f59e0b` | same | The 3 px real-data frame and the Data cell's fill |
| `--live-wash` | `#fff6e6` | `#2c2112` | The top block's wash on real data, and the confirm box |
| `--live-line` | `#f0c36b` | `#7a5718` | The confirm box's edge |
| `--live-well` | `#fde7bf` | `#3d2e15` | The "needs a rebuild" mark's fill |
| `--live-well-ink` | `#5a2f00` | `#ffe0a8` | The "needs a rebuild" mark's text |

### Hairlines

| Token | Light | Dark | Where |
|---|---|---|---|
| `--hairline` | `rgba(24, 24, 27, .09)` | `rgba(255, 255, 255, .07)` | A 1 px edge: buttons, pills, notices, the selected layer's inset ring |
| `--hairline-2` | `rgba(24, 24, 27, .16)` | `rgba(255, 255, 255, .13)` | A strong edge: marks, dashed outside-file tiles, the breadcrumb ›, the scrollbar thumb |

### Elevation

| Token | Light | Dark | Where |
|---|---|---|---|
| `--float` | `0 0 0 1px rgba(24, 24, 27, .06), 0 1px 2px -1px rgba(24, 24, 27, .08), 0 8px 24px rgba(24, 24, 27, .08)` | `0 0 0 1px rgba(255, 255, 255, .08), 0 12px 28px rgba(0, 0, 0, .5)` | Menus, popovers and the toast (a 1 px ring and a soft drop) |
| `--float-sm` | `0 1px 2px rgba(24, 24, 27, .08)` | `0 0 0 1px rgba(255, 255, 255, .06)` | The filled primary button and the selected tab |
| `--float-card` | `var(--float)` | `0 0 0 0 transparent` | A card on the ground: the pane, the drawer, the dock's card. Light only |
| `--sheet` | `0 -1px 0 rgba(24, 24, 27, .06), 0 -10px 28px rgba(24, 24, 27, .10)` | `0 -1px 0 rgba(255, 255, 255, .08), 0 -12px 32px rgba(0, 0, 0, .55)` | The dock cast up over the content: a top edge and a shadow |

### Shapes

| Token | Light | Dark | Where |
|---|---|---|---|
| `--r-s` | `6px` | same | Buttons, tab segments, icon buttons, the row ⋯ trigger |
| `--r` | `8px` | same | Inputs, chips, menus, notices, the tab track, the inset panel |
| `--r-l` | `14px` | same | Tiles, the drawer, Before/After shots, the request field, the commit pill |
| `--r-xl` | `20px` | same | The pane (a card) and the dock's top corners |

### Type

| Token | Light | Dark | Where |
|---|---|---|---|
| `--sans` | `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif` | same | The system face, for everything but code |
| `--mono` | `ui-monospace, "SF Mono", Menlo, monospace` | same | Code: values, paths, token names, counts |

### Motion

| Token | Light | Dark | Where |
|---|---|---|---|
| `--ease` | `cubic-bezier(.23, 1, .32, 1)` | same | The one curve, a strong ease-out |
| `--t` | `160ms var(--ease)` | same | The state change: 160 ms on the curve |

### Local

| Token | Light | Dark | Where |
|---|---|---|---|
| `--tm` | `6px` | `4px` at 380 pt and under | The Component tile's side margin: 6 px, 4 px at 380 pt and under (declared on #compTile, not on :root) |
