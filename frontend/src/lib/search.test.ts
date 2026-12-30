import { describe, expect, it } from "vitest";
import { EMPTY_FORM, findErrors, fromParams, type SearchForm, toParams, toRequest } from "./search";

const PLACES = { from: ["VAR", "SOF+150km"], to: ["LON"] };
const flexible: SearchForm = { ...EMPTY_FORM, ...PLACES, depart: "2027-01-01", until: "2027-01-31" };
const BACK: SearchForm = {
  ...flexible,
  returnFrom: "2027-02-10",
  returnUntil: "2027-02-20",
  minNights: "",
  maxNights: "",
};
const exact: SearchForm = { ...EMPTY_FORM, ...PLACES, tab: "exact", depart: "2027-01-20" };
const beThere: SearchForm = { ...EMPTY_FORM, ...PLACES, tab: "be_there_on", beThere: "2027-01-23" };

describe("the address", () => {
  it.each([
    ["flexible", flexible],
    ["one way", { ...flexible, oneWay: true }],
    ["return dates", { ...flexible, returnFrom: "2027-01-10", returnUntil: "2027-01-20" }],
    ["return dates without nights", BACK],
    ["exact", { ...exact, returnOn: "2027-01-25" }],
    ["exact one way", exact],
    [
      "with stops",
      { ...flexible, stops: true, minWait: "1.5", maxWait: "6", overnight: false },
    ],
    ["be there on", { ...beThere, sameAirports: true }],
  ])("brings back the same search: %s", (_, form) => {
    const params = new URLSearchParams(toParams(form).toString());
    expect(fromParams(params)).toEqual(form);
  });

  it("leaves out fields the tab doesn't use", () => {
    const params = toParams({ ...exact, until: "2027-02-01", beThere: "2027-03-01" });
    expect([...params.keys()]).toEqual(["type", "from", "to", "depart"]);
  });

  it.each(["", "type=nonsense"])("has no search in it: %j", (query) => {
    expect(fromParams(new URLSearchParams(query))).toBeNull();
  });
});

describe("findErrors", () => {
  it("accepts complete searches", () => {
    for (const form of [flexible, exact, beThere, BACK]) expect(findErrors(form)).toEqual({});
  });

  it("asks for everything that's missing", () => {
    expect(Object.keys(findErrors(EMPTY_FORM))).toEqual(["from", "to", "depart", "until"]);
  });

  it.each<[Partial<SearchForm>, keyof SearchForm]>([
    [{ tab: "exact", returnOn: "2026-12-31" }, "returnOn"],
    [{ until: "2026-12-31" }, "until"],
    [{ minNights: "", maxNights: "" }, "minNights"],
    [{ returnFrom: "2027-01-10" }, "returnUntil"],
    [{ returnUntil: "2027-01-10" }, "returnFrom"],
    [{ returnFrom: "2027-01-10", returnUntil: "2027-01-09" }, "returnUntil"],
    [{ returnFrom: "2026-12-01", returnUntil: "2026-12-31" }, "returnUntil"],
    [{ returnFrom: "2027-01-02", returnUntil: "2027-01-03" }, "returnUntil"], // 3 nights
    [{ returnFrom: "2027-02-09", returnUntil: "2027-02-20" }, "returnFrom"], // 7 nights
    [{ minNights: "8" }, "maxNights"],
    [{ minNights: "" }, "minNights"],
    [{ maxNights: "2.5" }, "maxNights"],
    [{ stops: true, minWait: "0.2" }, "minWait"],
    [{ stops: true, maxWait: "72" }, "maxWait"],
    [{ stops: true, minWait: "5", maxWait: "5" }, "maxWait"],
    [{ tab: "be_there_on", beThere: "2027-01-23", minNights: "1", maxNights: "1" }, "maxNights"],
  ])("rejects %j", (change, field) => {
    expect(Object.keys(findErrors({ ...flexible, ...change }))).toEqual([field]);
  });

  it("allows return dates that only just fit the nights", () => {
    const early = { returnFrom: "2027-01-02", returnUntil: "2027-01-04" };
    const late = { returnFrom: "2027-02-08", returnUntil: "2027-02-20" };
    for (const dates of [early, late]) expect(findErrors({ ...flexible, ...dates })).toEqual({});
  });

  it("ignores nights for a one-way trip", () => {
    expect(findErrors({ ...flexible, oneWay: true, minNights: "" })).toEqual({});
  });
});

describe("toRequest", () => {
  it("builds each kind of search", () => {
    expect(toRequest(flexible)).toEqual({
      origin: ["VAR", "SOF+150km"],
      destination: ["LON"],
      dates: {
        type: "flexible",
        depart: { start: "2027-01-01", end: "2027-01-31" },
        stay: { min_nights: 3, max_nights: 7 },
        return: null,
      },
      same_airports: false,
      max_stops: 0,
    });
    expect(toRequest(exact).dates).toEqual({ type: "exact", depart: "2027-01-20", return: null });
    expect(toRequest(beThere).dates).toEqual({
      type: "be_there_on",
      date: "2027-01-23",
      stay: { min_nights: 3, max_nights: 7 },
    });
  });

  it("asks for stops with their limits", () => {
    const form = { ...flexible, stops: true, minWait: "1.5", overnight: false };
    expect(toRequest(form)).toMatchObject({
      max_stops: 1,
      connection: { min_hours: 1.5, max_hours: 24, overnight: false },
    });
  });

  it("sends return dates with or without nights", () => {
    const back = { start: "2027-02-10", end: "2027-02-20" };
    expect(toRequest(BACK).dates).toMatchObject({ stay: null, return: back });
    expect(toRequest({ ...BACK, minNights: "3", maxNights: "20" }).dates).toMatchObject({
      stay: { min_nights: 3, max_nights: 20 },
      return: back,
    });
  });

  it("has no stay or return for a one-way trip", () => {
    const dates = { stay: null, return: null };
    expect(toRequest({ ...BACK, minNights: "3", oneWay: true }).dates).toMatchObject(dates);
  });
});
