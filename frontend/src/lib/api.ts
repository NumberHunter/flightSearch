/** Calls to the Python API, through this site's /api path. */

import type { components } from "./api-types";

type Schemas = components["schemas"];
export type Calendar = Schemas["CalendarOut"];
export type CalendarCell = Schemas["CalendarCellOut"];
export type Connection = Schemas["ConnectionOut"];
export type Leg = Schemas["LegOut"];
export type Money = Schemas["MoneyOut"];
export type Place = Schemas["PlaceOut"];
export type RefreshResult = Schemas["RefreshOut"];
export type SearchRequest = Omit<Schemas["SearchIn"], "max_results" | "connection"> & {
  connection?: Schemas["ConnectionIn"];
};
export type SearchResult = Schemas["SearchOut"];
export type Total = Schemas["TotalOut"];
export type Trip = Schemas["TripOut"];

const UNREACHABLE =
  process.env.NODE_ENV === "development"
    ? "The search service isn't answering. Start it with: flightsearch serve"
    : "The service isn't answering. Try again in a minute.";

export const fetchPlaces = (signal?: AbortSignal) => call<Place[]>("/places", { signal });

export const searchTrips = (request: SearchRequest, signal?: AbortSignal) =>
  call<SearchResult>("/searches", { ...jsonPost(request), signal });

export const sendFeedback = (feedback: Schemas["FeedbackIn"]) =>
  call<Schemas["FeedbackOut"]>("/feedback", jsonPost(feedback));

export const refreshTrip = (trip: Trip) => call<RefreshResult>("/trips/refresh", jsonPost(trip));

const jsonPost = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** `searchId` finds the failed search or refresh in the log. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly searchId: string | null,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit): Promise<T> {
  let response: Response;
  let body: unknown;
  try {
    response = await fetch(`/api${path}`, init);
    body = await response.json();
  } catch (error) {
    if (init.signal?.aborted) throw error;
    // Next.js answers with plain text when it can't reach the API.
    throw new Error(UNREACHABLE, { cause: error });
  }
  if (response.ok) return body as T;
  // Every API error has one sentence to show.
  const { detail, search_id } = (body ?? {}) as Partial<Schemas["ErrorOut"]>;
  throw new ApiError(detail ?? UNREACHABLE, search_id ?? null);
}
