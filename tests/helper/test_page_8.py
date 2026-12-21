"""Slice 8 steps 3 and 4: cards, tiles and the folding tile; the Inspect hero, kind glyphs and the Details and Component
tiles. Read in `index.html`, `page.js` and `page.css`; the kind rule is run in node against `kinds.kind_of`."""

import json
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

PAGE = Path(__file__).resolve().parents[2] / "plugins/live-edit/page"
HTML = (PAGE / "index.html").read_text()
JS = (PAGE / "page.js").read_text()
CSS = (PAGE / "page.css").read_text()


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []  # (tag, attrs, parent id chain)
        self.stack = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a, [s[1].get("id") for s in self.stack]))
        if tag not in ("svg", "path", "input", "br", "img", "meta", "link"):
            self.stack.append((tag, a))

    def handle_endtag(self, tag):
        if tag not in [s[0] for s in self.stack]:
            return
        while self.stack:
            if self.stack.pop()[0] == tag:
                break


def tags():
    p = Tags()
    p.feed(HTML)
    return p.tags


def by_id(i):
    return next((t, a, up) for t, a, up in tags() if a.get("id") == i)


def rule(selector: str) -> str:
    m = re.search(r"(?m)^" + re.escape(selector) + r" \{([^}]*)\}", CSS)
    assert m, selector
    return m.group(1)


class FoldingTile(unittest.TestCase):
    """K1: a header button with aria-expanded and aria-controls; the body it names is hidden when folded."""

    def test_details_is_a_tile_with_a_button_header(self):
        tag, a, _ = by_id("selMore")
        self.assertEqual(tag, "section")
        self.assertIn("tile", a["class"].split())
        self.assertIn("fold", a["class"].split())
        head_tag, head, up = by_id("selMoreHead")
        self.assertEqual(head_tag, "button")
        self.assertEqual(head.get("type"), "button")
        self.assertEqual(up[-1], "selMore")
        self.assertIn("fold-head", head["class"].split())

    def test_aria_expanded_starts_folded_and_aria_controls_names_the_body(self):
        _, head, _ = by_id("selMoreHead")
        self.assertEqual(head.get("aria-expanded"), "false")
        body_id = head.get("aria-controls")
        self.assertEqual(body_id, "selMoreBody")
        tag, body, up = by_id(body_id)
        self.assertIn("hidden", body)  # folded: the body is hidden, not only collapsed visually
        self.assertIn("fold-body", body["class"].split())
        self.assertEqual(up[-1], "selMore")

    def test_header_holds_chevron_title_and_summary(self):
        start = HTML.index('id="selMoreHead"')
        head = HTML[start:HTML.index("</button>", start)]
        self.assertRegex(head, r'<svg class="ico disc"[^>]*aria-hidden="true"')
        self.assertIn('<span class="fold-title">Details</span>', head)
        self.assertRegex(head, r'<span [^>]*class="fold-sum"[^>]*></span>')

    def test_details_content_moved_into_the_body(self):
        for i in ("selGrid", "values"):  # the walk count moved to the folding line in step 4 (#21 §5)
            self.assertIn("selMoreBody", by_id(i)[2], i)
        self.assertNotIn('<details id="selMore"', HTML)

    def test_every_fold_head_names_a_body(self):
        heads = [a for t, a, _ in tags() if "fold-head" in (a.get("class") or "").split()]
        self.assertTrue(heads)
        ids = {a.get("id") for _, a, _ in tags()}
        for h in heads:
            self.assertIn(h.get("aria-expanded"), ("true", "false"))
            self.assertIn(h.get("aria-controls"), ids)


class FoldState(unittest.TestCase):
    def body(self, name):
        start = JS.index(f"function {name}(")
        return JS[start:JS.index("\n}\n", start)]

    def test_set_fold_keeps_aria_and_hidden_together(self):
        f = self.body("setFold")
        self.assertIn("setAttribute('aria-expanded', open ? 'true' : 'false')", f)
        self.assertIn(".hidden = !open", f)

    def test_state_is_kept_per_tile_in_session_storage(self):
        self.assertIn("sessionStorage.getItem('liveEditFolds')", JS)
        f = self.body("bindFold")
        self.assertIn("folds[key] = open", f)
        self.assertIn("sessionStorage.setItem('liveEditFolds', JSON.stringify(folds))", f)
        self.assertIn("key in folds ? !!folds[key] : !!openByDefault", f)
        self.assertIn("bindFold($('selMore'), 'details', false);", JS)

    def test_a_new_selection_does_not_reset_it(self):
        start = JS.index("function render() {")
        render = JS[start:JS.index("\n}\n", start)]
        self.assertNotIn("setFold", render)
        self.assertNotIn("aria-expanded", render)


class CardsAndTiles(unittest.TestCase):
    def test_the_ground_fills_the_page(self):
        self.assertIn("background: var(--ground)", rule("body"))
        self.assertIn("background: var(--ground)", rule(".top"))
        self.assertNotIn("border", rule(".top"))

    def test_each_tab_is_a_card(self):
        r = rule(".pane")
        for want in ("border-radius: var(--r-xl)", "background: var(--canvas)", "box-shadow: var(--float-card)"):
            self.assertIn(want, r)

    def test_float_is_for_light_cards_only(self):
        self.assertIn("--float-card: var(--float);", CSS)
        dark = CSS[CSS.index("@media (prefers-color-scheme: dark)"):]
        self.assertRegex(dark[:dark.index("\n}\n")], r"--float-card: 0 0 0 0 transparent;")

    def test_each_row_is_a_card(self):
        # Step 11 (the user's gate: frames 11 and 18 replace 33 and 34): each row is its own tile, 4 px apart, under a small label.
        self.assertIn("gap: 4px", rule(".fgroup"))
        r = rule(".fgroup > .field, .propsmore .field")
        self.assertIn("background: var(--tile)", r)
        self.assertIn("border-radius: 12px", r)
        self.assertIn("font-size: 11px", rule(".glabel"))

    def test_tabs_are_a_segmented_track_on_well(self):
        self.assertIn("background: var(--well)", rule(".tabs"))
        self.assertIn("background: var(--canvas)", rule('.tab[aria-selected="true"]'))
        self.assertNotIn('.tab[aria-selected="true"]::after', CSS)

    def test_no_dividers_between_the_head_and_the_rows(self):
        for sel in (".selhead", ".composer"):
            self.assertNotIn("border", rule(sel))
        self.assertNotIn("border-bottom", rule(".scopebox"))

    def test_the_wide_grid_is_unchanged(self):
        wide = CSS[CSS.index("@media (min-width: 760px) {"):]
        wide = wide[:wide.index("\n}\n")]
        self.assertIn("grid-template-columns: minmax(220px, 280px) minmax(0, 1fr)", wide)
        self.assertIn(".work > .layers-pane { grid-column: 1; grid-row: 2 / span 2;", wide)
        self.assertIn(".composer > * { max-width: 780px; }", wide)


# ------------------------------------------------------------------------------------------------ step 4 (#21)

def js_function(name: str) -> str:
    """A top-level `function name(...) { ... }` from page.js, by its closing brace at the start of a line."""
    start = JS.index(f"function {name}(")
    return JS[start:JS.index("\n}\n", start) + 2]


class Hero(unittest.TestCase):
    """Frame 33's hero, top to bottom: H7's warning, the eyebrow, the glyph and name, the breadcrumb with ⌥↑/⌥↓, the file line."""

    def test_order_inside_the_hero(self):
        inside = [a.get("id") for t, a, up in tags() if up and up[-1] == "selection"]
        want = ["otherWin", "eyebrow", "detail", None, "selFile"]  # None: the breadcrumb's row
        self.assertEqual(inside, want)
        row = [a.get("id") or a.get("class") for t, a, up in tags() if up and up[-2:] == ["selection", None]]
        self.assertEqual(row, ["crumbs", "acts"])  # step 11: ⌥↑, ⌥↓ and Details, placed by the grid at the chip's right
        self.assertIn('grid-template-areas: "warn warn" "name acts" "crumbs crumbs" "file file";', rule(".hero"))

    def test_the_eyebrow_is_hidden_with_nothing_selected(self):
        _, a, _ = by_id("eyebrow")
        self.assertIn("hidden", a)
        self.assertIn("$('eyebrow').hidden = !sel;", JS)

    def test_h7_sits_above_the_eyebrow_in_bad(self):
        _, a, _ = by_id("otherWin")
        self.assertIn("bad", a["class"].split())
        self.assertIn("$('otherWin').textContent = s.otherWindow || '';", JS)

    def test_the_name_is_a_chip_and_wraps(self):
        # Step 11 (frame 11): the name sits in a 13 px chip with its glyph box; it wraps and never truncates.
        r = rule(".vhead")
        self.assertIn("font-size: 13px", r)
        self.assertIn("background: var(--tile)", r)
        self.assertIn("overflow-wrap: anywhere", r)
        self.assertNotIn("ellipsis", r)
        self.assertNotIn("nowrap", r)

    def test_the_breadcrumb_separator_is_hidden_from_names(self):
        self.assertIn('content: "›" / "";', CSS)

    def test_no_selection_is_the_sentence_at_body_size(self):
        self.assertIn("font-size: 13px", rule(".selname.empty-sel"))

    def test_the_file_line_is_a_button_that_opens_xcode(self):
        tag, a, _ = by_id("selFile")
        self.assertEqual((tag, a.get("type")), ("button", "button"))
        self.assertIn("api('/api/open-in-xcode', { path: sel.path, line: sel.line })", JS)
        self.assertIn("$('selFile').title = `Open in Xcode at line ${sel.line}`;", JS)
        self.assertIn("if (r && !r.ok) addLine(r.error, 'bad');", JS)  # no Xcode: the usual result line


class Glyphs(unittest.TestCase):
    def test_kinds_are_asked_once(self):
        self.assertIn("api('/api/state', KINDS ? {} : { kinds: true })", JS)

    def test_every_kind_has_a_glyph(self):
        from tests.helper import support  # noqa: F401  helper on sys.path
        from helper import kinds
        for k in [*kinds.KINDS, "hstack"]:
            self.assertIn(f"'k-{k}':", JS, k)

    def test_glyphs_are_decorative(self):
        f = js_function("kindGlyph")
        self.assertIn("icon(", f)  # icon() sets aria-hidden="true"
        self.assertIn("s.setAttribute('aria-hidden', 'true')", js_function("icon"))

    def test_on_the_hero_and_every_layer_row(self):
        self.assertIn("const g = kindGlyph(kindOf(row.name), row.name);", js_function("loadLayers"))
        self.assertIn("kindGlyph(heroKind.key === sel.key ? heroKind.kind : kindOf(sel.name), sel.name)", js_function("render"))
        self.assertIn("if (P && P.kind) setHeroKind(sel, P.kind);", js_function("loadFields"))  # /api/props' kind

    def test_the_js_rule_is_kind_of(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        from tests.helper import support  # noqa: F401
        from helper import kinds
        lists = kinds.name_lists()
        names = sorted({n for v in lists.values() for n in v})
        names += ["InboxCard", "HabitRow", "spacer", "body", "", "Text<String>", "Button(action:)", " Image ", "_Private",
                  "Écran", "ForEach<Data, ID, Content>", "Lazy", "lowercase", "ZStack", "LazyHGrid"]
        src = js_function("kindOf")
        prog = f"let KINDS = {json.dumps(lists)};\n{src}\nconsole.log(JSON.stringify({json.dumps(names)}.map(kindOf)));"
        out = subprocess.run([node, "-e", prog], capture_output=True, text=True, check=True).stdout
        self.assertEqual(dict(zip(names, json.loads(out))), {n: kinds.kind_of(n) for n in names})

    def test_the_helper_sends_the_lists_kind_of_reads(self):
        from tests.helper import support  # noqa: F401
        from helper import kinds
        lists = kinds.name_lists()
        self.assertEqual(set(lists["text"]), kinds.TEXT_NAMES)
        self.assertEqual(set(lists["other"]), kinds.SWIFTUI_OTHER)
        self.assertEqual(set(lists["control"]), kinds.CONTROL_NAMES)


class DetailsAndComponent(unittest.TestCase):
    def test_details_folds_closed_with_the_walk_count_on_its_line(self):
        self.assertIn("bindFold($('selMore'), 'details', false);", JS)
        _, a, up = by_id("walkCount")
        self.assertIn("fold-sum", a["class"].split())
        self.assertEqual(up[-1], "selMoreHead")

    def test_details_drops_rectangle_in_8b(self):  # rule 51 ends at step 17: the In the app tile's size line carries them
        self.assertNotIn("'Rectangle'", JS)
        self.assertIn("const rows = [['Code', sel.excerpt || '']];", JS)

    def test_details_opens_from_the_header_button(self):
        # Step 11 (frame 11): Details is the header's panel button; the tile shows only while open.
        _, a, _ = by_id("detailsBtn")
        self.assertEqual(a.get("aria-label"), "Details")
        self.assertEqual(a.get("aria-controls"), "selMoreBody")
        self.assertIn("$('detailsBtn').addEventListener('click', () => $('selMoreHead').click());", JS)
        self.assertIn("if (tile.id === 'selMore') $('detailsBtn').setAttribute('aria-expanded', open ? 'true' : 'false');", JS)
        self.assertIn("display: none", rule("#selMore:not(.open)"))

    def test_component_is_a_folding_tile_closed_by_default(self):
        f = js_function("loadFields")
        self.assertIn("bindFold(tile, 'component', false);", f)
        self.assertIn("head.setAttribute('aria-controls', 'compBody');", f)
        self.assertIn("scope.id = 'compBody'; scope.hidden = true;", f)

    def test_its_folding_line_pins_open_or_closed(self):  # H6
        self.assertIn("display: contents", rule("#compTile"))
        head = rule("#compTile > .fold-head")
        self.assertIn("position: sticky; top: 0;", head)

    def test_its_line_reads_name_places_and_screen(self):
        f = js_function("placesLine")
        self.assertIn("in code", f)
        self.assertIn("on screen", f)
        self.assertIn("parts.join(' · ')", f)
        self.assertIn("`${comp} component`", js_function("loadFields"))
        # The trial's request #8: the rows name no component, so the type /api/places counted names the tile.
        self.assertIn("`${r.type} component`", js_function("loadPlaces"))


class RowsInTiles(unittest.TestCase):
    """Step 5 (#18, rule 47): slice 7's rows change look only. Their words and what they do are checked by the slice 7
    tests and against rows-0.9.4.json and strings-0.9.4.txt; these read the new look and the menu's keys."""

    def test_the_row_grid_is_84_flexible_28(self):
        self.assertIn("grid-template-columns: 84px minmax(0, 1fr) 28px;", rule(".field"))
        self.assertNotRegex(CSS, r"grid-template-columns: 128px")  # the wide 128 px label column goes
        self.assertIn("background: var(--tile)", rule(".fgroup > .field, .propsmore .field"))

    def test_unset_values_are_italic_graphite_in_their_field(self):
        u = rule(".field.unset input")
        self.assertIn("font-style: italic", u)
        self.assertIn("color: var(--graphite)", u)

    def test_origin_code_is_ink_2_without_a_chip(self):
        self.assertIn("color: var(--ink-2)", rule(".field .origin code, .field .sub code, .field > .hint code"))

    def test_the_menu_numbers_its_shown_items_1_to_6(self):
        f = js_function("rowMenu")
        self.assertIn("items.slice(0, 6).forEach((b, i) => { b.dataset.key = String(i + 1); b.setAttribute('aria-keyshortcuts', String(i + 1)); });", f)
        self.assertIn("box.addEventListener('toggle', () => { if (box.open) number(); });", f)
        self.assertIn("content: attr(data-key) / \"\";", rule(".rowmenu .menu button[data-key]::after"))  # shown, not read

    def test_bare_digits_arrows_and_escape_but_no_command_key(self):
        f = js_function("rowMenu")
        self.assertIn("if (!box.open || ev.metaKey || ev.ctrlKey || ev.altKey) return;", f)
        self.assertIn("if (/^[1-6]$/.test(ev.key)) {", f)
        self.assertIn("if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); box.open = false; sum.focus(); return; }", f)
        self.assertIn("ev.key === 'ArrowDown' || ev.key === 'ArrowUp'", f)

    def test_menu_words_stay_whole(self):
        # "Only this use… (needs a rebuild)" is set quieter after the words; the text the item reads is unchanged.
        f = js_function("rowMenu")
        self.assertIn("const m = /^(.*\\S)( \\([^()]*\\))$/.exec(text);", f)
        self.assertIn("if (m) words.append(m[1], el('span', 'aside', m[2])); else words.textContent = text;", f)

    def test_more_and_not_editable_are_folding_tiles(self):
        load = js_function("loadFields")
        self.assertIn("foldTile('propsmore', 'moreBody', fmt(P.ui.more, { n: hidden.length }))", load)
        self.assertIn("bindFold(t.tile, 'more', false)", load)
        self.assertIn("bindFold(tile, 'noedit', false)", js_function("noEditTile"))
        self.assertIn("`Not editable here (${body.querySelectorAll(':scope > .field, :scope > .exprcard > .field').length})`", js_function("noEditTile"))
        self.assertIn("background: transparent", rule(".propsmore, .noedit"))  # step 11 (frame 11): plain rows on the card
        f = js_function("foldTile")
        self.assertIn("head.setAttribute('aria-expanded', 'false'); head.setAttribute('aria-controls', id);", f)

    def test_ask_claude_is_a_quiet_text_button_and_the_add_menu_goes(self):
        self.assertIn("if (ui) F.appendChild(askButton(sel, ui));", js_function("loadFields"))
        self.assertIn("color: var(--select)", rule(".askbox > .quiet"))
        self.assertIn("background: transparent", rule(".askbox > .quiet"))
        for gone in ("function addMenu(", "ADD_ITEMS", ".addmenu", "details.folded {"):
            self.assertNotIn(gone, JS + CSS)

    def test_the_other_place_is_an_inset_panel(self):
        a = rule(".field > .alt")
        self.assertIn("grid-column: 2 / 4", a)
        self.assertIn("background: var(--well)", a)
        self.assertIn("border-color: var(--select)", rule(".alt > .field input, .alt > .field input:hover"))

    def test_the_slow_answer_draws_the_line_then_quiet_bars(self):
        load = js_function("loadFields")
        self.assertIn("let P = await Promise.race([propsP, new Promise(res => setTimeout(() => res(WAITING), 0))]), keep = null;", load)
        self.assertIn("drawWaiting(sel, F, r);", load)
        self.assertIn("keep = focusOf(F);", load)
        self.assertIn("if (keep) restoreFocus(F, keep);", load)
        w = js_function("drawWaiting")
        self.assertIn("g.setAttribute('aria-busy', 'true');", w)
        b = js_function("barRow")
        self.assertIn("b.setAttribute('aria-hidden', 'true');", b)
        self.assertNotIn("textContent", b)  # no words
        for sel in (".field.bar > .lbar", ".field.bar > .vbar"):
            self.assertNotIn("animation", rule(sel))  # never animated
            self.assertIn("background: var(--well)", rule(sel))

    def test_the_4s_fallback_and_the_late_redraw_are_slice_7s(self):
        f = js_function("propsFor")
        self.assertIn("setTimeout(() => { late = true; res(null); }, 4000)", f)
        self.assertIn("F.contains(document.activeElement)", f)  # a late answer never redraws under the cursor


class ChangesTab(unittest.TestCase):
    """Slice 8 step 6 (#22): the hero, the Before/After pairs newest first and folded from three screens, a folding tile per
    file, edit lines as parts with a named author icon, the outside files in dashed tiles, the Write log as a folding tile."""

    def test_the_hero_has_the_eyebrow_title_counts_and_undo(self):
        t, a, _ = by_id("changesHero")
        self.assertIn("hero", a["class"].split())
        for i in ("changesTitle", "changesCounts", "stepCount", "addCount", "delCount", "reviewEmpty", "undoWhy", "undoBtn"):
            by_id(i)
        self.assertIn('<p class="eyebrow">This session</p>', HTML)
        self.assertIn("<span>Undo last step</span>", HTML)
        h = js_function("drawHero")
        self.assertIn("plural2(files.length, 'file changed', 'files changed')", h)
        self.assertIn("plural2(steps.size, 'step', 'steps')", h)
        self.assertIn("l.by !== 'outside' && l.step != null", h)  # steps are the session's own, never the outside line
        self.assertIn("$('changesTitle').hidden = !any; $('changesCounts').hidden = !any;", h)  # empty: eyebrow and sentence
        self.assertIn("color: var(--diff-add)", rule(".ccounts .add"))
        self.assertIn("color: var(--diff-del)", rule(".ccounts .del"))
        self.assertIn("drawHero(files);", js_function("drawReview"))

    def test_the_old_changes_head_and_details_are_gone(self):
        for gone in ('class="changes-head"', '<details id="activity"', 'id="reviewEmpty" class="empty"'):
            self.assertNotIn(gone, HTML)

    def test_pairs_are_newest_first_and_fold_from_three_screens(self):
        d = js_function("drawScreens")
        self.assertIn("const list = screensNewestFirst(r.screens || []);", d)
        n = js_function("screensNewestFirst")  # by the image's running number, not the helper's list order (trial finding)
        self.assertIn("(s.after && s.after.name) || (s.before && s.before.name)", n)
        self.assertIn("match(/^\\d+/)", n)
        self.assertIn("seq(b[0]) - seq(a[0]) || b[1] - a[1]", n)
        self.assertIn("if (list.length >= 3) {", d)
        self.assertIn("foldTile('morescreens', 'moreScreensBody', `${list.length - 1} more screens`)", d)
        self.assertIn("bindFold(t.tile, 'screens', false);", d)

    def test_a_pair_has_captions_no_image_notice_and_the_type_line(self):
        p = js_function("drawPair")
        for part in ("'figcaption'", "'noimg', 'No image'", "'pnote'", "'pline'", "'ptype'", "'pothers'", "o.state === 'ready' ? '' : ' pending'"):
            self.assertIn(part, p)
        self.assertIn("flex-wrap: wrap", rule(".pline"))  # wraps at 301
        self.assertIn("grid-template-columns: minmax(0, 1fr) minmax(0, 1fr)", rule(".pair"))
        self.assertIn("color: var(--graphite)", rule(".pline.pending .ptype, .pline.pending .pothers"))

    def test_a_session_file_is_a_folding_tile_open_by_default(self):
        f = js_function("fileRow")
        self.assertIn("'tile rfile' + (withLines ? ' fold' : ' outfile')", f)
        self.assertIn("head.setAttribute('aria-expanded', 'true'); head.setAttribute('aria-controls', id);", f)
        self.assertIn("bindFold(box, 'file:' + f.file, true);", f)
        self.assertIn("btn.setAttribute('aria-expanded'", f)  # Show diff says whether the diff is open
        self.assertIn("'fdir'", js_function("pathParts"))
        self.assertIn("font-weight: 700", rule(".fbase"))  # the file name in bold

    def test_edit_lines_are_parts_with_a_named_author_icon(self):
        e = js_function("editLine")
        self.assertIn("by === 'claude' ? 'Claude' : by === 'hand' ? 'You' : ''", e)
        self.assertIn("mark.setAttribute('role', 'img'); mark.setAttribute('aria-label', who); mark.title = who;", e)
        self.assertIn("icon(by === 'claude' ? 'by-claude' : 'by-hand')", e)
        self.assertIn("el('code', 'chip', l.from), el('span', 'arrow', '→'), el('code', 'chip to', l.to)", e)
        self.assertIn("el('span', 'rat', ':' + l.line)", e)
        self.assertIn("const n = l.n ?? l.step; const d = el('span', 'stepn', 'Δ' + n)", e)  # slice 9 step 6: this run's number
        self.assertIn("replace(/^`[^`]+`:? /, '')", e)  # the file:line said once, by the tile and :line
        for k in ("'by-hand':", "'by-claude':"):
            self.assertIn(k, JS)
        self.assertIn("background: var(--chip)", rule(".rparts .chip"))
        self.assertIn("color: var(--select)", rule(".rline .by.claude"))

    def test_outside_files_are_dashed_tiles_and_the_outside_line_has_no_icon(self):
        self.assertIn("border: 1px dashed var(--hairline-2)", rule(".outfile"))
        self.assertIn("if (by === 'outside' || by === 'earlier') { line.append(el('span', 'rtext', l.text)); return line; }",
                      js_function("editLine"))  # slice 9 step 6: an earlier run's folded line is drawn the same way
        self.assertIn("fileRow(f, false)", js_function("drawReview"))

    def test_the_write_log_is_a_closed_folding_tile(self):
        t, a, _ = by_id("activity")
        self.assertEqual(t, "section")
        self.assertIn("fold", a["class"].split())
        self.assertEqual(by_id("activityHead")[1].get("aria-expanded"), "false")
        self.assertEqual(by_id("activityHead")[1].get("aria-controls"), "landed")
        self.assertIn("bindFold($('activity'), 'writelog', false);", JS)
        self.assertIn("L.className = 'fold-body small log';", js_function("drawLanded"))  # redraws keep it foldable
        self.assertIn("L.className = 'fold-body muted small log';", js_function("drawLanded"))

    def test_a_change_link_opens_its_folded_file(self):
        s = js_function("showChange")
        self.assertIn("if (head && head.getAttribute('aria-expanded') === 'false') head.click();", s)


class ClaudeHunks(unittest.TestCase):
    """Slice 8 step 7 (#22 §5): a Claude change's own lines, − on --bad-wash and + on --ok-wash, as monospace code."""

    def test_a_line_with_a_hunk_draws_it_in_place_of_its_words(self):
        e = js_function("editLine")
        self.assertIn("} else if (l.hunk) parts.append(hunkBlock(l.hunk));", e)
        self.assertLess(e.index("l.from != null && l.to != null"), e.index("l.hunk"))  # a one-line change keeps its chips

    def test_the_blocks_their_marks_and_the_shared_indent(self):
        h = js_function("hunkBlock")
        self.assertIn("[['hdel', '−', h.removed || []], ['hadd', '+', h.added || []]]", h)
        self.assertIn("if (!lines.length) continue;", h)  # an insert has no − block, a delete no +
        self.assertIn("const lead = t => /^[ \\t]*/.exec(t)[0];", h)
        self.assertIn("t.startsWith(common) ? t.slice(common.length) : t", h)  # only the indent all lines share goes
        self.assertIn(".join('\\n')", h)

    def test_the_washes_and_the_code(self):
        self.assertIn("background: var(--diff-del-wash)", rule(".hunk > .hdel"))
        self.assertIn("background: var(--diff-add-wash)", rule(".hunk > .hadd"))
        self.assertIn("color: var(--bad)", rule(".hdel > .hmark"))
        self.assertIn("color: var(--ok)", rule(".hadd > .hmark"))
        self.assertIn("color: var(--diff-del)", rule(".hdel > .hcode"))
        self.assertIn("color: var(--diff-add)", rule(".hadd > .hcode"))
        self.assertIn("font: 11px/16px var(--mono)", rule(".hunk > div"))
        c = rule(".hcode")
        for part in ("white-space: pre-wrap", "word-break: break-all", "tab-size: 4", "min-width: 0"):
            self.assertIn(part, c)  # kept as written, and wrapped at 301 pt



# ------------------------------------------------------------------------------------------------ step 8 (#23)

class Dock(unittest.TestCase):
    """The dock: one card with slim lines, the Commit pill or frame 15's sheet on Changes, and a field that is one line
    until it's used."""

    def test_the_commit_area_lives_in_the_dock(self):
        for i in ("commitDock", "doneBtn", "doneBox", "doneLine", "doneCopy"):
            _, _, up = by_id(i)
            self.assertIn("askBox", up, i)
            self.assertNotIn("tabChanges", up, i)

    def test_the_field_has_only_its_text_box_and_the_round_send(self):
        _, a, _ = by_id("askText")
        self.assertEqual(a["rows"], "1")
        row = HTML[HTML.index('<div class="fieldrow">'):]
        row = row[:row.index("</div>")]
        self.assertEqual(re.findall(r"<(button|textarea|input)\b", row), ["textarea", "button"])
        self.assertNotIn("M8 3.5v9M3.5 8h9", row)  # no +
        _, s, _ = by_id("askSend")
        self.assertEqual((s["aria-label"], s["aria-keyshortcuts"]), ("Send", "Meta+Enter"))
        self.assertIn("send", s["class"].split())
        self.assertIn("border-radius: 50%", rule("button.send"))

    def test_slim_lines_come_before_the_field(self):
        order = [HTML.index(f'id="{i}"') for i in ("turnLine", "askState", "askCopy", "commitDock", "compose", "askSel")]
        self.assertEqual(order, sorted(order))
        for i in ("turnLine", "askState", "askCopy", "doneLine", "doneCopy"):
            self.assertIn("slim", by_id(i)[1]["class"].split(), i)

    def test_the_pill_and_sheet_show_on_changes_only(self):
        d = js_function("drawDock")
        self.assertIn("$('commitDock').hidden = !onChanges;", d)
        self.assertIn("$('doneBtn').hidden = !commitable || sheetOpen;", d)
        self.assertIn("$('compose').hidden = onChanges && sheetOpen;", d)  # the sheet takes the field's place
        self.assertIn("drawDock();\n}", js_function("showTab"))
        self.assertIn("button.pill { width: 100%; min-height: 44px; border-radius: var(--r-l);", CSS)

    def test_ticks_survive_a_trip_to_another_tab(self):
        # Changing tab only hides or shows the sheet; nothing but opening it again fills the rows.
        self.assertNotIn("doneFiles", js_function("showTab") + js_function("drawDock"))
        self.assertEqual(JS.count("$('doneFiles').textContent = ''") + JS.count("box = $('doneFiles'); box.textContent = ''"), 1)
        self.assertIn("const box = $('doneFiles'); box.textContent = '';", js_function("openDone"))

    def test_only_not_now_x_esc_or_a_commit_close_it(self):
        self.assertIn("$('doneClose').addEventListener('click', closeSheet);", JS)
        self.assertIn("$('doneX').addEventListener('click', closeSheet);", JS)
        self.assertIn("$('doneBox').addEventListener('keydown', ev => { if (ev.key === 'Escape')", JS)
        self.assertIn("sheetOpen = false; drawDock();", js_function("commitDone"))
        self.assertEqual(JS.count("sheetOpen = false;"), 2)  # closeSheet and a commit
        self.assertEqual(by_id("doneX")[1]["aria-label"], "Not now")  # no new words

    def test_the_sheet_follows_frame_15(self):
        self.assertIn('<div class="sheet-btns"><button id="doneClose" type="button">Not now</button><button id="doneCommit" class="primary"', HTML)
        o = js_function("openDone")
        self.assertIn("bt.replaceChildren('Commits on ', el('code', null, r.branch));  // final (round 7)", o)
        self.assertIn("'Claude writes the message, and nothing is pushed.';  // final (round 7)", o)
        self.assertIn("withPathBreaks(el('code', 'dname'), f.file)", o)
        self.assertIn("min-height: 44px; padding: 10px 14px; border-radius: 12px; background: var(--tile);", rule(".dfile"))
        self.assertIn("max-height: 45vh; overflow: auto;", rule(".dfiles"))

    def test_the_about_chip_has_the_glyph_and_no_details(self):
        a = js_function("drawAskSel")
        self.assertIn("kindGlyph(kindOf(lastSel.name), lastSel.name)", a)
        self.assertIn("withPathBreaks(text, `About: ${lastSel.name} at ${selWhere(lastSel)}`)", a)
        foot = HTML[HTML.index('<footer id="askBox"'):HTML.index("</footer>")]
        self.assertNotIn("Details", foot)
        self.assertIn("background: var(--chip)", rule(".gbox"))

    def test_the_field_grows_and_shrinks(self):
        self.assertIn(".compose:not(.open) > .about, .compose:not(.open) > .compose-foot { display: none; }", CSS)
        self.assertIn("$('compose').addEventListener('focusin', () => growField(true));", JS)
        self.assertIn("growField(!!$('askText').value.trim() || $('compose').contains(document.activeElement));", JS)
        self.assertIn("growField(!!t.value.trim() || document.activeElement === t);", JS)  # typing
        self.assertIn("document.addEventListener('focusin', ev => { if (!$('compose').contains(ev.target)) syncField(); });", JS)
        self.assertIn("t.focus();", js_function("prepare"))  # a row's prepared request grows it through focus
        self.assertIn("syncField();", JS[JS.index("$('askSend').addEventListener('click'"):])

    def test_the_rebuild_mark_is_a_live_well_pill(self):
        r = rule("#askRebuild")
        self.assertIn("background: var(--live-well); color: var(--live-well-ink);", r)
        self.assertIn("border-radius: 99px", r)
        self.assertIn("document.querySelector('.compose-foot > .keys').before(m)", js_function("askRebuild"))

    def test_reduce_motion_makes_the_spinner_a_dot(self):
        rm = CSS[CSS.index("@media (prefers-reduced-motion: reduce)"):]
        self.assertIn(".spinner { animation: none; width: 8px; height: 8px;", rm)
        self.assertIn("border: 0; background: var(--select-fill); }", rm)

    def test_real_data_rings_the_send_and_the_pill(self):
        self.assertIn("body.real #doneBtn, body.real #doneCommit { box-shadow: 0 0 0 2px var(--canvas), 0 0 0 3px var(--live); }", CSS)
        self.assertIn("body.real #askSend { box-shadow: 0 0 0 2px var(--tile), 0 0 0 3px var(--live); }", CSS)

    def test_sending_during_a_turn_is_unchanged(self):
        self.assertIn("askInFlight = !!a && ['sending', 'sent', 'working'].includes(a.state);", js_function("drawAsk"))
        self.assertIn("if (!text || askInFlight) return;", JS)

    def test_the_card_never_widens_past_the_pane(self):
        for sel in (".dock", ".compose", ".commit", ".sheet", ".dfiles"):
            self.assertIn("grid-template-columns: minmax(0, 1fr)", rule(sel), sel)



class Checks8a(unittest.TestCase):
    """Slice 8 step 10: the fixes my checks made."""

    def test_the_rev_cell_never_shrinks_so_the_bar_fits_301(self):
        self.assertIn("flex-shrink: 0", rule(".rev"))

    def test_a_file_name_never_breaks_mid_word(self):
        self.assertIn("box.append(d, document.createElement('wbr'))", js_function("pathParts"))
        self.assertIn("overflow-wrap: break-word", rule(".fbase"))

    def test_a_read_only_field_shows_the_focus_ring(self):
        self.assertIn("outline: 2px solid var(--select-fill)", rule(".field input[readonly]:focus-visible"))



class Gate8a(unittest.TestCase):
    """Slice 8 step 11: what the user asked for at the 8a look gate."""

    def test_the_tab_bar_sits_in_the_card_top_with_no_notch(self):
        t, a, up = next(x for x in tags() if x[0] == "nav" and x[1].get("class") == "tabs")
        self.assertEqual(next(x for x in tags() if x[1].get("class") == "cardtop")[0], "div")
        self.assertIn('<div class="cardtop">\n    <nav class="tabs"', HTML)
        narrow = CSS[CSS.index("@media (max-width: 759px) {"):]
        narrow = narrow[:narrow.index("\n}\n")]
        self.assertRegex(narrow, r"\.cardtop \{ display: block; margin: 8px 8px 0; padding: 6px 6px 0; border-radius: var\(--r-xl\) var\(--r-xl\) 0 0;")
        self.assertNotIn("0 0 0 6px var(--canvas)", CSS)  # the ring whose round bottom corners cut the notch

    def test_a_one_line_row_has_no_empty_rows_under_it(self):
        self.assertIn("grid-row: 1;", rule(".field > .flabel"))
        self.assertNotIn("span", rule(".field > .flabel"))
        self.assertEqual(rule(".field > .context + .flabel").strip(), "grid-row: 2;")

    def test_a_ternary_is_one_card_with_both_branches(self):
        put = JS[JS.index("  const put = (name, f) => {"):]
        put = put[:put.index("  };") + 4]
        self.assertIn("branchCard(g, f).appendChild(toBranchLine(node, f, when))", put)
        self.assertIn("if (twin) put(placed.get(twin), f);", JS)  # the code branch leaves Not editable here
        line = js_function("toBranchLine")
        self.assertIn(":scope > .context, :scope > .branch", line)  # no "Text · expression" header, no second line
        self.assertIn("fmt(when, { condition: '`' + cond + '`' })", line)  # "when {condition}", already final
        self.assertIn("el('code', 'bval')", line)

    def test_the_state_is_a_dot_line_not_a_button(self):
        s = rule(".exprcard > .brow > .bstate")
        self.assertIn("border: 0; background: none;", s)
        self.assertIn("grid-column: 2;", s)
        self.assertIn("grid-template-columns: subgrid", rule(".fgroup > .exprcard > .field.brow"))
        self.assertIn("background: var(--tile)", rule(".fgroup > .exprcard"))

    def test_the_status_row_follows_frame_11(self):
        self.assertIn("border-radius: 10px; background: var(--rev-fill);", rule(".rev::before"))
        self.assertIn("color: var(--status-k)", rule("#chipDataText"))
        self.assertIn("color: var(--ink)", rule("#chipClaudeText"))
        self.assertIn('@media (max-width: 400px) {\n  #chipClaude[data-state=""] #chipClaudeText', CSS)

    def test_under_340_the_status_row_keeps_one_word_a_cell(self):
        m = re.search(r"@media \(max-width: 340px\) \{(.*?)\n\}", CSS, re.S)
        self.assertTrue(m)
        self.assertIn('#chipClaude:not([data-state=""]) .cell-k', m.group(1))  # "Working", "No session": the name for screen readers
        self.assertIn(".cell { padding: 0 4px; }", m.group(1))

    def test_a_long_layer_name_ends_in_an_ellipsis(self):
        self.assertIn("text-overflow: ellipsis", rule(".layer .lname"))
        self.assertIn("flex: none; max-width: calc(100% - 36px)", rule(".layer .lname"))  # never shrinks while the file can
        self.assertIn("flex: 0 1 auto; min-width: 0", rule(".layer .loc"))

    def test_a_value_you_cant_type_in_is_dashed(self):
        self.assertIn("border: 1px dashed var(--ro-dash)", rule(".field input[readonly]"))

    def test_a_group_left_empty_by_a_followed_row_goes(self):
        f = js_function("followPending")
        self.assertIn("if (g && !g.querySelector('.field, .exprcard')) g.remove();", f)

    def test_a_long_name_breaks_at_its_humps(self):
        css = rule(".field > .flabel")
        self.assertIn("overflow-wrap: break-word", css)
        self.assertNotIn("anywhere", css)
        self.assertIn("split(/(?<=[a-z])(?=[A-Z])/)", js_function("humps"))
        self.assertIn("humps(el('label', 'flabel'), f.label)", JS)
        self.assertIn("humps(el('label', 'flabel'), p.label)", JS)

    def test_the_shortcut_chips_wrap_as_one_group(self):
        self.assertIn("display: contents", rule(".numline .markline"))
        self.assertNotIn("display: contents", rule(".numline .opts.inline"))

    def test_a_ternary_in_not_editable_here_is_one_card(self):
        f = js_function("noEditTile")
        self.assertIn("branchCard(body, f).appendChild(toBranchLine(node, f, when))", f)
        self.assertIn(":scope > .exprcard > .field", f)  # each branch counts
        self.assertIn("t.put(f, fieldRow(sel, f))", JS)
        self.assertIn("t.put(f, fresh)", JS)
        self.assertIn("grid-template-columns: subgrid", rule(".noedit > .fold-body > .exprcard > .field.brow"))

    def test_layers_follow_frames_13_and_19(self):
        row = rule(".layer")
        self.assertIn("min-height: 36px; padding: 0 12px; border-radius: 10px", row)
        self.assertIn("gap: 10px", row)
        self.assertIn("background: var(--layer-sel)", rule(".layer.sel"))
        self.assertIn("margin-left: auto", rule(".layer .loc"))  # the file at the row's right edge
        self.assertIn("color: var(--select); }", rule(".layer.sel .loc").strip() + " }")
        self.assertIn("(12 + row.indent * 14)", JS)
        self.assertIn("text-transform: none", rule(".layers-pane .pane-h"))

    def test_the_changes_hero_is_not_the_inspect_chip(self):
        self.assertIn("display: block", rule(".chero .eyebrow"))  # "This session" shows, as in frames 16 and 17
        h = rule(".chero .vhead")
        self.assertIn("background: none", h)
        self.assertIn("font-size: 22px", h)

    def test_a_file_line_shows_its_folder_and_name_the_rest_read_out(self):
        f = js_function("pathParts")
        self.assertIn("box.title = file;", f)
        self.assertIn("el('span', 'sr', file.slice(0, j + 1))", f)
        self.assertIn("file.slice(j + 1, i + 1)", f)

    def test_an_edit_lines_new_value_is_the_current_chip(self):
        self.assertIn("el('code', 'chip to', l.to)", js_function("editLine"))
        to = rule(".rparts .chip.to")
        self.assertIn("background: var(--chip-cur)", to)
        self.assertIn("border: 1px solid var(--chip-cur-line)", to)
        self.assertIn("font-weight: 700", to)

    def test_text_buttons_and_the_counts_are_a_size_up(self):
        self.assertIn("font-size: 13px", rule("button"))
        self.assertIn("font-size: 13px", rule(".showdiff"))
        self.assertIn("font-size: 13px", rule(".undo"))
        c = rule(".ccounts")
        self.assertIn("gap: 0 12px; font-size: 13px; line-height: 18px", c)

    def test_undo_sits_on_the_counts_line(self):
        self.assertIn("align-self: flex-end; margin-bottom: -7px", rule(".chero .undo"))

    def test_show_diff_is_drawn_in_the_hunks_colours(self):
        load = js_function("fileRow")
        self.assertIn("diffLines(pre, d.diff", load)
        self.assertIn("if (!d.ok) { pre.textContent = d.error; return; }", load)
        d = js_function("diffLines")
        self.assertIn("all.slice(at)", d)  # git's header lines before the first @@ go
        self.assertIn("r.code.slice(common.length)", d)  # the shared indent goes, as in a hunk
        self.assertIn("'dl ' + r.kind", d)
        self.assertIn("background: var(--diff-del-wash)", rule(".rdiff > .ddel"))
        self.assertIn("background: var(--diff-add-wash)", rule(".rdiff > .dadd"))
        self.assertIn("color: var(--diff-del)", rule(".rdiff > .ddel > .hcode"))
        self.assertIn("background: var(--diff-del-wash)", rule(".hunk > .hdel"))

    def test_the_dock_is_a_sheet_over_the_content(self):
        c = CSS.split("/* Step 11: the dock is a sheet over the content.")[1]
        self.assertIn(".composer { position: relative; z-index: 5; margin-top: -20px; padding: 0; background: none; }", c)
        self.assertIn("border-radius: var(--r-xl) var(--r-xl) 0 0; box-shadow: var(--sheet);", c)
        self.assertIn(".work { padding-bottom: 12px; scroll-padding-bottom: 28px; }", c)  # the scroll ends clear of the sheet, and so does a row Tab reaches
        self.assertEqual(CSS.count("--sheet: 0 -1px 0"), 2)  # a shadow cast up, in each theme

    def test_the_counts_take_the_diffs_green_and_red(self):
        for sel in (".counts", ".ccounts"):
            self.assertIn("color: var(--diff-add)", rule(sel + " .add"))
            self.assertIn("color: var(--diff-del)", rule(sel + " .del"))
        self.assertIn("const n = countsOf(f); n.classList.add('dcount');", JS)  # the commit sheet's rows too

    def test_show_diff_controls_its_diff(self):
        self.assertIn("pre.id = id + 'd'; btn.setAttribute('aria-controls', pre.id);", js_function("fileRow"))

def tile_crop(*calls):
    """Runs page.js's `tileCrop` in node on each argument list; returns its answers."""
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node isn't installed")
    prog = js_function("tileCrop") + "\nconsole.log(JSON.stringify(" + json.dumps(list(calls)) + ".map(a => tileCrop(...a))));"
    return json.loads(subprocess.run([node, "-e", prog], capture_output=True, text=True, check=True).stdout)


def css_box(r, zoom):
    return [round(v * zoom, 3) for v in r]


class InTheAppCrop(unittest.TestCase):
    """Plan 8 step 17: `tileCrop(rect, visible, scale, windowSize, tileWidth, tileHeight)`, run in node. Points in, picture
    pixels out; the page multiplies by `zoom` to get CSS pixels."""

    TILE = (300, 120)

    def crop(self, rect, visible, scale, window, tile=TILE):
        return tile_crop([rect, visible, scale, window, *tile])[0]

    def test_scale_one_and_two_give_the_same_tile(self):
        rect = [200, 150, 60, 30]
        one, two = tile_crop([rect, rect, 1, [880, 600], *self.TILE], [rect, rect, 2, [880, 600], *self.TILE])
        self.assertEqual(two["crop"], [v * 2 for v in one["crop"]])
        self.assertEqual(two["outline"], [v * 2 for v in one["outline"]])
        self.assertAlmostEqual(two["zoom"] * 2, one["zoom"])
        self.assertEqual(css_box(one["outline"], one["zoom"]), css_box(two["outline"], two["zoom"]))
        self.assertEqual(one["view"], two["view"])

    def test_the_outline_line_is_two_css_pixels_at_both_scales(self):
        for scale in (1, 2):
            self.assertEqual(self.crop([200, 150, 60, 30], [200, 150, 60, 30], scale, [880, 600])["line"], 2)

    def test_margin_is_about_three_times_the_view(self):
        c = self.crop([300, 200, 200, 60], [300, 200, 200, 60], 1, [1200, 800])
        x, y, w, h = c["crop"]
        self.assertEqual(w, 600)  # 3 × 200, wider than the tile
        self.assertAlmostEqual(w / h, 300 / 120)
        self.assertAlmostEqual(x + w / 2, 400)  # centred on the view
        self.assertAlmostEqual(y + h / 2, 230)

    def test_a_small_view_in_a_wide_window_is_never_narrower_than_the_tile(self):
        c = self.crop([20, 214, 41, 17], [20, 214, 41, 17], 2, [880, 600])
        self.assertGreaterEqual(c["crop"][2] / 2, 300)  # points: at most one CSS px per point
        self.assertEqual(c["view"], [300, 120])
        self.assertEqual(css_box(c["outline"], c["zoom"])[2:], [41, 17])  # drawn at its size in points
        self.assertEqual(c["crop"][0], 0)  # clamped at the window's left edge

    def test_never_narrower_than_the_tile_for_any_view(self):
        for rect in ([0, 0, 1, 1], [400, 300, 10, 80], [10, 10, 120, 4]):
            for scale in (1, 2):
                c = self.crop(rect, rect, scale, [880, 600])
                self.assertGreaterEqual(c["crop"][2] / scale, 300, rect)

    def test_a_view_at_the_window_edge_is_clamped_to_the_window(self):
        c = self.crop([840, 560, 40, 40], [840, 560, 40, 40], 2, [880, 600])
        x, y, w, h = c["crop"]
        self.assertEqual((x + w, y + h), (880 * 2, 600 * 2))
        ox, oy, ow, oh = c["outline"]
        self.assertEqual((ox + ow, oy + oh), (w, h))  # the outline sits in the crop's corner

    def test_a_crop_wider_than_the_window_takes_the_window_width(self):
        c = self.crop([10, 10, 380, 200], [10, 10, 380, 200], 1, [400, 260])
        x, y, w, h = c["crop"]
        self.assertEqual((x, w), (0, 400))
        self.assertTrue(0 <= y and y + h <= 260)
        self.assertLessEqual(c["view"][0], 300)  # fits the tile

    def test_a_view_half_scrolled_out_outlines_its_visible_part_only(self):
        rect, visible = [100, -20, 200, 40], [100, 0, 200, 20]
        c = self.crop(rect, visible, 2, [880, 600])
        x, y, w, h = c["crop"]
        self.assertGreaterEqual(y, 0)
        ox, oy, ow, oh = c["outline"]
        self.assertEqual((ow, oh), (400, 40))  # the visible 200 × 20 points, in picture pixels
        self.assertEqual((x + ox, y + oy), (200, 0))

    def test_a_view_scrolled_out_has_no_outline(self):
        c = self.crop([100, -80, 200, 40], None, 2, [880, 600])
        self.assertIsNone(c["outline"])
        self.assertGreaterEqual(c["crop"][1], 0)

    def test_no_rect_no_crop(self):
        self.assertIsNone(tile_crop([None, None, 2, [880, 600], 300, 120])[0])


class InTheAppTile(unittest.TestCase):
    """Plan 8 step 17: the tile under the hero, open by default; its title row carries the size line; the picture is a
    button that asks for a retake; one line under it for the states."""

    def test_it_sits_between_the_hero_and_details(self):
        ids = [a.get("id") for t, a, up in tags() if up and up[-1] == "tabInspect"]
        self.assertEqual(ids[:3], ["selection", "appTile", "selMore"])

    def test_it_is_a_folding_tile_open_by_default(self):
        tag, a, _ = by_id("appTile")
        self.assertEqual(tag, "section")
        self.assertTrue({"tile", "fold", "apptile"} <= set(a["class"].split()))
        _, h, _ = by_id("appTileHead")
        self.assertEqual(h.get("aria-controls"), "appTileBody")
        self.assertIn("bindFold($('appTile'), 'inapp', true);", JS)

    def test_the_size_line_is_in_the_title_row(self):
        _, _, up = by_id("appSize")
        self.assertEqual(up[-1], "appTileHead")
        self.assertIn("`${w} × ${h} at ${x}, ${y}`", js_function("sizeLine"))

    def test_the_picture_is_a_button_that_retakes(self):
        tag, a, up = by_id("appPic")
        self.assertEqual(tag, "button")
        self.assertEqual(a.get("type"), "button")
        self.assertTrue(a.get("title"))
        self.assertEqual(a.get("title"), a.get("aria-label"))
        self.assertIn("api('/api/tile', { retake: true })", JS)

    def test_the_state_line_is_text(self):
        tag, a, up = by_id("appNote")
        self.assertEqual(tag, "p")
        self.assertIn("appTileBody", up)

    def test_heights_follow_the_breakpoint(self):
        self.assertIn("height: 120px", rule(".apppic"))
        m = re.search(r"@media \(min-width: 760px\) \{(.*?)\n\}", CSS, re.S)
        self.assertIn(".apppic { height: 160px; }", m.group(1))

    def test_the_outline_is_a_two_tone_ring_over_the_selection_wash(self):
        # Step 18 (the user, option A): a fixed blue line (the light theme's --select) with a white 1 px halo, so it reads on a
        # light or a dark picture whatever the panel's theme is; the wash stays the token.
        r = rule(".appoutline")
        self.assertIn("border: 2px solid #2459d6", r)
        self.assertIn("box-shadow: 0 0 0 1px #ffffff", r)
        self.assertIn("var(--select-wash)", r)

    def test_the_page_never_asks_the_app_for_a_picture(self):  # rule 48: only the helper's /api/tile
        self.assertNotIn("insp shot", JS)
        self.assertIn("api('/api/tile', { png: true, have: tile.have })", JS)

    def test_one_tile_request_in_flight(self):
        self.assertIn("if (tile.asking) return;", js_function("pollTile"))

    def test_names_and_roles(self):
        # Step 18: the picture is a button named for retaking (its name is the tooltip's words); the picture inside it is
        # described by the selection's name and kind, as the img's alt and as the button's description; the state lines are text.
        _, a, _ = by_id("appPic")
        self.assertEqual(a.get("aria-label"), a.get("title"))
        self.assertEqual(a.get("aria-describedby"), "appDesc")
        _, d, up = by_id("appDesc")
        self.assertIn("sr", d["class"].split())
        self.assertIn("appTileBody", up)
        f = js_function("drawTile")
        self.assertIn("img.alt = alt; $('appDesc').textContent = alt;", f)
        self.assertIn("kindOf(sel.name)", f)
        self.assertIn("document.createElement('img'), { id: 'appImg', alt: '' }", JS)  # alt is never absent
        self.assertNotIn("alt=", re.search(r'<button id="appPic".*?</button>', HTML, re.S).group(0))  # no empty-src img in markup

    def test_the_tile_title_is_a_header_button_naming_its_body(self):
        _, a, _ = by_id("appTileHead")
        self.assertEqual((a.get("type"), a.get("aria-expanded"), a.get("aria-controls")), ("button", "true", "appTileBody"))
        self.assertEqual(by_id("appTileBody")[1].get("class"), "fold-body")

    def test_the_size_line_stays_on_screen_for_the_other_states(self):
        # pictures off, empty and first load show the size line at once: it is set before any picture state is read
        f = js_function("drawTile")
        self.assertLess(f.index("$('appSize').textContent = sizeLine(sel.rect)"), f.index("const known = !!tile.ans"))

    def test_before_the_first_answer_the_well_stays_hidden(self):
        # Code review (step 21): pictures are off by default, so the empty well must not flash at every page load while
        # /api/tile has not answered yet; nor does a line show before the tile knows the app's setting.
        f = js_function("drawTile")
        self.assertIn("pic.hidden = !known || off || empty", f)
        self.assertIn("const line = !known ? '' :", f)

    def test_with_pictures_off_a_view_scrolled_out_says_so(self):
        # Step 19 (9 Dec): pictures are off by default, so "off" would hide the scrolled-out line for everyone. While
        # the view is out of sight the line says so; otherwise it says pictures are off.
        f = js_function("drawTile")
        self.assertIn("off ? (visible === null ? TILE_LINES.scrolled : TILE_LINES.off)", f)

    def test_states_each_have_a_line(self):
        f = js_function("drawTile")
        for state in ("hidden", "scrolled", "off", "empty"):
            self.assertIn(f"TILE_LINES.{state}", f)


if __name__ == "__main__":
    unittest.main()
