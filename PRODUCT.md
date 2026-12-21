# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

A designer-developer polishing their own macOS SwiftUI app (the user first, and people like the user). The app window and the
Swift Live Edit inspector panel sit side by side: they ⌥-click a view in the real window, nudge its values by hand, watch the
app change, and hand bigger changes to Claude. They read Swift and design-system names, but the panel should not make
them think in code to do the common things.

## Product Purpose

Swift Live Edit is a Claude Code plugin that turns a running Debug copy of a SwiftUI app into something you can edit by
pointing at it. A value changed in the panel reloads through InjectionNext and is written into the right Swift file as a
one-line change. Success is a session where select → nudge → see it land takes seconds, and the session ends in one
reviewed commit.

## Positioning

The edit is the code. Every change is a real, small change in the app's own Swift source, constrained by the app's own
design system, made on a private copy of the app's data, and reviewable and undoable before anything is committed.

## Operating Context

- The panel is a web page served by the plugin's local helper and opened in the Claude desktop app's Browser pane, usually
  300–450 px wide, in light or dark appearance. It is also usable in a full browser window and should use the room well
  there (for example Layers beside Inspect).
- It sits next to the app's own window and a Claude Code session; requests from the panel go to that session.
- Trial apps: a large app and Maccy.

## Capabilities and Constraints

- Selection by ⌥-click in the app, ⌥↑/⌥↓ to walk parents and children, and a layers tree.
- Value rows per selected view: tokens (same family only), free numbers (typed or dragged), fonts, frames, metrics,
  ternary branches (marked on screen / not on screen), arithmetic leaves, literal and interpolated text. Anything else is
  read-only with its reason. Components show where they are defined and how many places use them; "Only this use…"
  makes a value a parameter of its own.
- Requests to Claude: free text, or prepared drafts ("Change this token…", "+ Add", "Only this use…", "New colour…")
  that are never sent before Send. A Terminal `claude` takes them with the next message or by copy.
- Data: copy mode by default; real data only after a confirm and a safety copy; container apps can't use real data.
- Review, Undo (last step, including a whole Claude turn) and Done (commit exactly the ticked files on the current
  branch; never pushed).
- Rebuild and Refresh copy are blocked while a Claude turn is open.
- Every page string is reviewed by the maintainer; the approved text is kept with the page strings, and
  `tests/helper/test_strings.py` guards draft marks. The 2026-11 redesign may change strings, through the same review.
- The page is plain HTML/CSS/JS (`plugins/live-edit/page/`), talks to the helper only through JSON POSTs to `/api/*`, and
  takes images only as `blob:` URLs.

## Brand Commitments

- The inspector panel takes the category standard on purpose: a design-tool inspector, executed at the craft level of
  Linear and Raycast (neutral greys, precise spacing, one accent, keyboard-first, equally good light and dark), with the
  softness of the Dia browser (rounder shapes, a floating composer, gently tinted surfaces, calm motion). Chosen by the user
  over a rolled direction on 26 Nov 2026; conventions are embraced without quirks.

## Product Principles

1. **The source of truth is code.** Every edit is a real, small change in the Swift file, and the panel shows the file and
   line it landed at.
2. **Design system first.** Tokens before raw numbers; the panel never converts a value by itself.
3. **Data safety is always visible.** It is always clear whether the app runs on a copy or on real data, and real data
   feels different everywhere.
4. **You stay in control.** Nothing leaves before Send; nothing is committed or pushed without you; every step can be
   undone before commit.

## Accessibility & Inclusion

Keyboard use throughout (the layers tree included), status changes announced to assistive tech, WCAG AA contrast in
both appearances, and text no smaller than 11 px.
