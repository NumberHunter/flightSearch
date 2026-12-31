"use client";

import { format } from "date-fns";
import { useState } from "react";
import type { Calendar } from "@/lib/api";
import {
  calendarMonths,
  type DayPrice,
  dayPrices,
  LEVELS,
  levelLimits,
  levelOf,
  monthGrid,
  stayLengths,
} from "@/lib/calendar";
import { formatDay, formatMoney, formatNights } from "@/lib/format";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
// Written out so Tailwind finds them.
const COLOURS = ["bg-price-1", "bg-price-2", "bg-price-3", "bg-price-4", "bg-price-5"];
const MAX_NIGHT_BUTTONS = 8;

/** `nights` null means any length of stay; `day` null means no day is picked. */
export interface Selection {
  day: string | null;
  nights: number | null;
}

interface Props {
  calendar: Calendar;
  selection: Selection;
  onSelect: (selection: Selection) => void;
}

/** The cheapest trip for each departure day, a month at a time. */
export function PriceCalendar({ calendar, selection, onSelect }: Props) {
  const months = calendarMonths(calendar);
  const [shown, setShown] = useState(0);
  const month = months[shown];
  const prices = dayPrices(calendar, selection.nights);
  const limits = levelLimits(calendar);
  const lengths = stayLengths(calendar);

  return (
    <section
      aria-label="Price calendar"
      className="mb-5 rounded-xl border border-line bg-card px-3 py-4 sm:px-5"
    >
      <div className="mb-3 flex items-center justify-between">
        <MonthButton label="Previous month" show={shown > 0} onClick={() => setShown(shown - 1)}>
          ‹
        </MonthButton>
        <h2 aria-live="polite" className="font-medium">
          {format(month, "MMMM yyyy")}
        </h2>
        <MonthButton
          label="Next month"
          show={shown < months.length - 1}
          onClick={() => setShown(shown + 1)}
        >
          ›
        </MonthButton>
      </div>
      {lengths.length > 1 && (
        <Nights
          lengths={lengths}
          value={selection.nights}
          onChange={(nights) => onSelect({ ...selection, nights })}
        />
      )}
      <div className="grid grid-cols-7 gap-1 sm:gap-1.5">
        {WEEKDAYS.map((name) => (
          <span key={name} className="text-center text-xs text-muted sm:text-sm">
            {name}
          </span>
        ))}
        {monthGrid(month).map((day, index) =>
          day === null ? (
            <span key={index} />
          ) : (
            <Day
              key={day}
              day={day}
              price={prices.get(day)}
              level={levelOf(prices.get(day)?.euros ?? 0, limits)}
              showNights={selection.nights === null && lengths.length > 1}
              picked={selection.day === day}
              onClick={() => onSelect({ ...selection, day: selection.day === day ? null : day })}
            />
          ),
        )}
      </div>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-sm text-muted">
        <span>Cheapest trip leaving each day. Pick a day to see its trips.</span>
        <span className="flex items-center gap-1">
          Cheap
          {COLOURS.slice(0, LEVELS).map((colour) => (
            <span key={colour} className={`h-3 w-4 rounded-sm ${colour}`} />
          ))}
          Expensive
        </span>
      </div>
    </section>
  );
}

interface MonthButtonProps {
  label: string;
  show: boolean;
  onClick: () => void;
  children: string;
}

/** Hidden, not removed, at either end, so the month's name stays in the middle. */
function MonthButton({ label, show, onClick, children }: MonthButtonProps) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className={`button ${show ? "" : "invisible"}`}
    >
      {children}
    </button>
  );
}

interface NightsProps {
  lengths: number[];
  value: number | null;
  onChange: (nights: number | null) => void;
}

function Nights({ lengths, value, onChange }: NightsProps) {
  if (lengths.length > MAX_NIGHT_BUTTONS) {
    return (
      <label className="mb-4 flex items-center gap-2 text-sm text-muted">
        Nights
        <select
          value={value ?? ""}
          onChange={(event) => onChange(event.target.value ? Number(event.target.value) : null)}
          className="h-9 rounded-lg border border-line bg-card px-2 text-ink"
        >
          <option value="">Any</option>
          {lengths.map((nights) => (
            <option key={nights}>{nights}</option>
          ))}
        </select>
      </label>
    );
  }
  return (
    <div role="group" aria-label="Nights" className="mb-4 flex flex-wrap items-center gap-1.5">
      <span className="mr-1 text-sm text-muted">Nights</span>
      {[null, ...lengths].map((nights) => (
        <button
          key={nights ?? "any"}
          type="button"
          aria-pressed={value === nights}
          onClick={() => onChange(nights)}
          className="button aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-card"
        >
          {nights ?? "Any"}
        </button>
      ))}
    </div>
  );
}

interface DayProps {
  day: string;
  price: DayPrice | undefined;
  level: number;
  showNights: boolean;
  picked: boolean;
  onClick: () => void;
}

const SQUARE = "flex h-14 min-w-0 flex-col rounded-lg px-1 py-1 sm:h-[4.5rem] sm:px-2 sm:py-1.5";

function Day({ day, price, level, showNights, picked, onClick }: DayProps) {
  const number = Number(day.slice(8));
  if (!price) {
    return (
      <span className={`${SQUARE} bg-hover text-xs text-muted`}>
        {number}
        <span className="sr-only">, no trips</span>
      </span>
    );
  }
  const exact = formatMoney({ amount: String(price.euros), currency: "EUR" });
  const stay = price.nights === null ? "" : `, ${formatNights(price.nights)}`;
  return (
    <button
      type="button"
      aria-pressed={picked}
      aria-label={`${formatDay(day)}, ${exact}${stay}`}
      onClick={onClick}
      className={`${SQUARE} ${COLOURS[level]} cursor-pointer items-start justify-between text-left text-price-ink aria-pressed:outline-2 aria-pressed:outline-offset-1 aria-pressed:outline-ink`}
    >
      <span className="text-xs leading-none">{number}</span>
      <span className="text-sm leading-none font-medium sm:text-lg sm:leading-none">
        €{Math.round(price.euros)}
      </span>
      <span className="text-xs leading-none">
        {showNights && price.nights !== null && (
          <>
            {price.nights}
            <span className="sm:hidden"> n</span>
            <span className="hidden sm:inline"> night{price.nights === 1 ? "" : "s"}</span>
          </>
        )}
      </span>
    </button>
  );
}
