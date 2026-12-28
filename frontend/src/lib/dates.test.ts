import { describe, expect, it } from "vitest";
import { firstDay, openAt, pickDay, shownRange, toDate, toDay } from "./dates";

const NONE = { start: "", end: "" };
const APRIL = { start: "2027-04-01", end: "2027-04-08" };

describe("pickDay", () => {
  it("keeps an end that still comes after the new start", () => {
    expect(pickDay(APRIL, "start", "2027-04-03")).toEqual({ start: "2027-04-03", end: APRIL.end });
    expect(pickDay(APRIL, "start", APRIL.end)).toEqual({ start: APRIL.end, end: APRIL.end });
  });

  it("clears an end that would come before the new start", () => {
    expect(pickDay(APRIL, "start", "2027-05-01")).toEqual({ start: "2027-05-01", end: "" });
  });

  it("changes only the end when choosing the end", () => {
    expect(pickDay(APRIL, "end", "2027-04-20")).toEqual({ ...APRIL, end: "2027-04-20" });
  });
});

describe("firstDay", () => {
  it("is the start when choosing the end, and never in the past", () => {
    expect(firstDay(APRIL, "end", "2026-12-29")).toBe(APRIL.start);
    expect(firstDay(APRIL, "end", "2027-04-05")).toBe("2027-04-05");
    expect(firstDay(APRIL, "start", "2026-12-29")).toBe("2026-12-29");
    expect(firstDay(NONE, "end", "2026-12-29")).toBe("2026-12-29");
  });
});

describe("shownRange", () => {
  it("starts with just the first date, then reaches to the day pointed at", () => {
    const started = { start: APRIL.start, end: "" };
    expect(shownRange(started, "end", "")).toEqual({ start: APRIL.start, end: APRIL.start });
    expect(shownRange(started, "end", "2027-04-05")).toEqual({
      start: APRIL.start,
      end: "2027-04-05",
    });
  });

  it("ignores the day pointed at while choosing the start", () => {
    expect(shownRange(APRIL, "start", "2027-04-20")).toEqual(APRIL);
  });

  it("keeps showing the chosen end when the calendar opens on the start", () => {
    expect(shownRange(APRIL, "end", APRIL.start)).toEqual(APRIL);
  });

  it("ignores an end before the start, as another tab can leave behind", () => {
    const start = "2027-05-01";
    expect(shownRange({ start, end: APRIL.end }, "start", "")).toEqual({ start, end: start });
  });
});

it("opens at the start date", () => {
  expect(openAt({ start: APRIL.start, end: "" })).toBe(APRIL.start);
  expect(openAt(APRIL)).toBe(APRIL.start);
  expect(openAt(NONE)).toBe("");
});

it("keeps the same day when turned into a date and back", () => {
  expect(toDay(toDate("2027-03-28")!)).toBe("2027-03-28");
  expect(toDate("")).toBeUndefined();
});
