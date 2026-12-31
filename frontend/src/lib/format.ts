/** Turning API values into text. Flight times stay in each airport's local time. */

import { format, parseISO } from "date-fns";
import type { Leg, Money, SearchResult, Total, Trip } from "./api";

/** €50.98, £42.99 or RSD 900.00. */
export function formatMoney(money: Money): string {
  return new Intl.NumberFormat("en-GB", { style: "currency", currency: money.currency }).format(
    Number(money.amount),
  );
}

/** The total, plus anything that can't be converted or isn't known. */
export function formatTotal(total: Total): string {
  const parts = [total.euros, ...total.unconverted].flatMap((money) =>
    money ? [formatMoney(money)] : [],
  );
  if (total.check_price) parts.push(parts.length > 0 ? "check price" : "Check price");
  return (total.is_estimate ? "About " : "") + parts.join(" + ");
}

export function formatPrice(leg: Leg): string {
  if (leg.price === null) return "Check price";
  return formatMoney(leg.price) + (leg.price_confidence === "check" ? " (check price)" : "");
}

// The API's times are already local ("2027-01-25T22:00:00+02:00"). Reading the text, not
// a Date, keeps them that way whatever time zone the browser is in.
export const formatDay = (time: string) => format(parseISO(time.slice(0, 10)), "EEE d MMM yyyy");
export const formatTime = (time: string) => time.slice(11, 16);
export const landsNextDay = (leg: Leg) => leg.arrival.slice(0, 10) > leg.departure.slice(0, 10);

export function formatDuration(minutes: number): string {
  const rest = minutes % 60;
  return `${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ""}`;
}

/** Direct, 1 stop, or both directions when they differ. */
export function formatStops(trip: Trip): string {
  const name = (stops: number) => (stops === 0 ? "direct" : "1 stop");
  const out = name(trip.outbound.stops);
  const back = trip.inbound === null ? out : name(trip.inbound.stops);
  return out === back ? out : `${out} out, ${back} back`;
}

export const hasStop = (trip: Trip) =>
  trip.outbound.stops > 0 || (trip.inbound !== null && trip.inbound.stops > 0);

export const formatNights = (nights: number) => `${nights} night${nights === 1 ? "" : "s"}`;

export function formatAge(milliseconds: number): string {
  const minutes = Math.floor(milliseconds / 60_000);
  if (minutes < 1) return "just now";
  return minutes < 60 ? `${minutes} min ago` : `${Math.floor(minutes / 60)} h ago`;
}

export const tripLegs = (trip: Trip): Leg[] => [
  ...trip.outbound.legs,
  ...(trip.inbound?.legs ?? []),
];

/** Tells trips apart in a list. */
export const tripKey = (trip: Trip) =>
  tripLegs(trip)
    .map((leg) => `${leg.provider} ${leg.origin}-${leg.destination} ${leg.departure}`)
    .join(", ");

/** When the trip's oldest price was checked. */
export const oldestCheck = (trip: Trip) =>
  Math.min(...tripLegs(trip).map((leg) => Date.parse(leg.fetched_at)));

/** A return that doesn't use the same airports is easy to miss, so it's spelled out. */
export function airportChanges(trip: Trip, label: (code: string) => string): string[] {
  if (trip.inbound === null) return [];
  const out = trip.outbound.legs;
  const back = trip.inbound.legs;
  const [home, away] = [out[0].origin, out[out.length - 1].destination];
  const [leavesAgain, homeAgain] = [back[0].origin, back[back.length - 1].destination];
  const changes = [];
  if (homeAgain !== home) changes.push(`Leaves from ${label(home)}, returns to ${label(homeAgain)}`);
  if (leavesAgain !== away) changes.push(`Lands at ${label(away)}, flies back from ${label(leavesAgain)}`);
  return changes;
}

export function explainNoTrips(result: SearchResult, withStops: boolean): string {
  if (withStops) {
    return "No direct flights or connections fit this search.";
  }
  if (result.airlines.some((airline) => airline.routes.length > 0)) {
    return "There are direct flights, but none that fit these dates.";
  }
  if (result.airlines.some((airline) => airline.failed)) {
    return "None of the airlines that could be checked flies direct between these places.";
  }
  return "None of the airlines flies direct between these places.";
}
