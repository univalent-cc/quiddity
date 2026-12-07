// Digesting holds nothing of the value: a container keeps only its
// children's contributions (spec 3.6), at most 33 bytes each. Copying the
// input is not a conformance failure, but it is a performance bug, so this
// measures the memory in use while a few megabytes are digested and
// requires it to be a small fraction of them.
//
// Each record's `body` is a getter that, as the digest reads it, collects
// garbage and measures what is still in use: what the digest holds at that
// point. Each string is encoded as UTF-8 while it is hashed, so the bound
// allows one string's worth (100 kB here) besides.

import assert from "node:assert/strict";
import { test } from "node:test";
import v8 from "node:v8";
import vm from "node:vm";

import * as q from "../dist/index.js";

// Far above what digesting needs, and far below the size of the data, so
// that it fails only if the value, or a large part of it, is copied.
const BOUND = 1_000_000;

v8.setFlagsFromString("--expose-gc");
const gc = vm.runInNewContext("gc") as () => void;

/** Bytes in use after a full collection: on the heap and in ArrayBuffers. */
function inUse(): number {
  gc();
  const m = process.memoryUsage();
  return m.heapUsed + m.arrayBuffers;
}

/**
 * A string of `n` copies of `c`, made flat: V8 builds `repeat`'s result in
 * pieces and joins them into a new string when it is first read, which
 * would count against the digest.
 */
function text(c: string, n: number): string {
  return Buffer.alloc(n, c).toString("latin1");
}

test("digesting holds nothing of the value", () => {
  let base = 0;
  let peak = 0;
  let reads = 0;
  const records = Array.from({ length: 40 }, (_, i) => {
    const body = text("x", 100_000);
    const record = {
      id: i,
      tags: ["a", text("b", 40)],
      nested: { k: [text("y", 1000), text("z", 1000)] },
      ignored: text("w", 10_000),
    };
    return Object.defineProperty(record, "body", {
      enumerable: true,
      get() {
        reads++;
        peak = Math.max(peak, inUse() - base);
        return body;
      },
    }) as typeof record & { body: string };
  });
  // Under a map, whose entries are sorted: the records must not be held to
  // sort them.
  const data = { records };
  const record = q.object({
    id: q.integer(),
    body: q.string(),
    tags: q.set(q.string()),
    nested: q.map(q.string(), q.list(q.string())),
  });
  const catalogue = q.object({ records: q.list(record) });

  for (const [what, f] of [
    ["q.digest", () => q.digest(data)],
    ["an identity", () => catalogue.digest(data)],
  ] as const) {
    base = inUse();
    peak = 0;
    reads = 0;
    f();
    assert.ok(reads > 0, `${what} read no body`);
    assert.ok(peak < BOUND, `${what} held ${peak} bytes`);
  }
});
