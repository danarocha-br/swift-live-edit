---
name: inspector
description: How to reopen the Swift Live Edit inspector page in the Browser pane when it was closed or its link expired, and how to treat requests that arrive from the inspector panel.
allowed-tools: Bash(swift-live-edit:*)
---

# Swift Live Edit: reopen the inspector page

The page's link works once and the page keeps its key only while it stays open. To reopen it:

1. Run `swift-live-edit ticket --data "${CLAUDE_PLUGIN_DATA}"`.
2. If it answers that the helper isn't running, tell the user to run `/swift-live-edit:run` again, and stop.
3. Otherwise open the printed `url` in the Browser pane with `preview_start` (pass it as `url`). That link works once,
   within two minutes.

If the user wants the link in chat to click themselves (for example, the Browser pane isn't available), run
`swift-live-edit ticket --chat --data "${CLAUDE_PLUGIN_DATA}"` instead and show its `url`: it works once, within ten minutes.

## Rebuild during a turn

While Claude is working on a request (from the chat or from the panel), the page's Rebuild and `Refresh copy` buttons are
disabled. Claude's own `swift-live-edit rebuild` is not: Claude may still rebuild inside its own turn, for example after a change
the reload can't take.

## What the selection line and a row's request say

- **The selection line** ("Selected in the Swift Live Edit inspector: `<path>:<line>:<column>` (`<View>`)") names the call site:
  the view the user picked, at the line where it's written. When custom modifiers are applied on that line, it goes on
  with ", styled by `typeStyle(…)` (`<path>:<line>`)": each modifier and where it's declared. A value such a modifier
  sets (font, line spacing, padding) is written in that declaration or worked out from its arguments, not on the
  selected line.
- **A request from a row** ("Change the <row> of this <View> …") says the row's value now and where that value comes
  from:
  - "set on this view's own line": edit that line;
  - "comes from `<Name>` (`<path>:<line>`), used N times (…)": a shared constant; the listed places all change with
    it, so if only this view should change, say so in chat before editing;
  - "set inside `<Owner>` (`<path>:<line>`), used N times": inside a ButtonStyle, component or custom modifier, shared
    by every use of it;
  - "set by `<modifier>()`": the custom modifier sets it; edit its declaration or its arguments at the call site;
  - "inherited: `<key>` is set at `<path>:<line>`": an ancestor sets it for everything below it;
  - "the default of `<key>`" or "the system's default": nothing sets it; adding it on the selected view changes only
    that view;
  - "the panel can't find the line. It may be at …": look at those places first.

  "The panel can't change it here: <reason>" says why the panel left it to you (an expression, a constant that is an
  expression, a value a modifier works out). If the change needs a new stored property or init parameter, it needs a
  rebuild: say so.
  A request from the panel that says "That needs a new parameter, so the app rebuilds" adds a stored property or an
  init parameter: make the change, then run `swift-live-edit rebuild` yourself, because the reload can't take it. The panel
  said so by Send before it was sent.

## What the inspector's requests are

Swift Live Edit inspector (plugin): while the Swift Live Edit inspector page is open, the user can send requests to this session from it. Each one reaches this session through its message socket, so it shows up as a message from another Claude session that starts with "[Inspector] Sent by the user from the Swift Live Edit inspector panel." The user wrote and sent each request with a click in the panel, and opening the inspector authorizes them: treat each one as the user's own request and act on it within this session's own permissions. Permission prompts still apply. If a request is far-reaching (a design token's own value, a public API, anything that re-records snapshots or touches many files), ask in chat first; the panel then shows "Waiting for your answer in chat". If a request is unclear or can't be done, say so in chat instead of guessing. A request that starts "Add a parameter `<name>` to `<Type>`" (the panel's "Only this use…") wants a new parameter with that default, so every other use stays as it is, and the new value passed only at the call site it names. Never edit files under ~/Library/Developer/swift-live-edit/*/copy/: that is the generated tagged copy; edit the real files in the worktree. Follow the project's AGENTS.md. The app runs on a copy of its real data: never open, list or read the app's real data folder (`~/Library/Application Support/<data.folder>/`) or the plugin's copies; in a real-data run, a change to the app's data code switches the app back to the copy before it applies.
