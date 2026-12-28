/** Choosing dates in the calendar. Days are ISO text ("2027-04-01"), which sorts in order. */

import { format, parseISO } from "date-fns";

export interface Days {
  start: string; // "" until chosen
  end: string;
}
export type End = keyof Days;

export const toDate = (day: string) => (day ? parseISO(day) : undefined);
export const toDay = (date: Date) => format(date, "yyyy-MM-dd");

/** The days after a click. A new start keeps the end only if it still comes after it. */
export function pickDay(days: Days, picking: End, day: string): Days {
  if (picking === "end") return { ...days, end: day };
  return { start: day, end: days.end >= day ? days.end : "" };
}

/** The first day that can be chosen: today, or the start when choosing the end. */
export function firstDay(days: Days, picking: End, today: string): string {
  return picking === "end" && days.start > today ? days.start : today;
}

/** What to colour. While choosing the end, the range reaches to the day pointed at. The
 * start itself doesn't count: the calendar opens with the keyboard on it, which would hide
 * the end chosen before. */
export function shownRange(days: Days, picking: End, pointedAt: string): Days {
  const end = picking === "end" && pointedAt > days.start ? pointedAt : days.end;
  if (!days.start) return { start: end, end };
  return { start: days.start, end: end >= days.start ? end : days.start };
}

/** Where the calendar opens: at the start, so choosing the end begins from there. */
export const openAt = (days: Days) => days.start || days.end;
