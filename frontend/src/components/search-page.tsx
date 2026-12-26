"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { searchTrips } from "@/lib/api";
import { EMPTY_FORM, findErrors, fromParams, type SearchForm, toParams, toRequest } from "@/lib/search";
import { Results } from "./results";
import { SearchFormFields } from "./search-form";

/** The address is the search: submitting changes it, and opening one runs it. */
export function SearchPage() {
  const router = useRouter();
  const params = useSearchParams();
  const address = params.toString();
  const searched = fromParams(params);
  const ready = searched !== null && Object.keys(findErrors(searched)).length === 0;
  const search = useQuery({
    queryKey: ["search", address],
    queryFn: ({ signal }) => searchTrips(toRequest(searched!), signal),
    enabled: ready,
  });

  function submit(form: SearchForm) {
    const next = toParams(form).toString();
    if (next === address) void search.refetch();
    else router.push(`/?${next}`, { scroll: false });
  }

  return (
    <>
      {/* A new address, such as from the back button, starts the form again from it. */}
      <SearchFormFields
        key={address}
        initial={searched ?? EMPTY_FORM}
        showErrors={searched !== null}
        searching={search.isFetching}
        onSubmit={submit}
      />
      {ready && (
        <Results
          key={search.dataUpdatedAt}
          result={search.data}
          error={search.error}
          searching={search.isFetching}
          onAddStops={searched.stops ? undefined : () => submit({ ...searched, stops: true })}
        />
      )}
    </>
  );
}
