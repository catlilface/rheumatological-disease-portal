FROM golang:1.26-alpine AS build
WORKDIR /src
COPY services/documents/go.mod services/documents/go.sum ./
COPY contracts/reportwire /contracts/reportwire
RUN go mod download
COPY services/documents/app ./app
COPY services/documents/cmd ./cmd
COPY services/documents/internal ./internal
ARG COMMAND=server
RUN CGO_ENABLED=0 go build -trimpath -o /out/documents ./cmd/${COMMAND}

FROM alpine:3.23
COPY --from=build /out/documents /usr/local/bin/documents
USER 10001:10001
EXPOSE 50051
ENTRYPOINT ["documents"]
