// The language-neutral test vectors (test-vectors/quiddity-v1.json), which
// every implementation must reproduce.

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { describe, test } from "node:test";

import * as q from "../dist/index.js";
import { type RawJson, type RawNumber, jsonText, parseRawJson } from "../dist/json.js";
import { type Value, ValueMap, ValueSet } from "../dist/model.js";

const PATH = new URL("../../test-vectors/quiddity-v1.json", import.meta.url);

type Case = Record<string, RawJson>;

// Read with each number's text kept (JSON.parse, with a reviver): an invalid
// identity can be one that writes an integer as 5.0, which a number cannot tell.
const VECTORS = existsSync(PATH) ? (parseRawJson(readFileSync(PATH, "utf8")) as Record<string, RawJson>) : undefined;

function cases(section: string): Case[] {
  return (VECTORS?.[section] ?? []) as Case[];
}

/** The vectors' typed notation as data-model values. */
function value(v: RawJson): Value {
  const [[tag, x]] = Object.entries(v as Record<string, RawJson>) as [[string, RawJson]];
  switch (tag) {
    case "null":
      return null;
    case "bool":
      return x as boolean;
    case "int":
      return BigInt(x as string);
    case "float": {
      const view = new DataView(new ArrayBuffer(8));
      view.setBigUint64(0, BigInt(`0x${x as string}`));
      return view.getFloat64(0);
    }
    case "string":
      return x as string;
    case "code_points":
      return String.fromCodePoint(...(x as RawNumber[]).map((n) => Number(n.text)));
    case "bytes":
      return Uint8Array.from((x as string).match(/../g) ?? [], (h) => parseInt(h, 16));
    case "list":
      return (x as RawJson[]).map(value);
    case "set":
      return new ValueSet((x as RawJson[]).map(value));
    case "map":
      return new ValueMap((x as RawJson[][]).map(([k, i]) => [value(k!), value(i!)] as const));
  }
  throw new Error(`unknown tag ${tag}`);
}

function hex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function checkDigests(d: q.Digest, c: Case): void {
  assert.equal(String(d), c["digest"]);
  assert.equal(String(d.mini()), c["digest128"]);
  assert.equal(String(d.micro()), c["digest64"]);
}

const Temporal = (globalThis as { Temporal?: any }).Temporal;

/** A number of a `types` case's parts. */
function n(x: RawJson | undefined): number {
  return Number((x as RawNumber).text);
}

function bytesOf(hexText: string): Uint8Array {
  return Uint8Array.from(hexText.match(/../g) ?? [], (h) => parseInt(h, 16));
}

// The `types` cases (spec 2.8) as values of each of JavaScript's own types
// that holds such values. Temporal is the runtime's (npm test runs Node with
// --harmony-temporal).
const NATIVE: Record<string, (of: Record<string, RawJson>) => unknown[]> = {
  date: (of) => [new Temporal.PlainDate(n(of["year"]), n(of["month"]), n(of["day"]))],
  year_month: (of) => [new Temporal.PlainYearMonth(n(of["year"]), n(of["month"]))],
  month_day: (of) => [new Temporal.PlainMonthDay(n(of["month"]), n(of["day"]))],
  digest: (of) => [new q.Digest(bytesOf(of["hex"] as string))],
};

// The types of the `types` cases that JavaScript has no type for.
const NO_TYPE: Record<string, string> = {
  decimal: "JavaScript has no decimal type",
  uuid: "JavaScript has no UUID type: crypto.randomUUID() gives a string",
  path: "JavaScript has no path type",
  ipv4: "JavaScript has no IP address type",
  ipv6: "JavaScript has no IP address type",
  socket_v4: "JavaScript has no socket address type",
  socket_v6: "JavaScript has no socket address type",
};

describe("test vectors", { skip: VECTORS === undefined ? "the test vectors are not present" : false }, () => {
  test("values", () => {
    for (const c of cases("values")) {
      const v = value(c["value"]!);
      assert.equal(hex(q.encoding(v)), c["encoding"], c["name"] as string);
      checkDigests(q.digest(v), c);
    }
  });

  test("types", () => {
    for (const c of cases("types")) {
      const t = c["type"] as string;
      assert.ok((t in NATIVE) !== (t in NO_TYPE), t);
      if (t in NO_TYPE) continue;
      for (const v of NATIVE[t]!(c["of"] as Record<string, RawJson>)) {
        assert.equal(hex(q.encoding(v)), c["encoding"], c["name"] as string);
        checkDigests(q.digest(v), c);
      }
    }
  });

  test("domains", () => {
    for (const c of cases("domains")) {
      const structural = q.digest(value(c["value"]!));
      assert.equal(String(structural), c["structural"]);
      checkDigests(structural.inDomain(c["label"] as string), c);
    }
  });

  // JSON text read by JSON.parse, with no part of quiddity, and the values
  // digested. Cases with these tags (see test-vectors/generate.py) are ones
  // that JavaScript values from JSON.parse cannot represent as spec 2.7
  // reads the text.
  const JS_VALUES_CANNOT: Record<string, string> = {
    "multiset": "JSON.parse keeps the last of repeated member names",
    "inexact-in-float64": "JSON.parse reads every number as binary64, which rounds this integer",
  };
  describe("json, through JavaScript values", () => {
    for (const c of cases("json")) {
      const tag = ((c["tags"] ?? []) as string[]).find((t) => t in JS_VALUES_CANNOT);
      const skip = tag === undefined ? false : `${tag}: ${JS_VALUES_CANNOT[tag]}`;
      test(c["text"] as string, { skip }, () => {
        checkDigests(q.digest(JSON.parse(c["text"] as string)), c);
      });
    }
  });

  test("identities", () => {
    for (const c of cases("identities")) {
      const name = c["name"] as string;
      const identity = q.Identity.fromJson(jsonText(c["identity"]));
      assert.equal(String(q.digest(identity)), c["identity_digest"], name);
      assert.ok(q.Identity.fromJson(identity.toJson()).equals(identity), name);
      assert.ok(q.Identity.fromJson(identity.toJsonText()).equals(identity), name);
      for (const s of c["cases"] as Case[]) {
        const source = JSON.parse(jsonText(s["source"]));
        const where = `${name}: ${jsonText(s["source"])}`;
        if (s["error"] === true) {
          assert.throws(() => identity.digest(source), q.QuiddityError, where);
          continue;
        }
        assert.equal(hex(identity.encoding(source)), s["encoding"], where);
        checkDigests(identity.digest(source), s);
      }
    }
  });

  // A source from the "custom_types" section, each custom value made an
  // instance of a class of its own (see generate.py): the class's static
  // identity is the vector's identity, and the fields are its own properties.
  function customs(s: unknown): unknown {
    if (Array.isArray(s)) return s.map(customs);
    if (s === null || typeof s !== "object") return s;
    const o = s as Record<string, unknown>;
    if (Object.keys(o).length === 1 && "custom" in o) {
      const { identity, fields } = o["custom"] as { identity: unknown; fields: Record<string, unknown> };
      const Custom = class {};
      (Custom as unknown as Record<symbol, unknown>)[q.identity] = q.Identity.fromJson(JSON.stringify(identity));
      return Object.assign(new Custom(), Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, customs(v)])));
    }
    return Object.fromEntries(Object.entries(o).map(([k, v]) => [k, customs(v)]));
  }

  test("custom types", () => {
    for (const c of cases("custom_types")) {
      const name = c["name"] as string;
      const identity = q.Identity.fromJson(jsonText(c["identity"]));
      for (const s of c["cases"] as Case[]) {
        const source = customs(JSON.parse(jsonText(s["source"])));
        const where = `${name}: ${jsonText(s["source"])}`;
        if (s["error"] === true) {
          assert.throws(() => identity.digest(source), q.QuiddityError, where);
          continue;
        }
        assert.equal(hex(identity.encoding(source)), s["encoding"], where);
        checkDigests(identity.digest(source), s);
      }
    }
  });

  test("invalid identities", () => {
    for (const c of cases("invalid_identities")) {
      assert.throws(() => q.Identity.fromJson(jsonText(c["identity"])), q.InvalidIdentity, c["name"] as string);
    }
  });

  test("same identity", () => {
    for (const c of cases("same_identity")) {
      for (const form of c["identities"] as RawJson[]) {
        assert.equal(String(q.digest(q.Identity.fromJson(jsonText(form)))), c["identity_digest"], c["name"] as string);
      }
    }
  });

  test("identity of identities", () => {
    const c = VECTORS!["identity_of_identities"] as Case;
    const meta = q.Identity.fromJson(jsonText(c["identity"]));
    assert.equal(String(q.digest(meta)), c["identity_digest"]);
    // Applied to itself, as an identity, it gives the same digest.
    assert.equal(String(meta.digest(meta.toJson())), c["identity_digest"]);
    for (const i of cases("identities")) {
      const identity = q.Identity.fromJson(jsonText(i["identity"]));
      assert.ok(meta.digest(identity.toJson()).equals(q.digest(identity)));
    }
  });

  test("text forms", () => {
    for (const c of cases("text_forms")) {
      const text = c["text"] as string;
      if (c["valid"] === true) {
        assert.equal(String(q.Digest.parse(text)).toLowerCase(), text.toLowerCase());
      } else {
        assert.throws(() => q.Digest.parse(text), SyntaxError, text);
      }
    }
  });
});
