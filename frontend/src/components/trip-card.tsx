"use client";

import { useMutation } from "@tanstack/react-query";
import { Fragment, useEffect, useState } from "react";
import { ApiError, type Connection, refreshTrip, type Trip } from "@/lib/api";
import {
  airportChanges,
  formatAge,
  formatDay,
  formatDuration,
  formatNights,
  formatPrice,
  formatStops,
  formatTime,
  formatTotal,
  hasStop,
  landsNextDay,
  oldestCheck,
} from "@/lib/format";
import { placeLabel } from "@/lib/places";
import { usePlaces } from "@/lib/use-places";
import { SearchId } from "./search-id";

export function TripCard({ trip: found }: { trip: Trip }) {
  const { byCode } = usePlaces();
  const now = useNow();
  const refresh = useMutation({ mutationFn: refreshTrip });
  // While refreshing again, keep showing the last prices we got.
  const [fresh, setFresh] = useState<{ trip: Trip; warnings: string[]; before: string }>();
  const trip = fresh?.trip ?? found;
  const total = formatTotal(trip.total);
  const changes = airportChanges(trip, (code) => placeLabel(code, byCode));

  function askAgain() {
    refresh.mutate(trip, {
      onSuccess: (result) => setFresh({ ...result, before: total }),
    });
  }

  return (
    <li className="rounded-xl border border-line bg-card px-5 py-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p>
          <span className="text-xl font-medium">{total}</span>
          <span className="ml-3 text-sm text-muted">
            {trip.nights === null ? "One way" : formatNights(trip.nights)}, {formatStops(trip)}
          </span>
        </p>
        <div className="flex items-center gap-3">
          <span aria-live="polite" className="text-sm text-muted">
            Checked {formatAge(now - oldestCheck(trip))}
            {fresh && (fresh.before === total ? ", same price" : `, was ${fresh.before}`)}
          </span>
          <button
            type="button"
            onClick={askAgain}
            disabled={refresh.isPending}
            className="button disabled:opacity-60"
          >
            {refresh.isPending ? "Refreshing…" : "Refresh price"}
          </button>
        </div>
      </div>
      {[...changes, ...(fresh?.warnings ?? [])].map((note) => (
        <p key={note} className="mb-2 rounded-lg bg-note-soft px-3 py-1.5 text-sm text-note">
          {note}
        </p>
      ))}
      {refresh.error && (
        <div role="alert" className="mb-2 rounded-lg bg-bad-soft px-3 py-1.5 text-sm break-words text-bad">
          {refresh.error.message}
          <SearchId id={refresh.error instanceof ApiError ? refresh.error.searchId : null} />
        </div>
      )}
      <Direction label="Out" journey={trip.outbound} />
      {trip.inbound && <Direction label="Back" journey={trip.inbound} />}
      {hasStop(trip) && (
        <p className="mt-2 rounded-lg bg-note-soft px-3 py-1.5 text-sm text-note">
          Separate tickets: if you miss a connection, neither airline has to help. Collect your
          bags and check in again at the stop.
        </p>
      )}
    </li>
  );
}

type Journey = Trip["outbound"];

function Direction({ label, journey }: { label: string; journey: Journey }) {
  return journey.legs.map((leg, index) => (
    <Fragment key={leg.departure}>
      {index > 0 && <Wait connection={journey.connections[index - 1]} />}
      <Flight label={index === 0 ? label : ""} leg={leg} />
    </Fragment>
  ));
}

function Wait({ connection }: { connection: Connection }) {
  const { byCode } = usePlaces();
  return (
    <p className="border-t border-line py-2 pl-[3.75rem] text-sm text-muted">
      Wait {formatDuration(connection.duration_minutes)} at{" "}
      {placeLabel(connection.airport, byCode)}
      {connection.overnight && <span className="font-medium text-note">, overnight</span>}
    </p>
  );
}

function Flight({ label, leg }: { label: string; leg: Journey["legs"][number] }) {
  return (
    <div className="grid grid-cols-[3rem_1fr_auto] items-baseline gap-x-3 border-t border-line py-2.5 text-sm sm:grid-cols-[3rem_8.5rem_1fr_auto]">
      <span className="text-muted">{label}</span>
      <span>{formatDay(leg.departure)}</span>
      <span className="col-start-2 col-end-4 row-start-2 sm:col-start-3 sm:row-start-1">
        {formatTime(leg.departure)} {leg.origin} → {formatTime(leg.arrival)} {leg.destination}
        {landsNextDay(leg) && ", next day"}{" "}
        <span className="text-muted">
          {leg.flight_number ? `${leg.airline_name} ${leg.flight_number}` : leg.airline_name},{" "}
          {formatDuration(leg.duration_minutes)}
        </span>
      </span>
      <span className="text-right whitespace-nowrap">
        {formatPrice(leg)}
        {leg.booking_url && (
          <a
            href={leg.booking_url}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Book ${leg.origin} to ${leg.destination} with ${leg.airline_name}`}
            className="ml-3 text-accent hover:underline"
          >
            Book
          </a>
        )}
      </span>
    </div>
  );
}

/** The current time, kept fresh so "15 min ago" stays true. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);
  return now;
}
