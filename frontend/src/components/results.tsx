"use client";

import { useState } from "react";
import { ApiError, type SearchResult } from "@/lib/api";
import { tripsOn } from "@/lib/calendar";
import { explainNoTrips, formatDay, formatNights, tripKey } from "@/lib/format";
import { PriceCalendar, type Selection } from "./price-calendar";
import { SearchId } from "./search-id";
import { TripCard } from "./trip-card";

interface Props {
  result: SearchResult | undefined;
  error: Error | null;
  searching: boolean;
  /** Repeats the search with stops. Missing if it already had them. */
  onAddStops: (() => void) | undefined;
}

export function Results({ result, error, searching, onAddStops }: Props) {
  return (
    <section aria-label="Results" className="mt-6">
      <p aria-live="polite" className="mb-3 text-sm text-muted empty:hidden">
        {searching && "Checking Ryanair, Wizz Air and easyJet…"}
      </p>
      {error && !searching && (
        <div role="alert" className="rounded-lg bg-bad-soft px-4 py-3 text-sm text-bad">
          {error.message}
          <SearchId id={error instanceof ApiError ? error.searchId : null} />
        </div>
      )}
      {result && !searching && !error && <Found result={result} onAddStops={onAddStops} />}
    </section>
  );
}

function Found({ result, onAddStops }: { result: SearchResult; onAddStops: Props["onAddStops"] }) {
  const [selection, setSelection] = useState<Selection>({ day: null, nights: null });
  const { calendar } = result;
  const { day, nights } = selection;
  const trips = calendar && day ? tripsOn(calendar, day, nights) : result.trips;
  const count = result.trips.length;
  const checked = result.airlines.filter((airline) => !airline.failed).map((a) => a.name);
  return (
    <>
      {result.warnings.map((warning) => (
        <p key={warning} className="mb-3 rounded-lg bg-note-soft px-4 py-3 text-sm break-words text-note">
          {warning}
        </p>
      ))}
      {result.warnings.length > 0 && (
        <div className="mb-3 text-muted">
          <SearchId id={result.search_id} />
        </div>
      )}
      {/* One price is no calendar. */}
      {calendar && calendar.cells.length > 1 && (
        <PriceCalendar calendar={calendar} selection={selection} onSelect={setSelection} />
      )}
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 aria-live="polite" className="text-lg font-medium">
          {day ? dayHeading(day, nights, trips.length) : listHeading(count)}
        </h2>
        {day ? (
          <button
            type="button"
            onClick={() => setSelection({ day: null, nights })}
            className="button"
          >
            Show all days
          </button>
        ) : (
          <span className="text-sm text-muted">Checked {checked.join(", ")}</span>
        )}
      </div>
      {count === 0 && <p className="text-sm">{explainNoTrips(result, onAddStops === undefined)}</p>}
      {count === 0 && onAddStops && (
        <button type="button" onClick={onAddStops} className="button mt-3">
          Search with up to 1 stop
        </button>
      )}
      <ol className="grid gap-3">
        {trips.map((trip) => (
          <TripCard key={tripKey(trip)} trip={trip} />
        ))}
      </ol>
      {count > 0 && (
        <p className="mt-4 text-sm text-muted">
          Prices are base fares for one adult. Bags and seats cost extra. Times are local.
          {trips.some((trip) => trip.total.is_estimate) &&
            " “About” totals use today's exchange rates; your card's rate will differ."}
        </p>
      )}
    </>
  );
}

const listHeading = (count: number) =>
  count === 0 ? "No trips found" : `${count} cheapest ${count === 1 ? "trip" : "trips"}`;

function dayHeading(day: string, nights: number | null, count: number): string {
  const stay = nights === null ? "" : ` for ${formatNights(nights)}`;
  return `${count === 0 ? "No trips" : "Cheapest trips"} leaving ${formatDay(day)}${stay}`;
}
