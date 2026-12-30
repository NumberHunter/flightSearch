"use client";

import { useEffect, useId, useRef, useState } from "react";
import { DayPicker } from "react-day-picker";
import "react-day-picker/style.css";
import { type Days, type End, firstDay, openAt, pickDay, shownRange, toDate, toDay } from "@/lib/dates";
import { formatDay } from "@/lib/format";

interface DateField {
  label: string;
  value: string;
  error: string | undefined;
  /** Shown while empty. */
  placeholder?: string;
}

interface Props {
  start: DateField;
  /** Without it, this is a single date. */
  end?: DateField;
  /** A button in the calendar for having no end, or no dates at all. */
  clear?: { label: string; both: boolean };
  /** The first day that makes sense, if that's later than today. */
  earliest?: string;
  /** Which side of the fields the calendar lines up with on wide screens. */
  align?: "left" | "right";
  onChange: (days: Days) => void;
}

/** One or two dates sharing a calendar, which goes on to the end once the start is chosen. */
export function DateFields({ start, end, clear, earliest = "", align = "left", onChange }: Props) {
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [picking, setPicking] = useState<End | null>(null); // null: the calendar is closed
  const [pointedAt, setPointedAt] = useState("");
  const days: Days = { start: start.value, end: end?.value ?? "" };

  function open(which: End | null) {
    setPicking(which);
    setPointedAt("");
  }

  /** Closes and goes back to the field, for the keyboard. */
  function finish(field: End) {
    open(null);
    document.getElementById(`${id}-${field}`)?.focus();
  }

  function pick(day: string) {
    if (picking === null) return;
    onChange(pickDay(days, picking, day));
    if (picking === "start" && end) open("end");
    else finish(picking);
  }

  const isOpen = picking !== null;
  useEffect(() => {
    if (!isOpen) return;
    const clickedOutside = (event: PointerEvent) => {
      if (!box.current?.contains(event.target as Node)) setPicking(null);
    };
    document.addEventListener("pointerdown", clickedOutside);
    return () => document.removeEventListener("pointerdown", clickedOutside);
  }, [isOpen]);

  const field = (which: End, { label, value, error, placeholder }: DateField) => (
    <div>
      <span id={`${id}-${which}-label`} className="mb-1 block text-sm text-muted">
        {label}
      </span>
      <button
        type="button"
        id={`${id}-${which}`}
        aria-labelledby={`${id}-${which}-label ${id}-${which}`}
        aria-describedby={`${id}-${which}-error`}
        aria-haspopup="dialog"
        aria-expanded={picking === which}
        onClick={() => open(picking === which ? null : which)}
        className={`field cursor-pointer truncate text-left ${
          picking === which ? "border-accent ring-1 ring-accent" : ""
        } ${value ? "" : "text-muted"}`}
      >
        {value ? formatDay(value) : (placeholder ?? "Choose a day")}
      </button>
      <p
        id={`${id}-${which}-error`}
        aria-live="polite"
        className="mt-1 text-sm text-bad empty:hidden"
      >
        {error}
      </p>
    </div>
  );

  return (
    <div
      ref={box}
      className={`relative grid gap-4 ${end ? "col-span-2 grid-cols-2" : ""}`}
      onKeyDown={(event) => {
        if (event.key === "Escape" && picking) finish(picking);
      }}
      onBlur={(event) => {
        const next = event.relatedTarget;
        if (next && !event.currentTarget.contains(next)) setPicking(null);
      }}
    >
      {field("start", start)}
      {end && field("end", end)}
      {picking && (
        <div
          role="dialog"
          aria-label={picking === "end" ? end?.label : start.label}
          className={`absolute top-full left-0 z-10 mt-1 w-max rounded-lg border border-line bg-card p-3 shadow-lg ${
            align === "right" ? "sm:right-0 sm:left-auto" : ""
          }`}
        >
          <Calendar
            days={days}
            earliest={earliest}
            picking={picking}
            pointedAt={pointedAt}
            onPoint={setPointedAt}
            onPick={pick}
          />
          {clear && (clear.both || picking === "end") && (
            <button
              type="button"
              className="button mt-2"
              onClick={() => {
                onChange({ start: clear.both ? "" : days.start, end: "" });
                finish(picking);
              }}
            >
              {clear.label}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

interface CalendarProps {
  days: Days;
  earliest: string;
  picking: End;
  pointedAt: string;
  onPoint: (day: string) => void;
  onPick: (day: string) => void;
}

function Calendar({ days, earliest, picking, pointedAt, onPoint, onPick }: CalendarProps) {
  // Only read when the calendar opens, which is always in a browser.
  const [months] = useState(() => (window.matchMedia("(min-width: 640px)").matches ? 2 : 1));
  const [today] = useState(() => toDay(new Date()));
  const shown = shownRange(days, picking, pointedAt);
  const first = toDate(firstDay(days, picking, earliest > today ? earliest : today))!;
  return (
    <DayPicker
      className="calendar"
      mode="range"
      autoFocus
      weekStartsOn={1}
      numberOfMonths={months}
      defaultMonth={toDate(openAt(days) || earliest)}
      startMonth={toDate(today)}
      disabled={{ before: first }}
      selected={{ from: toDate(shown.start), to: toDate(shown.end) }}
      onSelect={(_, day) => onPick(toDay(day))}
      onDayMouseEnter={(day, state) => onPoint(state.disabled ? "" : toDay(day))}
      onDayMouseLeave={() => onPoint("")}
      onDayFocus={(day) => onPoint(toDay(day))}
    />
  );
}
