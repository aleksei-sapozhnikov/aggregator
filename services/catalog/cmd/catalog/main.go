package main

import (
	"log"
	"net/http"
	"os"
	"strings"

	"catalog/internal/catalog"
)

// main loads one catalog snapshot before accepting requests; initialization failures are fatal.
func main() {
	port := strings.TrimSpace(os.Getenv("PORT"))
	if port == "" {
		port = "8080"
	}

	baseDir := defaultIfBlank(os.Getenv("CATALOG_DIR"), "./catalog/empty")
	schemaDir := defaultIfBlank(os.Getenv("CATALOG_SCHEMAS_DIR"), "./schemas")

	svc, err := catalog.NewHandler(baseDir, schemaDir)
	if err != nil {
		log.Fatalf("failed to initialize catalog service: %v", err)
	}

	addr := ":" + port
	log.Printf("catalog service started on %s, source dir: %s, schemas: %s", addr, baseDir, schemaDir)
	if err := http.ListenAndServe(addr, svc); err != nil {
		log.Fatalf("catalog service stopped: %v", err)
	}
}

// defaultIfBlank keeps whitespace-only environment settings equivalent to unset values.
func defaultIfBlank(value string, fallback string) string {
	trimmed := strings.TrimSpace(value)
	if trimmed == "" {
		return fallback
	}
	return trimmed
}
