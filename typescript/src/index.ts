/**
 * Stable, configurable digests that capture the essence of values.
 *
 * A digest is the same in every language that implements quiddity, on every
 * platform, and in every release. Which parts of a value count is an
 * *identity*: built in code with the builders here (`q.object`,
 * `q.objectFor<T>`, …), or read from its JSON form, which every
 * implementation reads and writes.
 *
 * ```ts
 * import * as q from "quiddity";
 *
 * String(q.digest({ title: "Middlemarch", pages: 880 }));
 * // "sha256:…", the same as {pages: 880, title: "Middlemarch"} in any language
 * ```
 *
 * The encoding is specified in `QUIDDITY_SPEC.md`, in the repository at
 * https://github.com/univalent-cc/quiddity.
 *
 * @module
 */

import { Digest } from "./digest.js";
import { show } from "./explain.js";
import { asIdentity } from "./identity.js";
import { Writer, recordingChildren } from "./model.js";
import { staticIdentity, writeJs } from "./value.js";

export { Digest } from "./digest.js";
export { InvalidIdentity, QuiddityError } from "./errors.js";
export { Identity, type IdentityJson, type KindJson } from "./identity.js";
export { identity } from "./value.js";
export {
  type Accepts,
  type DurationSource,
  Field,
  type FieldFor,
  type FieldKind,
  type FieldsFor,
  type Infer,
  type InstantSource,
  Kind,
  type KindLike,
  type ObjectAccepting,
  type ObjectOf,
  type ObjectOptions,
  type OmitCondition,
  Skip,
  type TaggedOptions,
  type TemporalInstantLike,
  type TemporalPlainDateTimeLike,
  type TimeUnit,
  Variant,
  any,
  bool,
  bytes,
  duration,
  instant,
  integer,
  list,
  map,
  null,
  number,
  object,
  objectFor,
  optional,
  path,
  ref,
  set,
  skip,
  string,
  tagged,
  tuple,
  union,
  uuid,
  variant,
} from "./build.js";

/** An identity, or a kind built in code, which is digested as an identity without a domain. */
export type IdentityLike = import("./identity.js").Identity<any, any> | import("./build.js").KindLike;

/**
 * The digest of `value`: under `identity` if one is given, or else as its
 * data-model value, read as its JSON form would be, except where the data
 * model says more than JSON: a `Date` is an instant, the same in any time
 * zone; a `Set` is a set, whose order does not count; a `Uint8Array` is
 * bytes; a `bigint` an exact integer; and `Map` keys keep their types. A
 * class instance is read under its class's static `[quiddity.identity]`, in
 * its domain. Throws a {@link QuiddityError} if the value has no digest.
 */
export function digest(value: unknown, identity?: IdentityLike): Digest {
  if (identity !== undefined) return asIdentity(identity).digest(value);
  const w = new Writer("hash");
  writeJs(value, w);
  const d = new Digest(w.digestBytes());
  const domain = typeof value === "object" && value !== null ? staticIdentity(value)?.instanceDomain : undefined;
  return domain !== undefined ? d.inDomain(domain) : d;
}

/**
 * The encoding (spec 3) of `value`, under `identity` as {@link digest} takes
 * it: the bytes its digest hashes, for tests and other implementations.
 */
export function encoding(value: unknown, identity?: IdentityLike): Uint8Array {
  if (identity !== undefined) return asIdentity(identity).encoding(value);
  const w = new Writer();
  writeJs(value, w);
  return w.done();
}

/**
 * Why `value` has the digest it has, under `identity` as {@link digest}
 * takes it: the digest, its domain if it has one, and the value that was
 * hashed, as text.
 *
 * The value shown is read back from the bytes the digest hashes, so it is
 * exactly what counted: fields left out are absent, renamed keys have their
 * new names, numbers are normalized and quantized values rounded, and the
 * entries of maps and members of sets are in their canonical order (spec
 * 2.5). A value inside a list, set or map whose encoding is longer than 32
 * bytes is hashed as its digest (spec 3.6), which is shown after it. Two
 * values have the same digest when their explanations are the same, and the
 * text is the same in every language that has `explain`.
 *
 * ```ts
 * import * as q from "quiddity";
 *
 * console.log(q.explain({ title: "Dune", pages: 412.0, tags: new Set(["war", "sf"]) }));
 * // digest: sha256:8f86c5140700dbe9bf2849942fd5840d64e0fcc45b7040994e908c564be9b32e
 * // map, 3 entries
 * //   "pages": integer 412
 * //   "tags": set, 2 members
 * //     string "sf"
 * //     string "war"
 * //   "title": string "Dune"
 * ```
 */
export function explain(value: unknown, identity?: IdentityLike): string {
  let domain: string | undefined;
  const [encoded, children] = recordingChildren(() => {
    if (identity !== undefined) {
      const id = asIdentity(identity);
      domain = id.domain;
      return id.encoding(value);
    }
    const w = new Writer();
    writeJs(value, w);
    domain = typeof value === "object" && value !== null ? staticIdentity(value)?.instanceDomain : undefined;
    return w.done();
  });
  const d = Digest.ofEncoding(encoded);
  const lines = [`digest: ${domain !== undefined ? d.inDomain(domain) : d}`];
  if (domain !== undefined) lines.push(`domain: ${domain}`);
  lines.push(show(encoded, children));
  return lines.join("\n");
}
