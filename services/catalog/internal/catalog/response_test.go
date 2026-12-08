package catalog

import (
	"bytes"
	"errors"
	"log"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// failingWriter simulates a client disconnect after the response headers are sent.
type failingWriter struct {
	header http.Header
	status int
	writes int
}

// Header retains headers so handlers use the same contract as a real connection.
func (w *failingWriter) Header() http.Header { return w.header }

// WriteHeader records the committed status for assertions about failed writes.
func (w *failingWriter) WriteHeader(status int) { w.status = status }

// Write fails every attempt to exercise transport error reporting.
func (w *failingWriter) Write(body []byte) (int, error) {
	w.writes++
	return 0, errors.New("client disconnected")
}

// captureLogs isolates the process logger; callers must not run in parallel.
func captureLogs(t *testing.T) *bytes.Buffer {
	t.Helper()
	previous := log.Writer()
	var output bytes.Buffer
	log.SetOutput(&output)
	t.Cleanup(func() { log.SetOutput(previous) })
	return &output
}

// TestJSONEncodingFailure verifies unsupported YAML-derived values cannot produce a false 200.
func TestJSONEncodingFailure(t *testing.T) {
	output := captureLogs(t)
	rec := httptest.NewRecorder()
	writeJSON(rec, httptest.NewRequest(http.MethodGet, "/api/catalog/items", nil), http.StatusOK,
		map[string]any{"unsupported": math.NaN()})
	if rec.Code != http.StatusInternalServerError || rec.Body.String() != "Internal Server Error\n" {
		t.Fatalf("encoding failure: status = %d, body = %q", rec.Code, rec.Body.String())
	}
	if !strings.Contains(output.String(), "encode JSON response for GET /api/catalog/items") {
		t.Fatalf("missing encoding error context: %s", output)
	}
}

// TestResponseWriteFailures verifies JSON, health, YAML, and schema failures remain observable.
func TestResponseWriteFailures(t *testing.T) {
	handler, err := NewHandler("../../catalog/demo", "../../schemas")
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{"/health", "/api/catalog", "/catalog-items.yaml", "/schemas/catalog-items.schema.yaml"} {
		t.Run(path, func(t *testing.T) {
			output := captureLogs(t)
			writer := &failingWriter{header: make(http.Header)}
			handler.ServeHTTP(writer, httptest.NewRequest(http.MethodGet, path, nil))
			if writer.status != http.StatusOK || writer.writes != 1 {
				t.Fatalf("status = %d, writes = %d; want 200 and one attempt", writer.status, writer.writes)
			}
			if !strings.Contains(output.String(), "GET "+path+": client disconnected") {
				t.Fatalf("missing transport error context: %s", output)
			}
		})
	}
}
