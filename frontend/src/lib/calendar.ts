/** The price calendar: which price each day shows, its colour, and a day's trips. */

import { addMonths, differenceInCalendarMonths, getDay, getDaysInMonth, parseISO } from "date-fns";
import type { Calendar, CalendarCell, Trip } from "./api";
import { toDay } from "./dates";

export interface DayPrice {
  day: string;
  nights: number | null;
  euros: number;
}

/** Colours, from cheapest to most expensive. */
export const LEVELS = 5;

/** The lengths of stay that have trips, shortest first. Empty for one-way trips. */
export function stayLengths(calendar: Calendar): number[] {
  const nights = calendar.cells.flatMap((cell) => (cell.nights === null ? [] : [cell.nights]));
  return [...new Set(nights)].sort((a, b) => a - b);
}

/** Each day's cheapest trip, by day. `nights` null means any length of stay. */
export function dayPrices(calendar: Calendar, nights: number | null): Map<string, DayPrice> {
  const prices = new Map<string, DayPrice>();
  for (const cell of cellsFor(calendar, nights)) {
    const euros = cellPrice(cell);
    const known = prices.get(cell.day);
    // Cells come shortest stay first, so a tie keeps the shorter one.
    if (!known || euros < known.euros) prices.set(cell.day, { day: cell.day, nights: cell.nights, euros });
  }
  return prices;
}

/**
 * The highest price of each colour but the last. They split the search's prices into equal
 * parts, whichever nights are showing, so a colour always means the same price.
 */
export function levelLimits(calendar: Calendar): number[] {
  const prices = calendar.cells.map(cellPrice).sort((a, b) => a - b);
  return Array.from(
    { length: LEVELS - 1 },
    (_, index) => prices[Math.floor(((index + 1) * (prices.length - 1)) / LEVELS)],
  );
}

/** 0 for the cheapest colour, up to LEVELS - 1. */
export function levelOf(euros: number, limits: number[]): number {
  const level = limits.findIndex((limit) => euros <= limit);
  return level === -1 ? limits.length : level;
}

/** Every month from the first day with a trip to the last, as its first day. */
export function calendarMonths(calendar: Calendar): Date[] {
  const { cells } = calendar;
  const first = parseISO(`${cells[0].day.slice(0, 7)}-01`);
  const count = differenceInCalendarMonths(parseISO(cells[cells.length - 1].day), first) + 1;
  return Array.from({ length: count }, (_, index) => addMonths(first, index));
}

/** A month's days, after a null for each weekday before the 1st. Weeks start on Monday. */
export function monthGrid(month: Date): (string | null)[] {
  const blanks = Array<null>((getDay(month) + 6) % 7).fill(null);
  const days = Array.from({ length: getDaysInMonth(month) }, (_, index) =>
    toDay(new Date(month.getFullYear(), month.getMonth(), index + 1)),
  );
  return [...blanks, ...days];
}

/** A day's trips, cheapest first: at most a few for each length of stay. */
export function tripsOn(calendar: Calendar, day: string, nights: number | null): Trip[] {
  return cellsFor(calendar, nights)
    .filter((cell) => cell.day === day)
    .flatMap((cell) => cell.trips.map((trip) => ({ trip, nights: cell.nights })))
    .sort((a, b) => Number(a.trip.euros) - Number(b.trip.euros))
    .map(({ trip, nights }) => ({
      outbound: calendar.outbound[trip.outbound],
      inbound: trip.inbound === null ? null : calendar.inbound[trip.inbound],
      nights,
      total: {
        euros: { amount: trip.euros, currency: "EUR" },
        unconverted: [],
        is_estimate: trip.is_estimate,
        check_price: false,
      },
    }));
}

const cellPrice = (cell: CalendarCell) => Number(cell.trips[0].euros);

const cellsFor = (calendar: Calendar, nights: number | null) =>
  nights === null ? calendar.cells : calendar.cells.filter((cell) => cell.nights === nights);
