# ST-14: Caddy dengan pembatas laju; modul ini tidak ada di image resmi.
FROM caddy:2.10.2-builder AS build
RUN xcaddy build v2.10.2 --with github.com/mholt/caddy-ratelimit@v0.1.0
FROM caddy:2.10.2
COPY --from=build /usr/bin/caddy /usr/bin/caddy
