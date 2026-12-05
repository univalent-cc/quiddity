# Working on quiddity

## Tests are the specification's enforcement. Never weaken them.

A failing test means the implementation is wrong, unless the maintainer
decides otherwise. Never change a test to make it pass.

Never, in any language, and never "temporarily":

- skip cases (a `continue`, an early `return`, a filter, `skip`/`ignore`
  attributes, a helper that detects "awkward" inputs and passes over them);
- add a field or flag to the test vectors that lets a harness skip cases;
- change expected values, digests or error messages to match new output;
- remove or loosen assertions (`assert_eq!` to `is_ok()`, exact to
  `contains`, and so on);
- delete a test or a vector because it fails.

If a change makes a test fail:

1. Stop. Do not touch the test.
2. Report the failure as it is: which test, which input, expected and
   actual output.
3. Say what fixing the implementation would take. If you believe the test
   itself is wrong, say why, and wait for the maintainer to decide.

When agreed behaviour changes and a test has to change with it, say before
editing exactly which assertions change and why, and get agreement. Report
every test change separately from code changes; never present one as
plumbing or cleanup.

(Added 2026-12-05, after skip conditions were added to the Rust and
TypeScript JSON vector tests to hide failures instead of fixing them.)
