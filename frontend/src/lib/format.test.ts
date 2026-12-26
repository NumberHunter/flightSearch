import { describe, expect, it } from "vitest";
import type { Leg, SearchResult, Total, Trip } from "./api";
import {
  airportChanges,
  explainNoTrips,
  formatAge,
  formatDay,
  formatDuration,
  formatPrice,
  formatStops,
  formatTime,
  formatTotal,
  landsNextDay,
} from "./format";

const euros = (amount: string) => ({ amount, currency: "EUR" });
const total = (values: Partial<Total>): Total => ({
  euros: null,
  unconverted: [],
  is_estimate: false,
  check_price: false,
  ...values,
});
const leg = (values: Partial<Leg>) =>
  ({
    origin: "SOF",
    destination: "STN",
    departure: "2027-01-25T22:00:00+02:00",
    arrival: "2027-01-25T23:20:00+00:00",
    price: euros("29.99"),
    price_confidence: "exact",
    ...values,
  }) as Leg;

describe("formatTotal", () => {
  it.each([
    [total({ euros: euros("19.9") }), "€19.90"],
    [total({ euros: euros("84.64"), is_estimate: true }), "About €84.64"],
    [total({ euros: euros("20"), check_price: true }), "€20.00 + check price"],
    [total({ check_price: true }), "Check price"],
    [total({ euros: euros("20"), unconverted: [{ amount: "42.99", currency: "GBP" }] }), "€20.00 + £42.99"],
  ])("%#: %s", (value, text) => {
    expect(formatTotal(value)).toBe(text);
  });
});

it("never shows a missing price as zero", () => {
  expect(formatPrice(leg({ price: null, price_confidence: "check" }))).toBe("Check price");
  expect(formatPrice(leg({}))).toBe("€29.99");
});

it("shows the airport's local time in any browser time zone", () => {
  expect(new Date().getTimezoneOffset()).not.toBe(0); // the test really runs in another zone
  expect(formatDay(leg({}).departure)).toBe("Mon 25 Jan 2027");
  expect(formatTime(leg({}).departure)).toBe("22:00");
  expect(landsNextDay(leg({}))).toBe(false);
  expect(landsNextDay(leg({ arrival: "2027-01-26T00:25:00+00:00" }))).toBe(true);
});

it("formats durations and ages", () => {
  expect(formatDuration(200)).toBe("3 h 20 min");
  expect(formatDuration(120)).toBe("2 h");
  expect(formatAge(20_000)).toBe("just now");
  expect(formatAge(15 * 60_000)).toBe("15 min ago");
  expect(formatAge(125 * 60_000)).toBe("2 h ago");
});

describe("airportChanges", () => {
  const trip = (back: Partial<Leg> | null) =>
    ({ outbound: { legs: [leg({})] }, inbound: back && { legs: [leg(back)] } }) as Trip;

  it("says nothing for the same airports or one way", () => {
    expect(airportChanges(trip({ origin: "STN", destination: "SOF" }), String)).toEqual([]);
    expect(airportChanges(trip(null), String)).toEqual([]);
  });

  it("spells out a change at either end", () => {
    expect(airportChanges(trip({ origin: "LTN", destination: "VAR" }), String)).toEqual([
      "Leaves from SOF, returns to VAR",
      "Lands at STN, flies back from LTN",
    ]);
  });
});

it("says which direction has a stop", () => {
  const trip = (out: number, back: number | null) =>
    ({ outbound: { stops: out }, inbound: back === null ? null : { stops: back } }) as Trip;
  expect(formatStops(trip(0, 0))).toBe("direct");
  expect(formatStops(trip(1, null))).toBe("1 stop");
  expect(formatStops(trip(1, 0))).toBe("1 stop out, direct back");
});

it("tells apart no route, no dates and unchecked airlines", () => {
  const result = (routes: number, failed: boolean) =>
    ({ airlines: [{ routes: Array(routes).fill({}), failed }, { routes: [], failed: false }] }) as unknown as SearchResult;
  expect(explainNoTrips(result(1, false), false)).toContain("none that fit these dates");
  expect(explainNoTrips(result(0, false), false)).toContain("None of the airlines flies direct");
  expect(explainNoTrips(result(0, false), true)).toContain("or connections fit");
  expect(explainNoTrips(result(0, true), false)).toContain("that could be checked");
});
