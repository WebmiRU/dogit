FROM golang:1.23-alpine AS build
WORKDIR /src
COPY main.go .
RUN for step in 1 2 3 4 5 6; do echo "Go API build step $step/6"; sleep 5; done
RUN CGO_ENABLED=0 go build -trimpath -ldflags "-X main.builtAt=$(date -u +%Y-%m-%dT%H:%M:%SZ)" -o /api main.go
FROM alpine:3.21
COPY --from=build /api /api
# Force a new digest on repeated no-cache builds, even at the same commit.
RUN dd if=/dev/urandom of=/build-nonce bs=1048576 count=2
EXPOSE 8080
ENTRYPOINT ["/api"]
