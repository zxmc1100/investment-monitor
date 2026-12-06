import { test } from "node:test";
import assert from "node:assert/strict";
import { fieldKey, keyAction, tapAction } from "../../web/app/keys.js";

const cmd = { tagName: "INPUT", id: "cmd" };
const el = (tagName, extra = {}) => ({ tagName, ...extra });
const k = (key, mods = {}) => ({ key, ...mods });

test("a form field keeps its keys: letters, digits, arrows, Enter, Tab, Backspace stay in it", () => {
  for (const tag of ["INPUT", "TEXTAREA", "SELECT"]) {
    for (const key of ["a", "Z", "4", "6", ".", ",", "@", " ", "ArrowUp", "ArrowDown", "ArrowLeft", "PageDown", "Home",
                       "Enter", "Tab", "Backspace", "Delete", "?"]) {
      assert.equal(fieldKey(k(key), el(tag), cmd), "field", `${tag} ${key}`);
    }
    assert.equal(fieldKey(k("ArrowLeft", { shiftKey: true }), el(tag), cmd), "field");
    assert.equal(fieldKey(k("1", { altKey: true }), el(tag), cmd), "field");      // ¡ on a Mac keyboard
  }
  assert.equal(fieldKey(k("x"), el("DIV", { isContentEditable: true }), cmd), "field");
});

test("Esc leaves the field, F1 still opens help", () => {
  assert.equal(fieldKey(k("Escape"), el("INPUT"), cmd), "leave");
  assert.equal(fieldKey(k("Escape"), el("TEXTAREA"), cmd), "leave");
  assert.equal(fieldKey(k("F1"), el("INPUT"), cmd), "help");
});

test("a focused button keeps Enter, Space and Tab; other keys work the terminal; the command bar is no field", () => {
  for (const key of ["Enter", " ", "Tab"]) assert.equal(fieldKey(k(key), el("BUTTON"), cmd), "field", key);
  assert.equal(fieldKey(k("Escape"), el("BUTTON"), cmd), "leave");
  for (const key of ["a", "6", "ArrowDown"]) assert.equal(fieldKey(k(key), el("BUTTON"), cmd), null, key);
  assert.equal(fieldKey(k("a"), cmd, cmd), null);
  assert.equal(fieldKey(k("a"), el("BODY"), cmd), null);
  assert.equal(fieldKey(k("a"), null, cmd), null);
});

test("Option/Alt + an initial picks the ROI chart's view — ROI, MWR, TWR — and never types into the bar", () => {
  const s = { field: null, empty: true, overlay: false, asking: false, onOverlay: false, askAge: 0, typed: false, ac: false };
  // a Mac's Option+R/M/T type ®, µ, †: read by the physical key, prevented — nothing reaches the command bar
  for (const [ch, code, view] of [["®", "KeyR", "ROI"], ["µ", "KeyM", "MWR"], ["†", "KeyT", "TWR"], ["r", "KeyR", "ROI"]]) {
    const a = keyAction(k(ch, { code, altKey: true }), s);
    assert.deepEqual([a.act, a.arg, a.prevent], ["mode", view, true]);
    assert.equal(keyAction(k(ch, { code, altKey: true }), { ...s, empty: false }).act, "mode");    // mid-typing too
  }
  assert.equal(keyAction(k("Dead", { code: "KeyT", altKey: true }), s).act, "mode");               // a dead-key layout
  assert.equal(keyAction(k("r", { code: "KeyR", altKey: true }), { ...s, field: "field" }).act, "field");   // a form keeps it
  assert.deepEqual([keyAction(k("π", { code: "KeyP", altKey: true }), s).act, keyAction(k("π", { code: "KeyP", altKey: true }), s).prevent],
    ["pick", true]);                                                                                // a table's period
  assert.equal(keyAction(k("R", { code: "KeyR", shiftKey: true }), s).act, "type");
  assert.equal(keyAction(k("r", { code: "KeyR", ctrlKey: true }), s).act, "none");                 // Ctrl+R: the browser's
  assert.equal(keyAction(k("t", { code: "KeyT", metaKey: true }), s).act, "none");                 // ⌘T: the browser's
  assert.equal(keyAction(k("˜", { code: "KeyN", altKey: true }), s).act, "none");                  // NORM is TWR now
});

test("a tap: an overlay's title bar closes it, never a question's; a panel's maximizes; the cursor's row opens", () => {
  assert.equal(tapAction({ overlayHead: true, asking: false }), "escape");
  assert.equal(tapAction({ panelHead: true, mouse: true }), "maximize");               // a click on a panel's title: whole
  assert.equal(tapAction({ overlayHead: true, mouse: true, asking: false }), null);   // a mouse closes with Esc / the bar
  assert.equal(tapAction({ onCursor: true, mouse: true }), null);                      // a click on the row stays a click
  assert.equal(tapAction({ overlayHead: true, asking: true, onCursor: true }), null);   // its buttons answer it
  assert.equal(tapAction({ panelHead: true, onCursor: true }), "maximize");
  assert.equal(tapAction({ onCursor: true }), "drill");
  assert.equal(tapAction({}), null);                                                  // a first tap on a row: cursor only
});
