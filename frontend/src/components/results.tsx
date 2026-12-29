"use client";

import { ApiError, type SearchResult } from "@/lib/api";
import { explainNoTrips } from "@/lib/format";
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
  const count = result.trips.length;
  const checked = result.airlines.filter((airline) => !airline.failed).map((a) => a.name);
  return (
    <>
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lg font-medium">
          {count === 0 ? "No trips found" : `${count} cheapest ${count === 1 ? "trip" : "trips"}`}
        </h2>
        <span className="text-sm text-muted">Checked {checked.join(", ")}</span>
      </div>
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
      {count === 0 && <p className="text-sm">{explainNoTrips(result, onAddStops === undefined)}</p>}
      {count === 0 && onAddStops && (
        <button type="button" onClick={onAddStops} className="button mt-3">
          Search with up to 1 stop
        </button>
      )}
      <ol className="grid gap-3">
        {result.trips.map((trip, index) => (
          <TripCard key={index} trip={trip} />
        ))}
      </ol>
      {count > 0 && (
        <p className="mt-4 text-sm text-muted">
          Prices are base fares for one adult. Bags and seats cost extra. Times are local.
          {result.trips.some((trip) => trip.total.is_estimate) &&
            " “About” totals use today's exchange rates; your card's rate will differ."}
        </p>
      )}
    </>
  );
}
