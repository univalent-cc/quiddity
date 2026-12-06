/**
 * The encoding of the data model (spec 3), and the few values quiddity holds
 * internally that JavaScript has no type for. Values are written as they are
 * walked (`value.ts`, `apply.ts`), with no data-model value built first. A
 * container writes each child as its contribution (spec 3.6): its encoding
 * if that is at most 32 bytes, otherwise its digest; only a set's or a map's
 * contributions are held, until they are sorted (spec 2.5). A data-model value, as the writer takes it, is one of:
 *
 *     null, boolean          null, boolean
 *     bigint                 integer
 *     number                 float: never a finite integer once normalized
 *     string, Uint8Array     string: text (its WTF-8 bytes) or bytes
 *     Value[]                list
 *     ValueSet               set: order does not count, repeats do
 *     ValueMap               map: a list of [key, value] entries
 *     Instant, Duration      integer nanoseconds, kept apart from integers
 *                            so that identities can accept them as they are
 */

import { Sha256 } from "./sha256.js";

/** A value of the data model (spec 2.1). */
export type Value =
  | null
  | boolean
  | bigint
  | number
  | string
  | Uint8Array
  | Value[]
  | ValueSet
  | ValueMap
  | Instant
  | Duration;

/**
 * A set of the data model: a multiset, whose order does not count (spec
 * 2.1). A JavaScript `Set` is read as one; `ValueSet` can also hold members
 * that are equal, and members that are not JavaScript values.
 */
export class ValueSet {
  readonly items: readonly Value[];

  constructor(items: Iterable<Value>) {
    this.items = [...items];
  }
}

/**
 * A map of the data model: a multiset of entries, whose order does not count
 * (spec 2.1). A JavaScript `Map` or plain object is read as one; `ValueMap`
 * can also hold entries with equal keys.
 */
export class ValueMap {
  readonly entries: readonly (readonly [Value, Value])[];

  constructor(entries: Iterable<readonly [Value, Value]>) {
    this.entries = [...entries];
  }
}

/**
 * An instant: integer nanoseconds since 1970-01-01T00:00:00Z (spec 2.6). A
 * `Date` is read as one, to the millisecond; `Instant` holds nanoseconds.
 */
export class Instant {
  readonly ns: bigint;

  constructor(ns: bigint) {
    this.ns = ns;
  }

  /** The instant of a `Date`, which has millisecond precision. */
  static fromDate(date: Date): Instant {
    const ms = date.getTime();
    if (!Number.isFinite(ms)) throw new RangeError("an invalid Date has no instant");
    return new Instant(BigInt(ms) * 1_000_000n);
  }
}

/** A duration: integer nanoseconds (spec 2.6). */
export class Duration {
  readonly ns: bigint;

  constructor(ns: bigint) {
    this.ns = ns;
  }
}

const T_NULL = 0x01, T_FALSE = 0x02, T_TRUE = 0x03;
const T_INT = 0x10, T_FLOAT = 0x11;
const T_STR = 0x20;
const T_DIGEST = 0x22;
const T_LIST = 0x30, T_SET = 0x31, T_MAP = 0x32;

/**
 * A number as the data model holds it (spec 2.2): a finite number with an
 * integer value is that integer, as a bigint; any other number is a float.
 */
export function normalize(x: number): bigint | number {
  return Number.isInteger(x) ? BigInt(x) : x;
}

/**
 * Text as bytes (spec 2.3): UTF-8, with surrogate pairs combined and each
 * lone surrogate written as UTF-8 would write its code point (WTF-8).
 */
export function wtf8(s: string): Uint8Array {
  const out = new Uint8Array(s.length * 3);
  let n = 0;
  for (let i = 0; i < s.length; i++) {
    let c = s.charCodeAt(i);
    if (c < 0x80) {
      out[n++] = c;
      continue;
    }
    if (c >= 0xd800 && c < 0xdc00 && i + 1 < s.length) {
      const d = s.charCodeAt(i + 1);
      if (d >= 0xdc00 && d < 0xe000) {
        c = 0x10000 + ((c - 0xd800) << 10) + (d - 0xdc00);
        i++;
      }
    }
    if (c < 0x800) {
      out[n++] = 0xc0 | (c >> 6);
      out[n++] = 0x80 | (c & 0x3f);
    } else if (c < 0x10000) {
      out[n++] = 0xe0 | (c >> 12);
      out[n++] = 0x80 | ((c >> 6) & 0x3f);
      out[n++] = 0x80 | (c & 0x3f);
    } else {
      out[n++] = 0xf0 | (c >> 18);
      out[n++] = 0x80 | ((c >> 12) & 0x3f);
      out[n++] = 0x80 | ((c >> 6) & 0x3f);
      out[n++] = 0x80 | (c & 0x3f);
    }
  }
  return out.slice(0, n);
}

/** Minimal two's-complement big-endian bytes of `n` (spec 3.4). */
export function intBytes(n: bigint): Uint8Array {
  // The number of bytes: the least L with -2^(8L-1) <= n < 2^(8L-1).
  const magnitude = n < 0n ? -n - 1n : n;
  const bits = magnitude === 0n ? 0 : magnitude.toString(2).length;
  const length = Math.floor(bits / 8) + 1;
  let u = n < 0n ? (1n << BigInt(length * 8)) + n : n;
  const out = new Uint8Array(length);
  for (let i = length - 1; i >= 0; i--) {
    out[i] = Number(u & 0xffn);
    u >>= 8n;
  }
  return out;
}

/** A container writes a child whose encoding is at most this many bytes as it is, and a longer one as its digest (spec 3.6). */
export const INLINE_MAX = 32;

const VALUE_PREFIX = wtf8("quiddity/1/value");

/**
 * While `explain` encodes a value: the full encoding of each child written
 * as its digest, by the digest's hex, so that it can show what the digest
 * stands for. Undefined when digesting, which holds nothing of the kind.
 */
let recording: Map<string, Uint8Array> | undefined;

/** Runs `f`, recording the full encodings of the children written as their digests. */
export function recordingChildren<T>(f: () => T): [T, Map<string, Uint8Array>] {
  const outer = recording;
  const children = new Map<string, Uint8Array>();
  recording = children;
  try {
    return [f(), children];
  } finally {
    recording = outer;
  }
}

/** Bytes as lower-case hex. */
export function hex(b: Uint8Array): string {
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

function valueHash(): Sha256 {
  const h = new Sha256();
  h.update(VALUE_PREFIX);
  return h;
}

/**
 * Where an encoding is written (spec 3): a buffer, for the bytes themselves;
 * a hash, for a value being digested; or an entry, for a container's child,
 * which holds at most 32 bytes and past that hashes them, holding nothing
 * more (spec 3.6), unless `explain` is recording. A hash and an entry keep a
 * small buffer, so that a long encoding is not hashed a few bytes at a time.
 */
export class Writer {
  private buf: Uint8Array;
  private len = 0;
  private hash: Sha256 | undefined;
  private readonly entry: boolean;
  /** An entry's whole encoding, kept only while `explain` is recording. */
  private readonly full: Writer | undefined;

  constructor(mode: "buffer" | "hash" | "entry" = "buffer") {
    this.entry = mode === "entry";
    this.full = this.entry && recording !== undefined ? new Writer() : undefined;
    this.hash = mode === "hash" ? valueHash() : undefined;
    this.buf = new Uint8Array(mode === "entry" ? INLINE_MAX : 256);
  }

  private room(n: number): void {
    if (this.hash === undefined) {
      if (!this.entry || this.len + n <= INLINE_MAX) {
        if (this.len + n <= this.buf.length) return;
        let size = this.buf.length * 2;
        while (size < this.len + n) size *= 2;
        const next = new Uint8Array(size);
        next.set(this.buf.subarray(0, this.len));
        this.buf = next;
        return;
      }
      // An entry longer than 32 bytes: from here on it is hashed.
      this.hash = valueHash();
      this.hash.update(this.buf.subarray(0, this.len));
      this.len = 0;
      if (this.buf.length < 256) this.buf = new Uint8Array(256);
    }
    if (this.len + n > this.buf.length) {
      this.hash.update(this.buf.subarray(0, this.len));
      this.len = 0;
    }
  }

  byte(b: number): void {
    this.full?.byte(b);
    this.room(1);
    this.buf[this.len++] = b;
  }

  bytes(b: Uint8Array): void {
    this.full?.bytes(b);
    this.room(b.length);
    if (this.hash !== undefined && b.length > this.buf.length) {
      // Too long to keep: hashed where it is, not copied.
      this.hash.update(b);
      return;
    }
    this.buf.set(b, this.len);
    this.len += b.length;
  }

  u64(n: number): void {
    this.full?.u64(n);
    this.room(8);
    const hi = Math.floor(n / 0x100000000);
    const lo = n >>> 0;
    const b = this.buf;
    let i = this.len;
    b[i++] = hi >>> 24; b[i++] = (hi >>> 16) & 0xff; b[i++] = (hi >>> 8) & 0xff; b[i++] = hi & 0xff;
    b[i++] = lo >>> 24; b[i++] = (lo >>> 16) & 0xff; b[i++] = (lo >>> 8) & 0xff; b[i++] = lo & 0xff;
    this.len = i;
  }

  /** The bytes a buffer holds. */
  done(): Uint8Array {
    if (this.hash !== undefined || this.entry) throw new Error("unreachable: done() on a hash or an entry");
    return this.buf.slice(0, this.len);
  }

  /** The bytes a buffer holds, without copying them: a view valid until the writer next writes. */
  view(): Uint8Array {
    if (this.hash !== undefined || this.entry) throw new Error("unreachable: view() on a hash or an entry");
    return this.buf.subarray(0, this.len);
  }

  /** The digest written into a hash: the 32 bytes of S(v) (spec 4.1). */
  digestBytes(): Uint8Array {
    if (this.hash === undefined || this.entry) throw new Error("unreachable: digestBytes() on a buffer or an entry");
    this.hash.update(this.buf.subarray(0, this.len));
    return this.hash.digest();
  }

  /** An entry's contribution C(x) (spec 3.6): its encoding, or its digest and the tag 0x22. */
  contribution(): Uint8Array {
    if (!this.entry) throw new Error("unreachable: contribution() on a buffer or a hash");
    if (this.hash === undefined) return this.buf.slice(0, this.len);
    this.hash.update(this.buf.subarray(0, this.len));
    const d = this.hash.digest();
    if (this.full !== undefined) recording?.set(hex(d), this.full.done());
    const out = new Uint8Array(33);
    out.set(d, 0);
    out[32] = T_DIGEST;
    return out;
  }

  /** An integer (spec 3.4). */
  int(n: bigint): void {
    writeInt(n, this);
  }

  /** A string of bytes (spec 3.5). */
  string(b: Uint8Array): void {
    this.bytes(b);
    this.u64(b.length);
    this.byte(T_STR);
  }

  /** The end of a list of `count` items, written before it (spec 3.6). */
  listEnd(count: number): void {
    this.u64(count);
    this.byte(T_LIST);
  }

  /** A set of members given as contributions, in canonical order (spec 2.5, 3.6). */
  set(members: Uint8Array[]): void {
    members.sort(compareBytes);
    for (const m of members) this.bytes(m);
    this.u64(members.length);
    this.byte(T_SET);
  }

  /** A map of entries given as contributions, in canonical order: by key, then value (spec 2.5, 3.7). */
  map(entries: (readonly [Uint8Array, Uint8Array])[]): void {
    entries.sort((a, b) => compareBytes(a[0], b[0]) || compareBytes(a[1], b[1]));
    for (const [k, x] of entries) {
      this.bytes(k);
      this.bytes(x);
    }
    this.u64(entries.length);
    this.byte(T_MAP);
  }
}

/** The contribution C(x) of what `write` writes: how a container writes its child (spec 3.6). */
export function contributionOf(write: (w: Writer) => void): Uint8Array {
  const w = new Writer("entry");
  write(w);
  return w.contribution();
}

/** The encoding of null. */
export const NULL_ENCODING = new Uint8Array([T_NULL]);

/**
 * Whether a field whose value's contribution is `c` is left out: null when
 * `none`, or empty when `empty`. Both encodings are short, so their
 * contributions are the encodings themselves.
 */
export function omitted(c: Uint8Array, none: boolean, empty: boolean): boolean {
  return (none && isNullEncoding(c)) || (empty && isEmptyEncoding(c));
}

/** Whether `e` encodes null. */
export function isNullEncoding(e: Uint8Array): boolean {
  return e.length === 1 && e[0] === T_NULL;
}

/** Whether `e` encodes an empty string, list, set or map: a zero length or count, then its tag. */
export function isEmptyEncoding(e: Uint8Array): boolean {
  if (e.length !== 9) return false;
  for (let i = 0; i < 8; i++) if (e[i] !== 0) return false;
  return e[8] === T_STR || e[8] === T_LIST || e[8] === T_SET || e[8] === T_MAP;
}

/** Byte strings compared lexicographically (spec 2.5). */
export function compareBytes(a: Uint8Array, b: Uint8Array): number {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    if (a[i] !== b[i]) return a[i]! - b[i]!;
  }
  return a.length - b.length;
}

const floatView = new DataView(new ArrayBuffer(8));

/** The encoding E(v) of a data-model value (spec 3). */
export function encode(v: Value): Uint8Array {
  const w = new Writer();
  writeValue(v, w);
  return w.done();
}

/** The contribution C(v) of a data-model value (spec 3.6). */
export function contribution(v: Value): Uint8Array {
  return contributionOf((w) => writeValue(v, w));
}

/** Appends the encoding of a data-model value. */
export function writeValue(v: Value, w: Writer): void {
  if (v === null) {
    w.byte(T_NULL);
  } else if (typeof v === "boolean") {
    w.byte(v ? T_TRUE : T_FALSE);
  } else if (typeof v === "bigint") {
    writeInt(v, w);
  } else if (typeof v === "number") {
    if (Number.isInteger(v)) {
      writeInt(BigInt(v), w);
      return;
    }
    if (Number.isNaN(v)) {
      w.bytes(CANONICAL_NAN);
    } else {
      floatView.setFloat64(0, v);
      w.bytes(new Uint8Array(floatView.buffer.slice(0)));
    }
    w.byte(T_FLOAT);
  } else if (typeof v === "string") {
    w.string(wtf8(v));
  } else if (v instanceof Uint8Array) {
    w.string(v);
  } else if (Array.isArray(v)) {
    for (const item of v) w.bytes(contribution(item));
    w.listEnd(v.length);
  } else if (v instanceof ValueSet) {
    w.set(v.items.map(contribution));
  } else if (v instanceof ValueMap) {
    w.map(v.entries.map(([k, x]) => [contribution(k), contribution(x)] as const));
  } else if (v instanceof Instant || v instanceof Duration) {
    writeInt(v.ns, w);
  } else {
    throw new TypeError(`not a data-model value: ${String(v)}`);
  }
}

const CANONICAL_NAN = new Uint8Array([0x7f, 0xf8, 0, 0, 0, 0, 0, 0]);

function writeInt(n: bigint, w: Writer): void {
  const b = intBytes(n);
  w.bytes(b);
  w.u64(b.length);
  w.byte(T_INT);
}
