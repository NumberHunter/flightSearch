import { Suspense } from "react";
import { Feedback } from "@/components/feedback";
import { SearchPage } from "@/components/search-page";

export default function Page() {
  return (
    <main className="mx-auto w-full max-w-3xl px-4 py-8">
      <h1 className="mb-5 text-2xl font-medium">Find the cheapest trip</h1>
      <Suspense>
        <SearchPage />
      </Suspense>
      <Feedback />
    </main>
  );
}
