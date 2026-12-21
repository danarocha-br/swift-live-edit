# Swift Live Edit

Editing a running SwiftUI app by pointing at it: a selected view's values are changed in an inspector panel and land as small changes in the app's own Swift source.

## Language

**Selection**:
The one view in the running app that the panel is inspecting, chosen by ⌥-click, ⌥↑/⌥↓ or the layers tree.
_Avoid_: target, element (when the chosen view is meant)

**Element kind**:
What sort of view a selection is (text, image, stack, shape, control, component), which decides the properties it can have.
_Avoid_: view type, layer type

**Property set**:
The properties the panel offers for an element kind, whether or not the selection's source sets them yet.
_Avoid_: tools, fields, control set

**Row**:
One property of the selection as shown in the panel, with its value and the control to change it, or the reason it can't be changed.
_Avoid_: field, control

**Value origin**:
The place in the source that actually decides a property's value for the selection: the selection's own line, a style, a component, a metrics constant, an inherited environment value, or nowhere (the system default).
_Avoid_: source (alone), definition

**Origin edit**:
A change written at a value origin other than the selection's own line, such as a style, a component body or a metrics constant. It changes every view that shares that origin.
_Avoid_: shared edit, global edit

**Override**:
A value written on the selection that wins over one it inherits from above, leaving the place that set the inherited value unchanged.
_Avoid_: local copy, shadow

**Custom modifier**:
The app's own function, used like a modifier, that wraps the view it's applied to and adds modifiers to it. It is not a view of its own: a selection never lands inside one, and its effect shows as rows of the view it's applied to.
_Avoid_: shared helper, helper

**Font modifier**:
A custom modifier that styles text (a large app's `typeStyle`), treated as the font: its size, weight, role and line height are the Text rows.
_Avoid_: text style helper, type helper

**Token**:
A named value from the app's design system (spacing, radius, font size, weight, colour) offered in place of a raw number.
_Avoid_: variable, constant

**Hardcoded value**:
A raw number or colour where a token of the same family could stand.
_Avoid_: literal (when the design-system judgement is meant)

**Card**:
A surface that floats on the panel's ground: the pane, the Layers pane, the drawer under the status row, and the dock. Cards are the only things in the panel that cast a shadow (in light).
_Avoid_: panel (alone), box, section

**Tile**:
A surface inside a card: a value row, a folding tile, the selection chip, a file in Changes. Tiles are flat and are told apart by tone and air, never by a line between them.
_Avoid_: block, group, cell (the status row's cells are something else)

**Folding tile**:
A tile whose head is a button that opens and closes its body: Details, the Component tile, a file in Changes, More, Not editable here, the Write log.
_Avoid_: accordion, disclosure, collapsible

**Hero**:
The top tile of Inspect or Changes that says what the tab is about: on Inspect, the selection chip with its kind glyph, name and ⌥↑, ⌥↓, Details; on Changes, "This session" with its counts and Undo.
_Avoid_: header, banner

**In the app picture**:
The picture in the In the app tile under the selection: the selected view's part of the app's window, with the view ringed, and the view's size and position in points above it. Off by default since 0.11.0; an app's `"pictures"` setting turns it on. It is not a Before/After shot, which belongs to an edit and shows on Changes.
_Avoid_: screenshot, preview, thumbnail

**Dock**:
The sheet fixed to the bottom of the panel: the turn line, the request field and Send, the Commit pill on Changes, and the commit sheet.
_Avoid_: footer, toolbar, composer

**Step**:
One change listed in Changes: a panel edit, a hand save, or a Claude turn's batch. Its number starts at 1 on each `/swift-live-edit:run`; its id is never reused. A step put back to its file's earlier text clears from Changes.
_Avoid_: edit (when the listed change is meant), entry

**Earlier run**:
The steps from before the last `/swift-live-edit:run` that Done hasn't committed yet. Changes shows them as one line per file, "From an earlier run: +a −r", above this run's steps.
_Avoid_: previous session, old steps

**Onboarding**:
Looking at an app Swift Live Edit hasn't run before and proposing its `live-edit.json`, or saying why the app can't be used. It also proposes the repair when an entry no longer matches the app. The user sees the proposal and agrees before it's written.
_Avoid_: setup (that is the build and launch on every run), app setup, init, install
