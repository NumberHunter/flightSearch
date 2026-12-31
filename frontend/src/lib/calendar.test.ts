import { describe, expect, it } from "vitest";
import type { Calendar } from "./api";
import {
  calendarMonths,
  dayPrices,
  levelLimits,
  levelOf,
  monthGrid,
  stayLengths,
  tripsOn,
} from "./calendar";
import { toDay } from "./dates";

const trip = (euros: string, outbound = 0, inbound: number | null = 0) => ({
  outbound,
  inbound,
  euros,
  is_estimate: false,
});
const cell = (day: string, nights: number | null, ...prices: string[]) => ({
  day,
  nights,
  trips: prices.map((euros) => trip(euros)),
});
const calendar = (...cells: Calendar["cells"]) =>
  ({ outbound: ["out 0", "out 1"], inbound: ["back 0", "back 1"], cells }) as unknown as Calendar;

const FEBRUARY = calendar(
  cell("2027-02-01", 3, "60.00"),
  cell("2027-02-01", 4, "45.50", "100.00"),
  cell("2027-02-02", 3, "80.00"),
);

describe("dayPrices", () => {
  it("shows the best length of stay for each day", () => {
    expect([...dayPrices(FEBRUARY, null).values()]).toEqual([
      { day: "2027-02-01", nights: 4, euros: 45.5 },
      { day: "2027-02-02", nights: 3, euros: 80 },
    ]);
  });

  it("can be limited to one length of stay", () => {
    expect([...dayPrices(FEBRUARY, 4).keys()]).toEqual(["2027-02-01"]);
  });

  it("compares prices as numbers", () => {
    const prices = dayPrices(calendar(cell("2027-02-01", 2, "100.00"), cell("2027-02-01", 3, "9.00")), null);
    expect(prices.get("2027-02-01")?.euros).toBe(9);
  });
});

describe("stayLengths", () => {
  it("lists each once", () => expect(stayLengths(FEBRUARY)).toEqual([3, 4]));
  it("is empty for one-way trips", () =>
    expect(stayLengths(calendar(cell("2027-02-01", null, "20.00")))).toEqual([]));
});

describe("levels", () => {
  it("split the prices evenly", () => {
    const days = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100].map((euros, index) =>
      cell(`2027-02-${10 + index}`, 3, `${euros}.00`),
    );
    const limits = levelLimits(calendar(...days));
    expect([10, 30, 50, 70, 100].map((euros) => levelOf(euros, limits))).toEqual([0, 1, 2, 3, 4]);
  });

  it("make a single price the cheapest colour", () => {
    expect(levelOf(20, levelLimits(calendar(cell("2027-02-01", 3, "20.00"))))).toBe(0);
  });

  it("make the only two prices the cheapest and the most expensive", () => {
    const limits = levelLimits(calendar(cell("2027-02-01", 3, "20.00"), cell("2027-02-02", 3, "90.00")));
    expect([levelOf(20, limits), levelOf(90, limits)]).toEqual([0, 4]);
  });
});

describe("months", () => {
  it("run from the first trip to the last, over the new year", () => {
    const months = calendarMonths(calendar(cell("2026-12-30", 3, "1"), cell("2027-02-01", 3, "1")));
    expect(months.map(toDay)).toEqual(["2026-12-01", "2027-01-01", "2027-02-01"]);
  });

  it("start on the right weekday", () => {
    // 1 August 2027 is a Sunday.
    const grid = monthGrid(new Date(2027, 7, 1));
    expect(grid.indexOf("2027-08-01")).toBe(6);
    expect(grid).toHaveLength(6 + 31);
  });
});

describe("tripsOn", () => {
  it("puts a day's trips together, cheapest first", () => {
    const trips = tripsOn(FEBRUARY, "2027-02-01", null);
    expect(trips.map((found) => [found.nights, found.total.euros?.amount])).toEqual([
      [4, "45.50"],
      [3, "60.00"],
      [4, "100.00"],
    ]);
  });

  it("looks up the journeys", () => {
    const only = { day: "2027-02-01", nights: 3, trips: [trip("20.00", 1, 0)] };
    expect(tripsOn(calendar(only), "2027-02-01", 3)[0]).toMatchObject({
      outbound: "out 1",
      inbound: "back 0",
    });
    const oneWay = { day: "2027-02-01", nights: null, trips: [trip("20.00", 0, null)] };
    expect(tripsOn(calendar(oneWay), "2027-02-01", null)[0].inbound).toBeNull();
  });
});
