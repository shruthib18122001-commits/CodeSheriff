# Stage 1: build the Vite/React bundle.
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Same-origin in production: Caddy serves the SPA and proxies /api to the
# backend, so the frontend just calls a relative /api.
ARG VITE_API_URL=/api
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

# Stage 2: Caddy serves the static bundle, proxies /api, and handles HTTPS.
FROM caddy:2-alpine
COPY --from=build /app/dist /srv
COPY Caddyfile /etc/caddy/Caddyfile
