/**
 * JavaScript values written in the encoding of the data model (spec 2, 3),
 * as `history/TYPESCRIPT.md` (TS3) maps them, and as source values (spec 5.2)
 * for identities.
 *
 * A value is written as it is walked, with no data-model value built first;
 * only the encoded entries of a map and members of a set are held, until
 * they are sorted (spec 2.5).
 */

import { Digest } from "./digest.js";
import { QuiddityError } from "./errors.js";
import { Duration, Instant, ValueMap, ValueSet, Writer, contribution, contributionOf, writeValue, wtf8 } from "./model.js";

/**
 * The key of a class's static identity: a class with
 * `static [quiddity.identity] = …` is digested under that identity, an
 * `Identity` or a kind built with quiddity's builders.
 */
export const identity: unique symbol = Symbol.for("quiddity.identity");

/** What a class's static identity provides: writing an instance, and its domain. */
export interface ReadsInstances {
  writeInstance(x: object, w: Writer, path: string): void;
  readonly instanceDomain: string | undefined;
}

/** The static identity of `x`'s class, if it has one. */
export function staticIdentity(x: object): ReadsInstances | undefined {
  const ctor = (x as { constructor?: unknown }).constructor;
  if (typeof ctor !== "function" || ctor === Object) return undefined;
  const found = (ctor as unknown as Record<symbol, unknown>)[identity];
  if (found === undefined) return undefined;
  const reader = (found as { [READER]?: () => ReadsInstances })[READER];
  if (typeof reader !== "function") {
    throw new QuiddityError(`the static [quiddity.identity] of ${ctor.name} is not an identity or a kind`);
  }
  return reader.call(found);
}

/** The method by which an `Identity` or a kind gives the reader of a static identity. */
export const READER: unique symbol = Symbol("quiddity.reader");

/** The name of `x`'s type, for messages. */
export function typeName(x: unknown): string {
  if (x === null) return "null";
  if (typeof x !== "object") return typeof x;
  const tag = (x as { [Symbol.toStringTag]?: unknown })[Symbol.toStringTag];
  if (typeof tag === "string") return tag;
  const ctor = (x as { constructor?: { name?: unknown } }).constructor;
  return typeof ctor?.name === "string" && ctor.name ? ctor.name : "object";
}

/** Whether `x` is a plain object: made by `{}`, `Object.create(null)` or `JSON.parse`. */
export function isPlainObject(x: object): boolean {
  const proto = Object.getPrototypeOf(x);
  return proto === null || proto === Object.prototype;
}

/** The kind of Temporal object `x` is, if it is one: `"Instant"`, `"Duration"`, …. */
export function temporalKind(x: object): string | undefined {
  const tag = (x as { [Symbol.toStringTag]?: unknown })[Symbol.toStringTag];
  return typeof tag === "string" && tag.startsWith("Temporal.") ? tag.slice(9) : undefined;
}

interface TemporalDuration {
  years: number; months: number; weeks: number; days: number;
  hours: number; minutes: number; seconds: number;
  milliseconds: number; microseconds: number; nanoseconds: number;
}

/**
 * A `Temporal.Duration` as integer nanoseconds: weeks of 7 days, days of
 * 86 400 seconds, months of 2 629 746 seconds and years of 12 months, the
 * mean Gregorian month and year.
 */
export function temporalDurationNs(d: TemporalDuration): bigint {
  const b = (n: number) => BigInt(n);
  return (
    ((b(d.years) * 12n + b(d.months)) * 2_629_746n +
      (b(d.weeks) * 7n + b(d.days)) * 86_400n +
      b(d.hours) * 3_600n +
      b(d.minutes) * 60n +
      b(d.seconds)) *
      1_000_000_000n +
    b(d.milliseconds) * 1_000_000n +
    b(d.microseconds) * 1_000n +
    b(d.nanoseconds)
  );
}

/**
 * A `Temporal.PlainDate`, `PlainYearMonth` or `PlainMonthDay` as its text in
 * the ISO 8601 calendar (spec 2.8): a date in another calendar is the same
 * day, written without the calendar; a year and month or a month and day in
 * another calendar, whose months are not ISO months, is an error.
 */
export function temporalDateText(x: object, kind: string, path: string): string {
  const t = x as {
    calendarId?: string;
    calendar?: { id?: string };
    toString(options?: { calendarName: "never" }): string;
  };
  // `calendarId` in Temporal as standardized; `calendar.id` in earlier
  // drafts, which Node 24's --harmony-temporal implements.
  const calendar = t.calendarId ?? t.calendar?.id ?? String(t.calendar);
  if (kind !== "PlainDate" && calendar !== "iso8601") {
    throw new QuiddityError(
      `a Temporal.${kind} in the ${calendar} calendar has no ISO 8601 text (spec 2.8)`, path,
    );
  }
  return t.toString({ calendarName: "never" });
}

/** A `Temporal.PlainDateTime` as the instant it would be in UTC (spec 2.6). */
export function plainDateTimeNs(d: { toZonedDateTime(timeZone: string): { epochNanoseconds: bigint } }): bigint {
  return d.toZonedDateTime("UTC").epochNanoseconds;
}

interface TemporalPlainTime {
  hour: number; minute: number; second: number;
  millisecond: number; microsecond: number; nanosecond: number;
}

/** A `Temporal.PlainTime` as integer nanoseconds since midnight (spec 2.6). */
export function plainTimeNs(t: TemporalPlainTime): bigint {
  const b = (n: number) => BigInt(n);
  return (
    (b(t.hour) * 3_600n + b(t.minute) * 60n + b(t.second)) * 1_000_000_000n +
    b(t.millisecond) * 1_000_000n +
    b(t.microsecond) * 1_000n +
    b(t.nanosecond)
  );
}

/** The instant of a `Date`, or an error if it is invalid. */
export function dateNs(d: Date, path: string): bigint {
  const ms = d.getTime();
  if (!Number.isFinite(ms)) throw new QuiddityError("an invalid Date has no instant", path);
  return BigInt(ms) * 1_000_000n;
}

/** The path of the member or entry with key `key` inside `path`. */
export function keyPath(path: string, key: unknown): string {
  return typeof key === "string" ? `${path}.${key}` : `${path}[${typeof key === "bigint" ? key : String(key)}]`;
}

/**
 * Appends the encoding of `x` to `w`, or throws a {@link QuiddityError} if it
 * has no data-model value. A class with a static identity is written under it.
 */
export function writeJs(x: unknown, w: Writer, path = "$", active = new Set<object>()): void {
  switch (typeof x) {
    case "boolean":
    case "bigint":
    case "string":
    case "number":
      writeValue(x, w);
      return;
    case "undefined":
      throw new QuiddityError("undefined has no data-model value", path);
    case "object":
      if (x === null) {
        writeValue(null, w);
        return;
      }
      break;
    default:
      throw new QuiddityError(`a ${typeof x} has no data-model value`, path);
  }
  if (active.has(x)) throw new QuiddityError("the value contains itself", path);
  active.add(x);
  try {
    writeObject(x, w, path, active);
  } finally {
    active.delete(x);
  }
}

/** The encoding of `x`, as {@link writeJs} writes it. */
export function encodeJs(x: unknown, path = "$", active = new Set<object>()): Uint8Array {
  const w = new Writer();
  writeJs(x, w, path, active);
  return w.done();
}

/** The contribution C(x) of `x`: how a container writes its child (spec 3.6). */
export function contributionJs(x: unknown, path: string, active: Set<object>): Uint8Array {
  return contributionOf((w) => writeJs(x, w, path, active));
}

function writeObject(x: object, w: Writer, path: string, active: Set<object>): void {
  if (Array.isArray(x)) {
    for (let i = 0; i < x.length; i++) w.bytes(contributionJs(x[i], `${path}[${i}]`, active));
    w.listEnd(x.length);
    return;
  }
  if (isPlainObject(x)) {
    const entries: [Uint8Array, Uint8Array][] = [];
    for (const [k, v] of Object.entries(x)) {
      // As JSON.stringify writes it: a member whose value is undefined is absent.
      if (v !== undefined) entries.push([contribution(k), contributionJs(v, keyPath(path, k), active)]);
    }
    w.map(entries);
    return;
  }
  if (x instanceof Uint8Array) return w.string(x);
  if (x instanceof ArrayBuffer) return w.string(new Uint8Array(x));
  if (x instanceof DataView) return w.string(new Uint8Array(x.buffer, x.byteOffset, x.byteLength));
  if (x instanceof Set) {
    w.set([...x].map((item) => contributionJs(item, `${path}[]`, active)));
    return;
  }
  if (x instanceof Map) {
    // Keys that are distinct here but the same data-model value, as 1 and 1n
    // are, are kept as entries with equal keys (spec 2.1).
    const entries: [Uint8Array, Uint8Array][] = [];
    for (const [k, v] of x) entries.push([contributionJs(k, path, active), contributionJs(v, keyPath(path, k), active)]);
    w.map(entries);
    return;
  }
  if (x instanceof Date) return w.int(dateNs(x, path));
  if (x instanceof ValueSet || x instanceof ValueMap || x instanceof Instant || x instanceof Duration) {
    return writeValue(x, w);
  }
  if (x instanceof Digest) return w.string(wtf8(x.toString()));
  if (typeName(x) === "URL") return w.string(wtf8((x as { href: string }).href));
  const temporal = temporalKind(x);
  if (temporal !== undefined) return writeTemporal(x, temporal, w, path);
  const own = staticIdentity(x);
  if (own !== undefined) return own.writeInstance(x, w, path);
  if (ArrayBuffer.isView(x)) {
    throw new QuiddityError(`a ${typeName(x)} has no data-model value: its bytes depend on the platform's byte order; use a Uint8Array`, path);
  }
  throw new QuiddityError(
    `a ${typeName(x)} has no data-model value; give its class a static [quiddity.identity]`,
    path,
  );
}

function writeTemporal(x: object, kind: string, w: Writer, path: string): void {
  switch (kind) {
    case "Instant":
    case "ZonedDateTime":
      return w.int((x as { epochNanoseconds: bigint }).epochNanoseconds);
    case "PlainDateTime":
      return w.int(plainDateTimeNs(x as Parameters<typeof plainDateTimeNs>[0]));
    case "Duration":
      return w.int(temporalDurationNs(x as TemporalDuration));
    case "PlainTime":
      return w.int(plainTimeNs(x as TemporalPlainTime));
    case "PlainDate":
    case "PlainYearMonth":
    case "PlainMonthDay":
      return w.string(wtf8(temporalDateText(x, kind, path)));
    default:
      throw new QuiddityError(`a Temporal.${kind} has no data-model value`, path);
  }
}
