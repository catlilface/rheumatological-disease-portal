FROM golang:1.27-alpine
# The race detector needs a C compiler. No project files/secrets enter this image.
RUN apk add --no-cache build-base
