FROM golang:1.27.4-alpine3.24@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280 AS build
WORKDIR /src
COPY services/bff/go.mod services/bff/go.sum ./
COPY contracts/reportwire /contracts/reportwire
RUN --mount=type=cache,target=/go/pkg/mod go mod download
COPY services/bff/internal ./internal
COPY services/bff/pkg ./pkg
COPY services/bff/app ./app
COPY services/bff/cmd ./cmd
ENV CGO_ENABLED=0
RUN --mount=type=cache,target=/go/pkg/mod go build -trimpath -ldflags="-s -w" -o /out/bff ./cmd/server && \
    go build -trimpath -ldflags="-s -w" -o /out/cabinet ./cmd/cabinet

# Alpine supplies the CA bundle and BusyBox wget / nc -z used by probes.
FROM alpine:3.25.0@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
WORKDIR /app
COPY contracts/http /app/contracts/http
COPY --from=build /out/ /usr/local/bin/
USER 10001:10001
EXPOSE 8000
CMD ["bff"]
