// Temporal objects (Node 24 with --harmony-temporal, as `npm test` runs).

import assert from "node:assert/strict";
import { describe, test } from "node:test";

import * as q from "../dist/index.js";

const T = (globalThis as { Temporal?: any }).Temporal;

describe("Temporal", () => {
  test("the runtime has Temporal", () => {
    assert.ok(T !== undefined, "run the tests with node --harmony-temporal, as npm test does");
  });

  test("instants, in any time zone", () => {
    const i = T.Instant.from("2024-01-01T00:00:00Z");
    const d = q.digest(new Date("2024-01-01T00:00:00Z"));
    assert.ok(q.digest(i).equals(d));
    assert.ok(q.digest(i.toZonedDateTimeISO("Asia/Tokyo")).equals(d));
    assert.ok(q.instant().digest(i).equals(q.instant().digest("2024-01-01T09:00:00+09:00")));
  });

  test("durations, dates and times", () => {
    assert.ok(q.digest(T.Duration.from("PT1H0.000005S")).equals(q.digest(3_600_000_005_000n)));
    assert.ok(q.duration().digest(T.Duration.from("PT1H30M")).equals(q.duration().digest("PT90M")));
    assert.ok(q.digest(T.PlainDate.from("2024-01-01")).equals(q.digest("2024-01-01")));
    assert.ok(q.digest(T.PlainDateTime.from("2024-01-01T00:00")).equals(q.digest(T.Instant.from("2024-01-01T00:00Z"))));
    assert.ok(q.digest(T.PlainTime.from("09:30:00.5")).equals(q.digest(34_200_500_000_000n)));
    assert.ok(q.instant().digest(T.PlainDateTime.from("2024-01-01T00:00")).equals(q.instant().digest("2024-01-01T00:00:00")));
    assert.ok(q.duration().digest(T.PlainTime.from("01:30")).equals(q.duration().digest("PT90M")));
    assert.ok(q.digest(T.Duration.from("P1M")).equals(q.digest(2_629_746_000_000_000n)));
  });

  test("dates in any calendar, as ISO 8601 text (spec 2.8)", () => {
    const iso = q.digest("2024-01-15");
    assert.ok(q.digest(T.PlainDate.from("2024-01-15")).equals(iso));
    assert.ok(q.digest(T.PlainDate.from("2024-01-15").withCalendar("hebrew")).equals(iso));
    assert.ok(q.digest(T.PlainDate.from("2024-01-15").withCalendar("japanese")).equals(iso));
    assert.ok(q.digest(T.PlainDate.from("+010000-01-01")).equals(q.digest("+010000-01-01")));
    assert.ok(q.digest(T.PlainDate.from("-000001-12-31")).equals(q.digest("-000001-12-31")));
    // Under an identity, as a string source.
    assert.ok(q.string().digest(T.PlainDate.from("2024-01-15").withCalendar("hebrew")).equals(iso));
  });

  test("a year and month, or a month and day, in the ISO 8601 calendar only (spec 2.8)", () => {
    assert.ok(q.digest(T.PlainYearMonth.from("2024-01")).equals(q.digest("2024-01")));
    assert.ok(q.digest(T.PlainMonthDay.from("02-29")).equals(q.digest("02-29")));
    // By their ISO fields: other ways of making them crash Node 24's draft
    // Temporal in the Hebrew calendar.
    const yearMonth = new T.PlainYearMonth(2024, 1, "hebrew", 15);
    const monthDay = new T.PlainMonthDay(1, 15, "hebrew", 2024);
    assert.throws(() => q.digest(yearMonth), q.QuiddityError);
    assert.throws(() => q.digest(monthDay), q.QuiddityError);
    assert.throws(() => q.string().digest(yearMonth), q.QuiddityError);
  });
});
