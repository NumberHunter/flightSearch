import { describe, expect, it } from "vitest";
import type { Place } from "./api";
import { placeLabel, splitPlace, suggestPlaces } from "./places";

const airport = (code: string, city: string, name: string) =>
  ({ type: "airport", code, city, name }) as Place;
const group = (code: string, name: string, airports: string[]) =>
  ({ type: "group", code, name, airports }) as Place;

const PLACES = [
  group("MIL", "Milan", ["BGY", "LIN", "MXP"]),
  airport("BGY", "Orio al Serio (BG)", "Il Caravaggio International Airport"),
  airport("CDG", "Paris (Roissy-en-France, Val-d'Oise)", "Charles de Gaulle International Airport"),
  airport("DUS", "Düsseldorf", "Düsseldorf Airport"),
  airport("LIN", "Segrate (MI)", "Milano Linate Airport"),
  airport("LTN", "Luton, Luton", "London Luton Airport"),
  airport("SOF", "Sofia", "Sofia Airport"),
];
const values = (query: string) => suggestPlaces(PLACES, query).map((place) => place.value);

describe("suggestPlaces", () => {
  it("offers a group, its airports, then nearby", () => {
    expect(values("mil")).toEqual(["MIL", "BGY", "LIN", "BGY+100km"]);
  });

  it("puts an exact code first", () => {
    expect(values("lin")[0]).toBe("LIN");
  });

  it("ignores accents", () => {
    expect(values("dusseldorf")).toContain("DUS");
  });

  it("finds Bergamo, whose official name leaves it out", () => {
    expect(values("bergamo")[0]).toBe("BGY");
  });

  it.each(["", "  ", "zzz"])("finds nothing for %j", (query) => {
    expect(values(query)).toEqual([]);
  });
});

it("labels places, and shows the code until they're loaded", () => {
  const byCode = new Map(PLACES.map((place) => [place.code, place]));
  expect(placeLabel("SOF", byCode)).toBe("Sofia (SOF)");
  expect(placeLabel("MIL", byCode)).toBe("Milan, all airports");
  expect(placeLabel("LTN", byCode)).toBe("London Luton (LTN)");
  expect(placeLabel("BGY", byCode)).toBe("Milan Bergamo (BGY)");
  expect(placeLabel("LIN", byCode)).toBe("Milano Linate, Segrate (LIN)");
  expect(placeLabel("CDG", byCode)).toBe("Charles de Gaulle, Paris (CDG)");
  expect(placeLabel("SOF", new Map())).toBe("SOF");
});

it("splits a nearby search", () => {
  expect(splitPlace("VAR+150km")).toEqual({ code: "VAR", km: 150 });
  expect(splitPlace("VAR")).toEqual({ code: "VAR", km: null });
});
