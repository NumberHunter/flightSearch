import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { fetchPlaces, type Place } from "./api";

const NONE: Place[] = [];

/** Every airport and group, as a list and by code. Empty until loaded. */
export function usePlaces() {
  const { data: places = NONE, error } = useQuery({
    queryKey: ["places"],
    queryFn: ({ signal }) => fetchPlaces(signal),
  });
  const byCode = useMemo(() => new Map(places.map((place) => [place.code, place])), [places]);
  return { places, byCode, error };
}
