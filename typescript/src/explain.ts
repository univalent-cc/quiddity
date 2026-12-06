/**
 * An encoding (spec 3) read back and shown as text, to explain a digest.
 *
 * The encoding is what a digest hashes, so showing it shows exactly what
 * counted: fields left out are absent, renamed keys have their new names,
 * quantized values are rounded, and the entries of maps and members of sets
 * are in canonical order. A container's child whose encoding is longer than
 * 32 bytes is written as its digest (spec 3.6): it is shown with that
 * digest, and, if its own encoding is given, its contents. An encoding is
 * read from its last byte backwards, as spec 3.1 makes possible.
 * The text is the same as the Python package's, for the same encoding.
 */

import { hex } from "./model.js";

const T_NULL = 0x01, T_FALSE = 0x02, T_TRUE = 0x03;
const T_INT = 0x10, T_FLOAT = 0x11;
const T_STR = 0x20, T_DIGEST = 0x22;
const T_LIST = 0x30, T_SET = 0x31, T_MAP = 0x32;

const INDENT = "  ";

/** The encodings of children written as their digests, by the digest's hex. */
export type Children = ReadonlyMap<string, Uint8Array>;

/** A value read back from an encoding. */
export type Shown =
  | { kind: "null" }
  | { kind: "bool"; value: boolean }
  | { kind: "int"; value: bigint }
  | { kind: "float"; value: number }
  | { kind: "string"; value: Uint8Array }
  | { kind: "digest"; value: Uint8Array; contents?: Shown }
  | { kind: "list" | "set"; items: Shown[] }
  | { kind: "map"; entries: [Shown, Shown][] };

function u64(e: Uint8Array, end: number): number {
  let n = 0;
  for (let i = end - 8; i < end; i++) n = n * 256 + e[i]!;
  return n;
}

/**
 * The value whose encoding ends at `end`, and where that encoding starts. A
 * child written as its digest has its contents too if `children` has its
 * encoding.
 */
export function parse(e: Uint8Array, end = e.length, children?: Children): [Shown, number] {
  const tag = e[end - 1];
  if (tag === T_NULL) return [{ kind: "null" }, end - 1];
  if (tag === T_FALSE || tag === T_TRUE) return [{ kind: "bool", value: tag === T_TRUE }, end - 1];
  if (tag === T_INT) {
    const start = end - 9 - u64(e, end - 1);
    let n = 0n;
    for (let i = start; i < end - 9; i++) n = (n << 8n) | BigInt(e[i]!);
    const bits = BigInt((end - 9 - start) * 8);
    if (bits > 0n && (e[start]! & 0x80) !== 0) n -= 1n << bits;
    return [{ kind: "int", value: n }, start];
  }
  if (tag === T_FLOAT) {
    const start = end - 9;
    const view = new DataView(e.buffer, e.byteOffset + start, 8);
    return [{ kind: "float", value: view.getFloat64(0) }, start];
  }
  if (tag === T_STR) {
    const start = end - 9 - u64(e, end - 1);
    return [{ kind: "string", value: e.slice(start, end - 9) }, start];
  }
  if (tag === T_DIGEST) {
    const start = end - 33;
    const value = e.slice(start, end - 1);
    const encoding = children?.get(hex(value));
    if (encoding === undefined) return [{ kind: "digest", value }, start];
    return [{ kind: "digest", value, contents: whole(encoding, children) }, start];
  }
  if (tag === T_LIST || tag === T_SET || tag === T_MAP) {
    const count = u64(e, end - 1);
    const items: Shown[] = [];
    let pos = end - 9;
    for (let i = 0; i < (tag === T_MAP ? count * 2 : count); i++) {
      const [item, start] = parse(e, pos, children);
      items.push(item);
      pos = start;
    }
    items.reverse();
    if (tag === T_MAP) {
      const entries: [Shown, Shown][] = [];
      for (let i = 0; i < items.length; i += 2) entries.push([items[i]!, items[i + 1]!]);
      return [{ kind: "map", entries }, pos];
    }
    return [{ kind: tag === T_LIST ? "list" : "set", items }, pos];
  }
  throw new SyntaxError(`not an encoding: tag 0x${(tag ?? 0).toString(16).padStart(2, "0")} at byte ${end - 1}`);
}

/** The one value that `e` encodes. */
function whole(e: Uint8Array, children?: Children): Shown {
  const [v, start] = parse(e, e.length, children);
  if (start !== 0) throw new SyntaxError(`not one encoding: ${start} bytes before it`);
  return v;
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * Bytes as text, if they are UTF-8, lone surrogates allowed (WTF-8, spec
 * 2.3), as Python decodes with "surrogatepass"; otherwise undefined.
 */
function decode(b: Uint8Array): string | undefined {
  let out = "";
  let i = 0;
  while (i < b.length) {
    const c = b[i]!;
    let cp: number;
    let n: number;
    if (c < 0x80) {
      cp = c;
      n = 0;
    } else if (c >= 0xc2 && c < 0xe0) {
      cp = c & 0x1f;
      n = 1;
    } else if (c >= 0xe0 && c < 0xf0) {
      cp = c & 0x0f;
      n = 2;
    } else if (c >= 0xf0 && c < 0xf5) {
      cp = c & 0x07;
      n = 3;
    } else {
      return undefined;
    }
    for (let j = 1; j <= n; j++) {
      const d = b[i + j];
      if (d === undefined || (d & 0xc0) !== 0x80) return undefined;
      cp = (cp << 6) | (d & 0x3f);
    }
    if ((n === 2 && cp < 0x800) || (n === 3 && (cp < 0x10000 || cp > 0x10ffff))) return undefined;
    out += String.fromCodePoint(cp);
    i += n + 1;
  }
  return out;
}

/** A string's bytes: its text, quoted, lone surrogates escaped; or their number and hex. */
function textOf(b: Uint8Array): string {
  const s = decode(b);
  if (s === undefined) return `${count(b.length, "byte", "bytes")} ${Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("")}`;
  let quoted = JSON.stringify(s);
  // JSON.stringify escapes lone surrogates already; this matches its case to Python's.
  quoted = quoted.replace(/\\u(d[89a-f][0-9a-f]{2})/gi, (_m, h: string) => `\\u${h.toLowerCase()}`);
  return quoted;
}

/** A float as Python's repr writes it: the shortest decimal that reads back as it. */
function floatText(x: number): string {
  if (Number.isNaN(x)) return "nan";
  if (x === Infinity) return "inf";
  if (x === -Infinity) return "-inf";
  const [mantissa, exp] = x.toExponential().split("e") as [string, string];
  const negative = mantissa.startsWith("-");
  const digits = mantissa.replace("-", "").replace(".", "");
  const e = Number(exp);
  let body: string;
  if (e >= -4 && e < 16) {
    if (e >= 0) {
      const whole = digits.slice(0, e + 1).padEnd(e + 1, "0");
      const frac = digits.slice(e + 1);
      body = frac ? `${whole}.${frac}` : `${whole}.0`;
    } else {
      body = `0.${"0".repeat(-e - 1)}${digits}`;
    }
  } else {
    const m = digits.length > 1 ? `${digits[0]}.${digits.slice(1)}` : digits;
    body = `${m}e${e < 0 ? "-" : "+"}${String(Math.abs(e)).padStart(2, "0")}`;
  }
  return negative ? `-${body}` : body;
}

function scalar(v: Shown): string | undefined {
  switch (v.kind) {
    case "null":
      return "null";
    case "bool":
      return v.value ? "true" : "false";
    case "int":
      return `integer ${v.value}`;
    case "float":
      return `float ${floatText(v.value)}`;
    case "string": {
      const shown = textOf(v.value);
      return shown.startsWith('"') ? `string ${shown}` : `string, ${shown}`;
    }
    case "digest": {
      if (v.contents === undefined) return `digest sha256:${hex(v.value)}`;
      const shown = scalar(v.contents);
      return shown === undefined ? undefined : `${shown} (digest sha256:${hex(v.value)})`;
    }
    default:
      return undefined;
  }
}

function header(v: Shown): string {
  const oneLine = scalar(v);
  if (oneLine !== undefined) return oneLine;
  if (v.kind === "digest") return `${header(v.contents!)} (digest sha256:${hex(v.value)})`;
  if (v.kind === "list") return `list, ${v.items.length ? count(v.items.length, "item", "items") : "empty"}`;
  if (v.kind === "set") return `set, ${v.items.length ? count(v.items.length, "member", "members") : "empty"}`;
  const n = (v as { entries: unknown[] }).entries.length;
  return `map, ${n ? count(n, "entry", "entries") : "empty"}`;
}

function lines(v: Shown, indent: string, out: string[]): void {
  if (v.kind === "digest" && v.contents !== undefined) {
    lines(v.contents, indent, out);
  } else if (v.kind === "list" || v.kind === "set") {
    for (const item of v.items) {
      out.push(indent + header(item));
      lines(item, indent + INDENT, out);
    }
  } else if (v.kind === "map") {
    for (const [key, value] of v.entries) {
      let shown = scalar(key);
      // Text keys quoted, as JSON writes them.
      if (shown !== undefined && shown.startsWith('string "')) shown = shown.slice("string ".length);
      if (shown !== undefined) {
        out.push(`${indent}${shown}: ${header(value)}`);
        lines(value, indent + INDENT, out);
      } else {
        // A key that is a list, set or map.
        out.push(`${indent}key: ${header(key)}`);
        lines(key, indent + INDENT + INDENT, out);
        out.push(`${indent}value: ${header(value)}`);
        lines(value, indent + INDENT + INDENT, out);
      }
    }
  }
}

/** An encoding as indented text, one value, item, member or entry a line. */
export function show(e: Uint8Array, children?: Children): string {
  const v = whole(e, children);
  const out = [header(v)];
  lines(v, INDENT, out);
  return out.join("\n");
}
