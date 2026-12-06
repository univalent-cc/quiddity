// The examples run, and print what their comments say.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { describe, test } from "node:test";

function run(name: string): string[] {
  const file = new URL(`../examples/${name}`, import.meta.url);
  return execFileSync(process.execPath, [file.pathname], { encoding: "utf8" }).trimEnd().split("\n");
}

describe("examples", () => {
  test("books.ts", () => {
    const [same, json, digest] = run("books.ts");
    assert.equal(same, "true");
    assert.match(json!, /^\{"root":\{"object":/);
    // The identity's digest, which the Python package computes for the same identity.
    assert.equal(digest, "sha256:48b784bdad7b8eab4150a76e9dfaa0796874e3c8f74b670f9bd5297ddb29a11d");
  });

  test("json_identity.ts", () => {
    // The digest the Python package gives the same document under the same identity file.
    assert.deepEqual(run("json_identity.ts"), [
      "true",
      "sha256:fe2905926d82a518638a59bf9dac622deef4f807898b063f28fdcc45be7e6733",
      "true",
    ]);
  });
});
