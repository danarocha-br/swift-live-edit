"""Leaving a field applies what was typed in it, as Return does (spec §6, "Return or leaving the field applies"). The page's
own functions run in node with a small DOM: which rows count as left, `submit`'s end, and the redraw that keeps the text."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

JS = (Path(__file__).resolve().parents[2] / "plugins/live-edit/page/page.js").read_text()

DOM = """
class E {
  constructor(tag, cls) { this.tagName = tag.toUpperCase(); this.cls = new Set((cls || '').split(' ').filter(Boolean));
    this.kids = []; this.parent = null; this.dataset = {}; this.on = {}; this.value = ''; this.readOnly = false; this.root = false;
    this.classList = { add: c => this.cls.add(c), remove: c => this.cls.delete(c), contains: c => this.cls.has(c) }; }
  set className(v) { this.cls = new Set(v.split(' ').filter(Boolean)); }
  is(s) { return s[0] === '.' ? this.cls.has(s.slice(1)) : this.tagName === s.toUpperCase(); }
  add(...k) { for (const c of k) { c.parent = this; this.kids.push(c); } return this; }
  appendChild(c) { this.add(c); return c; }
  closest(s) { for (let n = this; n; n = n.parent) if (n.is(s)) return n; return null; }
  contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
  querySelectorAll(s) { return this.kids.flatMap(k => [...(k.is(s) ? [k] : []), ...k.querySelectorAll(s)]); }
  querySelector(s) { return this.querySelectorAll(s.split('> ').pop())[0] || null; }
  replaceChildren(...k) { for (const c of this.kids) c.parent = null; this.kids = []; this.add(...k); }
  addEventListener(name, f) { (this.on[name] ||= []).push(f); }
  get isConnected() { return this.root || (!!this.parent && this.parent.isConnected); }
}
const F = new E('div'); F.root = true;
const $ = () => F;
const document = { activeElement: null };
const calls = [], toasts = [], loads = [], lines = [];
let answer = body => ({ ok: true, new: body.value, line: 'Wrote it' });
const api = async (path, body) => { calls.push([body.field, body.expect, body.value]); return answer(body); };
const toast = (t, c) => toasts.push([t, c]), addLine = (t, c) => lines.push([t, c]), say = () => {};
let redraw = () => {};  // what the rows become when they are read again
const readAgain = async sel => { loads.push(sel.key); await new Promise(r => setTimeout(r, 5)); redraw(); };
const icon = () => new E('i'), el = t => new E(t), richText = n => n, pushRev = () => {}, saveRev = () => {}, revKey = () => '';
const deltaButton = () => new E('button');
let fieldsFor = 'A', reviewAt = 0, dragging = null;
const sel = { key: 'A', path: 'A.swift', line: 1, column: 1 };
// A row as `fieldRow` leaves it: its name, its field, its choices, its ⋯.
function field(name, old, extra) {
  const f = { field: name, label: name.replace(/@\\d+/g, '@'), old, control: 'text', ...extra };
  const row = new E('div', 'field'), input = new E('input'), chip = new E('button', 'opt'), more = new E('button');
  input.value = old; input.dataset.old = old; input.send = () => submit(sel, f, input);
  input.getAttribute = () => f.label; row.dataset.field = name;
  row.add(new E('label', 'flabel'), input, new E('div', 'opts').add(chip), new E('details', 'rowmenu').add(more), new E('div', 'result'));
  F.add(row);
  return { row, input, chip, more, f };
}
// The browser's event: `activeElement` is the body while focus moves inside the page, and stays the field when the window
// itself loses focus (looked at in Chrome).
const leave = async (from, to, active) => {
  document.activeElement = active || null;
  for (const f of F.on.focusout) f({ target: from, relatedTarget: to || null });
  await new Promise(r => setTimeout(r, 0));
};
"""


def cut(start: str, end: str) -> str:
    i = JS.index(start)
    return JS[i:JS.index(end, i) + len(end)]


class Leaving(unittest.TestCase):
    def run_js(self, body: str):
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        code = (cut("// Leaving a field applies", "\nasync function write(") + cut("async function write(", "\n}\n")[len("async function write("):]
                + cut("function resetRow(", "\n}\n") + cut("async function reset(", "\n}\n") + cut("function focusOf(", "\n}\n") + cut("function restoreFocus(", "\n}\n"))
        prog = f"{DOM}\n{code}\n(async () => {{ {body} }})();"
        done = subprocess.run([node, "-e", prog], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_clicking_elsewhere_applies_the_typed_value(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12';
            await leave(a.input, null);
            console.log(JSON.stringify([calls, a.input.dataset.old]));"""), [[["gap", "16", "12"]], "12"])

    def test_the_writing_line_waits_for_the_click_that_left(self):
        # The line makes the row taller; shown at once, it moved a button below from under the pointer and the click missed.
        self.assertEqual(self.run_js("""
            let done; answer = () => new Promise(r => { done = r; });
            const a = field('gap', '16'); a.input.value = '12';
            await leave(a.input, null); const now = [a.row.cls.has('writing'), a.row.cls.has('just-left')];
            await new Promise(r => setTimeout(r, 550)); const later = [a.row.cls.has('writing'), a.row.cls.has('just-left')];
            done({ ok: true, new: '12', line: 'Wrote it' });
            console.log(JSON.stringify([now, later]));"""), [[True, True], [True, False]])
        css = (Path(__file__).resolve().parents[2] / "plugins/live-edit/page/page.css").read_text()
        self.assertIn('.field.writing:not(.just-left) > .result::before { content: "Writing…"', css)
        self.assertNotIn(".field.writing > .result", css)

    def test_leaving_twice_or_after_return_writes_once(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12';
            a.input.send();  // Return: the field is read-only until the answer
            await leave(a.input, null); await leave(a.input, null);
            console.log(JSON.stringify(calls));"""), [["gap", "16", "12"]])

    def test_a_value_the_helper_writes_another_way_is_shown_and_not_sent_again(self):
        self.assertEqual(self.run_js("""
            answer = () => ({ ok: true, new: '12', line: 'Wrote it' });
            const a = field('gap', '16'); a.input.value = '12.0';
            await leave(a.input, null); await leave(a.input, null);
            console.log(JSON.stringify([calls.length, a.input.value]));"""), [1, "12"])

    def test_nothing_typed_or_a_read_only_field_writes_nothing(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'), b = field('ro', 'x');
            b.input.value = 'y'; b.input.readOnly = true;
            await leave(a.input, null); await leave(b.input, null);
            console.log(JSON.stringify([calls, lines]));"""), [[], []])

    def test_another_window_keeps_the_text_and_writes_nothing(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '1';
            await leave(a.input, null, a.input);
            console.log(JSON.stringify([calls, a.input.value]));"""), [[], "1"])

    def test_a_redraw_that_takes_the_field_away_writes_nothing(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '1';
            withoutLeaving(() => { for (const f of F.on.focusout) f({ target: a.input, relatedTarget: null }); });
            await leave(new E('button'), null);
            console.log(JSON.stringify(calls));"""), [])

    def test_the_fields_own_choices_are_not_a_way_out(self):
        # A click on a choice moves focus first: the typed value must not be sent ahead of the choice (which would then
        # find the row busy). Walking past the choices without taking one does leave.
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12';
            await leave(a.input, a.chip); const atChoices = calls.length;
            await leave(a.chip, a.input); const back = calls.length;
            await leave(a.chip, null);
            console.log(JSON.stringify([atChoices, back, calls]));"""), [0, 0, [["gap", "16", "12"]]])

    def test_the_rows_own_menu_is_not_a_way_out_and_another_field_is(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'), b = field('pad', '4');
            a.input.value = '12'; await leave(a.input, a.more); const inMenu = calls.length;
            await leave(a.more, null);
            b.input.value = '5'; await leave(b.input, a.input);
            console.log(JSON.stringify([inMenu, calls]));"""), [0, [["gap", "16", "12"], ["pad", "4", "5"]]])

    def test_reset_takes_the_place_of_what_was_typed(self):
        # Opening ⋯ used to be a way out: the typed value went first, and Reset was then refused as stale.
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12';
            await leave(a.input, a.more);
            const p = resetRow(sel, { label: 'gap', reset: { field: '-gap', expect: '16' } }, a.row);
            await leave(a.more, null); await p;
            console.log(JSON.stringify(calls));"""), [["-gap", "16", ""]])

    # Two paddings, both 8. Inserting tracking renumbers them: `@2.padding.1` was the vertical one and is now the horizontal.
    TWO = """
            const rows = shift => { F.replaceChildren(); return [field(`@${1 + shift}.padding.1`, '8'), field(`@${2 + shift}.padding.1`, '8')]; };
            const [h, v] = rows(0), t = field('+tracking', '0', { insert: true });
            redraw = () => { rows(1); };
    """

    def test_a_value_sent_while_a_modifier_is_inserted_goes_to_its_own_row(self):
        self.assertEqual(self.run_js(self.TWO + """
            t.input.value = '2'; const p = leave(t.input, v.input);
            v.input.value = '12'; const q = leave(v.input, null);
            const early = calls.length; await p; await q; await allWritten();
            console.log(JSON.stringify([early, calls]));"""),
            [1, [["+tracking", "0", "2"], ["@3.padding.1", "8", "12"]]])

    def test_text_still_being_typed_when_the_rows_change_stays_in_its_own_row(self):
        self.assertEqual(self.run_js(self.TWO + """
            v.input.value = '1'; const at = placeOf(v.input); redraw();
            for (const i of F.querySelectorAll('input')) i.focus = () => { document.activeElement = i; };
            restoreFocus(F, { at, value: '1', typed: true });
            console.log(JSON.stringify([...F.querySelectorAll('input')].map(i => [i.closest('.field').dataset.field, i.value])));"""),
            [["@2.padding.1", "8"], ["@3.padding.1", "1"]])

    def test_a_row_that_cant_be_told_apart_writes_nothing_and_says_so(self):
        self.assertEqual(self.run_js(self.TWO + """
            redraw = () => { rows(1); field('@4.padding.1', '8'); };
            t.input.value = '2'; const p = leave(t.input, v.input);
            v.input.value = '12'; await leave(v.input, null); await p; await allWritten();
            console.log(JSON.stringify([calls, lines]));"""),
            [[["+tracking", "0", "2"]], [["Didn't write: this view's rows changed before `12` was sent. Type it again.", "bad"]]])

    def test_a_choice_taken_while_a_modifier_is_inserted_is_written(self):
        # A field with choices only is read-only by design, not because it's busy.
        self.assertEqual(self.run_js(self.TWO + """
            const lock = () => { for (const i of F.querySelectorAll('input')) i.readOnly = i.closest('.field').dataset.field !== '+tracking'; };
            lock(); redraw = () => { rows(1); lock(); };
            t.input.value = '2'; const p = leave(t.input, v.chip);
            v.input.value = '12'; await v.input.send(); await p; await allWritten();
            console.log(JSON.stringify([calls, lines, v.input.readOnly]));"""),
            [[["+tracking", "0", "2"], ["@3.padding.1", "8", "12"]], [], True])

    def test_a_row_that_was_drawn_again_sends_nothing_by_its_old_id(self):
        # A drag held past the redraw ends on the row it started on, which is gone.
        self.assertEqual(self.run_js(self.TWO + """
            redraw(); v.input.value = '12'; await v.input.send();
            console.log(JSON.stringify([calls, lines.length]));"""), [[], 1])

    def test_rows_that_couldnt_be_read_again_send_nothing(self):
        self.assertEqual(self.run_js(self.TWO + """
            redraw = () => { throw new Error('the helper is gone'); };
            t.input.value = '2'; const p = leave(t.input, v.input); process.on('unhandledRejection', () => {});
            v.input.value = '12'; await leave(v.input, null); await p; await allWritten();
            console.log(JSON.stringify([calls, lines.length, v.input.readOnly]));"""), [[["+tracking", "0", "2"]], 1, False])

    def test_a_value_being_dragged_isnt_typed_text(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12'; const before = typed().length;
            dragging = { input: a.input };
            console.log(JSON.stringify([before, typed().length, applyTyped(a.input), calls]));"""), [1, 0, False, []])

    def test_typed_text_is_kept_when_focus_is_on_its_rows_own_menu(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12'; document.activeElement = a.more;
            const k = focusOf(F); console.log(JSON.stringify([k.value, k.typed, k.input === a.input]));"""), ["12", True, True])

    def test_an_insert_that_fails_lets_the_waiting_value_through(self):
        self.assertEqual(self.run_js(self.TWO + """
            answer = b => b.field === '+tracking' ? { ok: false, line: 'No' } : { ok: true, new: b.value, line: 'Wrote it' };
            t.input.value = '2'; const p = leave(t.input, v.input);
            v.input.value = '12'; await leave(v.input, null); await p; await allWritten();
            console.log(JSON.stringify([calls, v.input.value, v.input.readOnly]));"""),
            [[["+tracking", "0", "2"], ["@2.padding.1", "8", "12"]], "12", False])

    def test_a_field_inside_another_row_leaves_only_itself(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'), side = field('top', '2');
            a.row.add(side.row); a.input.value = '12'; side.input.value = '3';
            await leave(side.input, null);
            console.log(JSON.stringify(calls));"""), [["top", "2", "3"]])

    def test_a_refused_value_goes_back_to_what_the_file_holds(self):
        self.assertEqual(self.run_js("""
            answer = () => ({ ok: false, line: "Didn't write" });
            const a = field('gap', '16'); a.input.value = 'x';
            await leave(a.input, null);
            console.log(JSON.stringify([a.input.value, a.input.dataset.old, a.row.querySelector('.result').cls.has('bad')]));"""),
            ["16", "16", True])

    def test_an_answer_for_a_row_that_is_gone_is_still_said(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12';
            const p = leave(a.input, null); F.replaceChildren(); fieldsFor = 'B'; await p;
            console.log(JSON.stringify([calls.length, toasts, loads]));"""), [1, [["Wrote it", "ok"]], []])

    def test_a_row_redrawn_while_it_was_written_is_read_again(self):
        self.assertEqual(self.run_js("""
            const a = field('gap', '16'); a.input.value = '12';
            const p = leave(a.input, null); F.replaceChildren(); await p;
            console.log(JSON.stringify(loads));"""), ["A"])


class Wiring(unittest.TestCase):
    run_js = Leaving.run_js

    def test_every_editable_field_can_be_left(self):
        row = cut("function fieldRow(", "\n}\n")
        self.assertIn("input.send = () => submit(sel, gf, input);", row)
        self.assertIn("input.send = () => submit(sel, f, input);", row)

    def test_a_click_on_the_name_applies_before_a_drag_could_start(self):
        s = cut("function scrub(", "\n}\n")
        self.assertLess(s.index("if (applyTyped(input))"), s.index("dragging = {"))
        self.assertLess(s.index("typed().forEach(applyTyped);"), s.index("dragging = {"))  # another field, too

    def test_a_click_or_a_drag_on_a_name_doesnt_press_its_delta(self):
        # The Δ is a button inside the name's <label>, and a browser passes a label's click on to the button in it.
        got = self.run_js("""
            const label = new E('label'); let stopped = 0;
            LINE
            for (const f of label.on.click) f({ preventDefault() { stopped++; } });
            console.log(JSON.stringify(stopped));""".replace("LINE", next(
            (x for x in cut("function fieldRow(", "\n}\n").splitlines() if "label.addEventListener('click'" in x), "label.on.click = [];")))
        self.assertEqual(got, 1)

    def test_undo_and_done_wait_for_what_was_just_typed(self):
        for name, call in (("async function undoLast(", "api('/api/undo')"), ("async function openDone(", "api('/api/done')")):
            f = cut(name, "\n}\n")
            self.assertLess(f.index("await allWritten();"), f.index(call))

    def test_a_request_that_arrives_late_leaves_the_keyboard_alone(self):
        self.assertIn("if (!typed().length) t.focus();", cut("function prepare(", "\n}\n"))

    def test_a_pick_in_the_app_leaves_and_a_moved_line_does_not(self):
        # Only an ⌥-click is known to be the user: the app also moves the selection itself, when the view goes away (a hover
        # card) or its line moves. Those write nothing, and the text that goes with the rows is said.
        r = cut("function render()", "\n}\n")
        self.assertLess(r.index("const picked = walks.n !== null && s.n > walks.n;"), r.index("countWalks(s);"))
        leaving = r[r.index("const again ="):r.index("fieldsFor = drawnFor = keyNow;")]
        got = self.run_js("""
            const out = [];
            for (const [picked, keyNow] of [[true, 'B'], [false, 'B'], [false, null], [false, 'A']]) {
              F.replaceChildren(); calls.length = lines.length = 0; let drawnFor = 'A';
              const a = field('gap', '16'); a.input.value = '12';
              LEAVING
              out.push([calls.length, lines.length]); await allWritten();
            }
            console.log(JSON.stringify(out));""".replace("LEAVING", leaving))
        self.assertEqual(got, [[1, 0], [0, 1], [0, 1], [0, 0]])  # picked; moved by the app; nothing selected; the same view

    def test_a_redraw_of_the_same_view_keeps_the_text_being_typed(self):
        r = cut("function render()", "\n}\n")
        self.assertIn("if (again) readAgain(sel); else loadFields(sel);", r)
        f = cut("async function loadFields(", "\n}\n")
        self.assertLess(f.index("await api('/api/fields'"), f.index("keep = focusOf(F);"))
        self.assertNotIn("\n    for (const n of [...F.children]) if (n !== tile) n.remove();", f)  # only inside withoutLeaving
        for caller in ("async function write(", "async function reset("):
            self.assertIn("await readAgain(sel);", cut(caller, "\n}\n"))


if __name__ == "__main__":
    unittest.main()
