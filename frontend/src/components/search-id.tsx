/** Small print for reporting a problem: the ID finds the search in the server's log. */
export function SearchId({ id }: { id: string | null }) {
  return id && <p className="mt-1 text-xs opacity-80">Search ID: {id}</p>;
}
