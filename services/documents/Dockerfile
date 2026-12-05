FROM golang:1.27.4-alpine3.24@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280 AS build
WORKDIR /src
COPY services/documents/go.mod services/documents/go.sum ./
COPY contracts/reportwire /contracts/reportwire
RUN --mount=type=cache,target=/go/pkg/mod go mod download
COPY services/documents/app ./app
COPY services/documents/cmd ./cmd
COPY services/documents/internal ./internal
ARG COMMAND=server
RUN --mount=type=cache,target=/go/pkg/mod CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/documents ./cmd/${COMMAND}

FROM alpine:3.25.0@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
COPY --from=build /out/documents /usr/local/bin/documents
USER 10001:10001
EXPOSE 50051
ENTRYPOINT ["documents"]
