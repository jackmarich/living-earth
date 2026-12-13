# Build from the repo root: docker build -f web/Dockerfile .
# Stage 1 builds the static site; stage 2 is Caddy serving it.
FROM node:22-alpine AS build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
# The deploy builds this on the 4 GB server next to the running stack: cap
# Node's heap so the build can't push Postgres into the OOM killer.
ENV NODE_OPTIONS=--max-old-space-size=1024
RUN npm ci
COPY web/ ./
RUN npm run build

FROM caddy:2-alpine
COPY infra/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /web/dist /srv
