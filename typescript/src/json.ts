/**
 * Reading an identity's JSON form, and writing JSON.
 *
 * Identities are read with `JSON.parse`, keeping each number's text, which
 * `JSON.parse` gives a reviver: an identity's integers must be written
 * without a fraction or exponent (spec 5.3), which a `number` cannot tell.
 */

export class RawNumber {
  readonly text: string;

  constructor(text: string) {
    this.text = text;
  }

  /** Whether the text has no fraction and no exponent. */
  get isIntegerText(): boolean {
    return !/[.eE]/.test(this.text);
  }
}

/** A JSON value with each number as its text. */
export type RawJson = null | boolean | string | RawNumber | RawJson[] | { [member: string]: RawJson };

const MIN_I64 = -(2n ** 63n);
const MAX_U64 = 2n ** 64n - 1n;

/** The value spec 2.7 gives a JSON number's text: an exact integer, or binary64. */
export function jsonNumber(text: string): number | bigint {
  if (/^-?(0|[1-9][0-9]*)$/.test(text)) {
    const n = BigInt(text);
    if (n >= MIN_I64 && n <= MAX_U64) {
      return n >= BigInt(Number.MIN_SAFE_INTEGER) && n <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(n) : n;
    }
  }
  return Number(text);
}

/**
 * Reads JSON text with `JSON.parse`, keeping each number's text, as an
 * identity's JSON form is read. A repeated member name keeps the last, as
 * `JSON.parse` does.
 */
export function parseRawJson(text: string): RawJson {
  return JSON.parse(text, (_key, value, context?: { source?: string }) => {
    if (typeof value !== "number") return value;
    if (context?.source === undefined) {
      throw new Error("this JavaScript engine's JSON.parse does not give a reviver the source text; quiddity needs Node 22 or later");
    }
    return new RawNumber(context.source);
  }) as RawJson;
}

/**
 * JSON text for a value of plain objects, arrays, strings, booleans, null,
 * finite numbers and bigints, with members in sorted order if `sorted`.
 */
export function jsonText(v: unknown, sorted = false): string {
  if (v === null) return "null";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "bigint") return v.toString();
  if (typeof v === "number") {
    if (!Number.isFinite(v)) throw new TypeError(`${v} is not JSON`);
    return Number.isInteger(v) && Math.abs(v) < 1e21 ? BigInt(v).toString() : String(v);
  }
  if (typeof v === "string") return JSON.stringify(v);
  if (v instanceof RawNumber) return v.text;
  if (Array.isArray(v)) return `[${v.map((x) => jsonText(x, sorted)).join(",")}]`;
  if (typeof v === "object") {
    let keys = Object.keys(v);
    if (sorted) keys = keys.sort(compareCodePoints);
    const record = v as Record<string, unknown>;
    return `{${keys.map((k) => `${JSON.stringify(k)}:${jsonText(record[k], sorted)}`).join(",")}}`;
  }
  throw new TypeError(`a ${typeof v} is not JSON`);
}

/** Strings compared by code point, as Python's `sorted` compares them. */
export function compareCodePoints(a: string, b: string): number {
  const x = [...a];
  const y = [...b];
  const n = Math.min(x.length, y.length);
  for (let i = 0; i < n; i++) {
    const d = x[i]!.codePointAt(0)! - y[i]!.codePointAt(0)!;
    if (d !== 0) return d;
  }
  return x.length - y.length;
}

/** A deep copy of a value of plain objects, arrays and scalars. */
export function copyJson<T>(v: T): T {
  if (Array.isArray(v)) return v.map(copyJson) as T;
  if (typeof v === "object" && v !== null && !(v instanceof RawNumber)) {
    const out: Record<string, unknown> = {};
    for (const [k, x] of Object.entries(v)) {
      Object.defineProperty(out, k, { value: copyJson(x), enumerable: true, writable: true, configurable: true });
    }
    return out as T;
  }
  return v;
}
