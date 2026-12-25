# Search page

A Next.js page for the flight search API. See the [main README](../README.md) for how to run both.

| Command | What it does |
|---|---|
| `npm run dev` | Runs the page at http://127.0.0.1:3000, reloading as you edit |
| `npm run build`, then `npm start` | Runs the finished version |
| `npm test`, `npm run lint`, `npm run typecheck` | Checks |
| `npm run types` | Regenerates `src/lib/api-types.ts`; run it with the API running, after changing the API |

The browser calls `/api/...` on this server, which passes it on to the API at
`http://127.0.0.1:8000`. Set `API_URL` when running `dev` or `build` to use another address.

- `src/lib/`: the logic, with tests. The search form and its web address (`search.ts`), place
  suggestions (`places.ts`), prices and times as text (`format.ts`), API calls (`api.ts`).
- `src/components/`: what's on the page.
