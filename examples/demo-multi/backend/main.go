package main

import (
    "encoding/json"
    "log"
    "net/http"
    "os"
    "sync/atomic"
)

const version = "dev"
var builtAt = "dev"

var visits atomic.Uint64

func main() {
    pod, _ := os.Hostname()
    http.HandleFunc("/api", func(w http.ResponseWriter, r *http.Request) {
        w.Header().Set("Content-Type", "application/json")
        w.Header().Set("Cache-Control", "no-store")
        _ = json.NewEncoder(w).Encode(map[string]any{
            "message": "Dogit multi-image demo", "version": version, "built_at": builtAt, "visits": visits.Add(1), "pod": pod,
        })
    })
    http.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
        w.Write([]byte("ok"))
    })
    log.Fatal(http.ListenAndServe(":8080", nil))
}
