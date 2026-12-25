/** Finding places as you type, and the text the API uses for them: SOF, LON, VAR+150km. */

import type { Place } from "./api";

export const NEARBY_KM = [50, 100, 150, 200, 300, 500];
const DEFAULT_KM = 100;
const MAX_SUGGESTIONS = 8;

export interface Suggestion {
  value: string;
  label: string;
  hint: string;
}

/** Splits VAR+150km into its airport and distance. */
export function splitPlace(value: string): { code: string; km: number | null } {
  const match = /^(\w+)\+([\d.]+)(?:km)?$/i.exec(value);
  return match ? { code: match[1], km: Number(match[2]) } : { code: value, km: null };
}

export const withDistance = (code: string, km: number | null) =>
  km === null ? code : `${code}+${km}km`;

/** Airports whose official name isn't the one people know them by. */
const USUAL_NAMES: Record<string, string> = { BGY: "Milan Bergamo" };

/** London Luton, from "London Luton Airport" in "Luton, Luton". */
function airportName(airport: Place): string {
  const usual = USUAL_NAMES[airport.code];
  if (usual) return usual;
  const name = airport.name.replace(/( International)?( Airport)?$/i, "");
  // Without the region, as in "Paris (Orly, Val-de-Marne)" or "London, Essex".
  const city = (airport.city ?? "").replace(/\s*[(,].*$/, "");
  return simplify(name).includes(simplify(city)) ? name : `${name}, ${city}`;
}

/** Sofia (SOF), or London, all airports. The code alone while places are loading. */
export function placeLabel(code: string, places: ReadonlyMap<string, Place>): string {
  const place = places.get(code);
  if (place === undefined) return code;
  return place.type === "group" ? `${place.name}, all airports` : `${airportName(place)} (${code})`;
}

/** Best matches first: codes, then groups, then airports, by how the name starts. */
export function suggestPlaces(places: readonly Place[], query: string): Suggestion[] {
  const text = simplify(query);
  if (text === "") return [];

  const groups = places.filter((place) => place.type === "group" && rank(place, text) < NO_MATCH);
  const inGroups = new Set(groups.flatMap((group) => group.airports ?? []));
  const matches = places
    // A group's own airports follow it, even without its name (Beauvais for Paris).
    .map((place) => ({ place, rank: inGroups.has(place.code) ? 2 : rank(place, text) }))
    .filter((match) => match.rank < NO_MATCH)
    .sort((a, b) => a.rank - b.rank || a.place.name.localeCompare(b.place.name))
    .slice(0, MAX_SUGGESTIONS)
    .map((match) => match.place);

  const suggestions = matches.map(toSuggestion);
  const airport = matches.find((place) => place.type === "airport");
  if (airport !== undefined) {
    suggestions.push({
      value: withDistance(airport.code, DEFAULT_KM),
      label: `${airportName(airport)} and nearby`,
      hint: `within ${DEFAULT_KM} km`,
    });
  }
  return suggestions;
}

const NO_MATCH = 9;

function rank(place: Place, text: string): number {
  if (place.code.toLowerCase() === text) return 0;
  const name = simplify(place.type === "group" ? place.name : airportName(place));
  const city = simplify(place.city ?? "");
  if (place.type === "group") return name.startsWith(text) ? 1 : NO_MATCH;
  if (name.startsWith(text) || city.startsWith(text)) return 3;
  return text.length >= 3 && `${name} ${city}`.includes(text) ? 4 : NO_MATCH;
}

function toSuggestion(place: Place): Suggestion {
  return place.type === "group"
    ? {
        value: place.code,
        label: `${place.name}, all airports`,
        hint: (place.airports ?? []).join(" "),
      }
    : { value: place.code, label: airportName(place), hint: place.code };
}

/** Lower case without accents, so "dusseldorf" finds Düsseldorf. */
const simplify = (text: string) =>
  text.trim().toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
