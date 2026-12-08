package catalog

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
)

// TestCatalogSignalDetailsByID checks the detail contract and guards against snapshot mutation.
func TestCatalogSignalDetailsByID(t *testing.T) {
	svc, err := newService("../../catalog/demo", "../../schemas")
	if err != nil {
		t.Fatalf("newService() unexpected error: %v", err)
	}

	req := httptest.NewRequest(http.MethodGet, "/api/signals/sg_dc0a314b", nil)
	rec := httptest.NewRecorder()
	svc.fileHandler(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("GET signal status = %d, want 200", rec.Code)
	}
	var details map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &details); err != nil {
		t.Fatalf("decode signal: %v", err)
	}
	for key, expected := range map[string]string{
		"id":     "sg_dc0a314b",
		"itemId": "it_5a9ca947",
		"type":   "http-poll",
		"title":  "Availability heartbeat responds",
		"url":    "http://dummy-java:8080/health/sg_dc0a314b",
	} {
		if details[key] != expected {
			t.Errorf("%s = %v, want %q", key, details[key], expected)
		}
	}

	// Reading one definition must not mutate the original source collection.
	listReq := httptest.NewRequest(http.MethodGet, "/api/signals/http-poll", nil)
	listRec := httptest.NewRecorder()
	svc.fileHandler(listRec, listReq)
	var list map[string][]map[string]any
	if err := json.Unmarshal(listRec.Body.Bytes(), &list); err != nil {
		t.Fatalf("decode signal list: %v", err)
	}
	if _, exists := list["signals"][0]["type"]; exists {
		t.Fatal("lookup mutated the original signal definition")
	}
}

// TestCatalogSignalDetailsMissingAndHead checks invalid IDs and bodyless signal lookups.
func TestCatalogSignalDetailsMissingAndHead(t *testing.T) {
	svc, err := newService("../../catalog/demo", "../../schemas")
	if err != nil {
		t.Fatalf("newService() unexpected error: %v", err)
	}
	for _, path := range []string{
		"/api/signals/does-not-exist",
		"/api/signals/",
		"/api/signals/does-not-exist/extra",
	} {
		rec := httptest.NewRecorder()
		svc.fileHandler(rec, httptest.NewRequest(http.MethodGet, path, nil))
		if rec.Code != http.StatusNotFound {
			t.Errorf("GET %s = %d, want 404", path, rec.Code)
		}
	}
	rec := httptest.NewRecorder()
	svc.fileHandler(rec, httptest.NewRequest(http.MethodHead, "/api/signals/sg_dc0a314b", nil))
	if rec.Code != http.StatusOK || rec.Body.Len() != 0 {
		t.Errorf("HEAD status = %d, body length = %d; want 200 and empty", rec.Code, rec.Body.Len())
	}
}

// TestHealthEndpointRespondsToGetAndHead preserves the readiness contract for probes.
func TestHealthEndpointRespondsToGetAndHead(t *testing.T) {
	svc := &service{}

	get := httptest.NewRecorder()
	svc.healthHandler(get, httptest.NewRequest(http.MethodGet, "/health", nil))
	if get.Code != http.StatusOK {
		t.Fatalf("GET /health status = %d, want 200", get.Code)
	}
	if get.Header().Get("Content-Type") != "application/json" {
		t.Fatalf("GET /health content type = %q, want application/json", get.Header().Get("Content-Type"))
	}
	var payload map[string]string
	if err := json.Unmarshal(get.Body.Bytes(), &payload); err != nil {
		t.Fatalf("decode GET /health: %v", err)
	}
	if payload["status"] != "UP" {
		t.Errorf("GET /health status = %q, want UP", payload["status"])
	}

	head := httptest.NewRecorder()
	svc.healthHandler(head, httptest.NewRequest(http.MethodHead, "/health", nil))
	if head.Code != http.StatusOK || head.Body.Len() != 0 {
		t.Errorf("HEAD /health status = %d, body length = %d; want 200 and empty", head.Code, head.Body.Len())
	}
}
