// q.explain: a digest, and the value it hashed, read back from its encoding.
// The text is the same as the Python package's for the same encoding.

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { describe, test } from "node:test";

import { type Shown, parse, show } from "../dist/explain.js";
import * as q from "../dist/index.js";

const PATH = new URL("../../test-vectors/quiddity-v1.json", import.meta.url);

function u64(n: number): number[] {
  const out: number[] = [];
  for (let i = 7; i >= 0; i--) out.push(Math.floor(n / 2 ** (8 * i)) % 256);
  return out;
}

/** A value as `parse` gives it, encoded again (spec 3). */
function reencode(v: Shown): number[] {
  switch (v.kind) {
    case "null":
      return [0x01];
    case "bool":
      return [v.value ? 0x03 : 0x02];
    case "int": {
      const hex = q.encoding(v.value);
      return [...hex];
    }
    case "float": {
      const view = new DataView(new ArrayBuffer(8));
      view.setFloat64(0, v.value);
      return [...new Uint8Array(view.buffer), 0x11];
    }
    case "string":
      return [...v.value, ...u64(v.value.length), 0x20];
    case "digest":
      return [...v.value, 0x22];
    case "list":
    case "set":
      return [...v.items.flatMap(reencode), ...u64(v.items.length), v.kind === "list" ? 0x30 : 0x31];
    case "map":
      return [...v.entries.flatMap(([k, x]) => [...reencode(k), ...reencode(x)]), ...u64(v.entries.length), 0x32];
  }
}

function hex(b: Iterable<number>): string {
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

describe("explain", () => {
  test("every vector encoding reads back", { skip: existsSync(PATH) ? false : "the test vectors are not present" }, () => {
    const vectors = JSON.parse(readFileSync(PATH, "utf8")) as Record<string, Record<string, unknown>[]>;
    const encodings = vectors["values"]!.map((c) => c["encoding"] as string);
    for (const c of vectors["identities"]!) {
      for (const k of c["cases"] as Record<string, unknown>[]) if (k["encoding"] !== undefined) encodings.push(k["encoding"] as string);
    }
    for (const h of encodings) {
      const bytes = Uint8Array.from(h.match(/../g) ?? [], (x) => parseInt(x, 16));
      const [v, start] = parse(bytes);
      assert.equal(start, 0, h);
      assert.equal(hex(reencode(v)), h);
      show(bytes);
    }
  });

  test("the digest is the one digest gives", () => {
    for (const v of [null, { a: [1.0, "x"] }, new Set(["k", "j"]), [new Uint8Array([255])], 2n ** 70n]) {
      assert.equal(q.explain(v).split("\n")[0], `digest: ${q.digest(v)}`);
    }
  });

  test("equal values have equal explanations", () => {
    assert.equal(q.explain({ a: [1.0], b: new Set([2, 1]) }), q.explain({ b: new Set([1, 2]), a: [1] }));
  });

  test("a class's static identity shows what counted, and its domain", () => {
    class Book {
      static [q.identity] = q
        .object({
          title: q.string().rename("name"),
          catalogued: q.instant().quantize(1_000_000_000n),
          subtitle: q.optional(q.string()).omit("none"),
        })
        .inDomain("example.book");

      title = "Dune";
      catalogued = new Date("2026-01-01T00:00:00.750Z");
      subtitle = null;
      lastOpened = new Date();
    }
    const book = new Book();
    assert.equal(
      q.explain(book),
      [
        `digest: ${q.digest(book)}`,
        "domain: example.book",
        "map, 2 entries",
        '  "catalogued": integer 1767225600000000000',
        '  "name": string "Dune"',
      ].join("\n"),
    );
  });

  test("under a dynamic identity", () => {
    const identity = q.Identity.fromJson(
      '{"domain": "example.id", "root": {"object": {"fields": {"id": {"kind": "integer"}}, "order": ["id"]}}}',
    );
    const source = { id: "42", ignored: 1 };
    assert.equal(
      q.explain(source, identity),
      [`digest: ${identity.digest(source)}`, "domain: example.id", "list, 1 item", "  integer 42"].join("\n"),
    );
  });

  test("every kind of value is shown", () => {
    const value = [
      NaN,
      -Infinity,
      1.5,
      1e-7,
      new Uint8Array([255, 0]),
      "\ud800",
      "é\n",
      [],
      {},
      new Set(),
      null,
      true,
      new Map<unknown, string>([
        [1, "a"],
        [new Uint8Array([255]), "b"],
        [[1, 2], "c"],
      ]),
    ];
    assert.deepEqual(q.explain(value).split("\n").slice(1), [
      "list, 13 items",
      "  float nan",
      "  float -inf",
      "  float 1.5",
      "  float 1e-07",
      "  string, 2 bytes ff00",
      '  string "\\ud800"',
      '  string "é\\n"',
      "  list, empty",
      "  map, empty",
      "  set, empty",
      "  null",
      "  true",
      "  map, 3 entries (digest sha256:a77aa576bd3f4a5a353d663f93609f9084ca9e89135b746d2c8833e43b9047e5)",
      '    integer 1: string "a"',
      "    key: list, 2 items",
      "        integer 1",
      "        integer 2",
      '    value: string "c"',
      '    string, 1 byte ff: string "b"',
    ]);
    // The map is longer than 32 bytes, so the list holds its digest (spec
    // 3.6), shown after it: the map's own digest.
    assert.deepEqual(q.explain(value[value.length - 1]).split("\n"), [
      "digest: sha256:a77aa576bd3f4a5a353d663f93609f9084ca9e89135b746d2c8833e43b9047e5",
      "map, 3 entries",
      '  integer 1: string "a"',
      "  key: list, 2 items",
      "      integer 1",
      "      integer 2",
      '  value: string "c"',
      '  string, 1 byte ff: string "b"',
    ]);
  });
});
