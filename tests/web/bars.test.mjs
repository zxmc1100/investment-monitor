import { test } from "node:test";
import assert from "node:assert/strict";
import { bars } from "../../web/app/render/bars.js";

test("a bar list with losses scales by size and draws a loss in red, an item's own colour first", () => {
  const body = {};
  bars(body, { id: "q", items: [{ label: "A", v: 0.1, fmt: "pct" }, { label: "B", v: -0.2, fmt: "pct" },
                                { label: "C", v: 0.05, fmt: "pct", color: "#26c6da" }] });
  const w = [...body.innerHTML.matchAll(/<i([^>]*)>/g)].map((m) => m[1]);
  assert.match(w[0], /width:50\.0%/);
  assert.match(w[1], /width:100\.0%/);
  assert.match(w[1], /background:var\(--dn\)/);
  assert.match(w[2], /background:#26c6da/);
  assert.doesNotMatch(w[0], /background/);
});
