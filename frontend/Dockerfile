# The web page, the only part of the app with a public address.
FROM node:26-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Where the API is. It's fixed when the page is built, so changing it needs a rebuild.
ARG API_URL
RUN test -n "$API_URL" || (echo "Set API_URL, e.g. http://api.railway.internal:8000" && exit 1)
RUN STANDALONE=1 API_URL="$API_URL" NEXT_TELEMETRY_DISABLED=1 npm run build

FROM node:26-slim
WORKDIR /app
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000 REQUIRE_ACCESS_KEY=1
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]
