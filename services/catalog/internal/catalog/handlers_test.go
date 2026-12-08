package catalog

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"gopkg.in/yaml.v3"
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

// TestPublicRoutes preserves collection payloads, exact raw assets, and HEAD behavior through the mux.
func TestPublicRoutes(t *testing.T) {
	for _, dataset := range []string{"empty", "demo"} {
		t.Run(dataset, func(t *testing.T) {
			baseDir := filepath.Join("../../catalog", dataset)
			handler, err := NewHandler(baseDir, "../../schemas")
			if err != nil {
				t.Fatal(err)
			}
			paths := map[string]string{"/health": "application/json", "/api/catalog": "application/json"}
			for endpoint, name := range map[string]string{
				"catalog/items":          "catalog-items.yaml",
				"catalog/dependencies":   "catalog-dependencies.yaml",
				"catalog/contacts":       "catalog-contacts.yaml",
				"catalog/item-contacts":  "catalog-item-contacts.yaml",
				"catalog/actors":         "catalog-actors.yaml",
				"catalog/item-actors":    "catalog-item-actors.yaml",
				"catalog/actor-contacts": "catalog-actors-contacts.yaml",
				"signals/http-poll":      "signals-http-poll.yaml",
			} {
				path := "/api/" + endpoint
				paths[path] = "application/json"
				rec := httptest.NewRecorder()
				handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, path, nil))
				content, err := os.ReadFile(filepath.Join(baseDir, name))
				if err != nil {
					t.Fatal(err)
				}
				var source map[string]any
				if err := yaml.Unmarshal(content, &source); err != nil {
					t.Fatal(err)
				}
				want, err := json.Marshal(source)
				if err != nil {
					t.Fatal(err)
				}
				if rec.Body.String() != string(want)+"\n" {
					t.Errorf("GET %s did not preserve YAML collection", path)
				}
			}
			for _, assets := range []struct {
				dir, prefix string
				names       []string
			}{{baseDir, "/", requiredFiles}, {"../../schemas", "/schemas/", requiredSchemaFiles}} {
				for _, name := range assets.names {
					path := assets.prefix + name
					paths[path] = "application/yaml; charset=utf-8"
					want, err := os.ReadFile(filepath.Join(assets.dir, name))
					if err != nil {
						t.Fatal(err)
					}
					rec := httptest.NewRecorder()
					handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, path, nil))
					if rec.Body.String() != string(want) {
						t.Errorf("GET %s altered raw file bytes", path)
					}
				}
			}
			for path, contentType := range paths {
				for _, method := range []string{http.MethodGet, http.MethodHead, http.MethodPost} {
					rec := httptest.NewRecorder()
					handler.ServeHTTP(rec, httptest.NewRequest(method, path, nil))
					wantStatus := http.StatusOK
					if method == http.MethodPost {
						wantStatus = http.StatusMethodNotAllowed
					} else if rec.Header().Get("Content-Type") != contentType {
						t.Errorf("%s %s content type = %q, want %q", method, path, rec.Header().Get("Content-Type"), contentType)
					}
					if rec.Code != wantStatus || (method == http.MethodHead && rec.Body.Len() != 0) {
						t.Errorf("%s %s status = %d, body length = %d", method, path, rec.Code, rec.Body.Len())
					}
				}
			}
			for _, path := range []string{"/", "/missing.yaml", "/schemas/missing.yaml", "/api/missing", "/api/signals/"} {
				rec := httptest.NewRecorder()
				handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, path, nil))
				if rec.Code != http.StatusNotFound {
					t.Errorf("GET %s status = %d, want 404", path, rec.Code)
				}
			}
		})
	}
}

// TestCombinedCatalog excludes signals and preserves the combined response's canonical collection keys.
func TestCombinedCatalog(t *testing.T) {
	svc, err := newService("../../catalog/demo", "../../schemas")
	if err != nil {
		t.Fatal(err)
	}
	rec := httptest.NewRecorder()
	svc.fileHandler(rec, httptest.NewRequest(http.MethodGet, "/api/catalog", nil))
	var got map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{}
	for key, file := range map[string]string{
		"items": "catalog-items.yaml", "dependencies": "catalog-dependencies.yaml",
		"contacts": "catalog-contacts.yaml", "itemContacts": "catalog-item-contacts.yaml",
		"actors": "catalog-actors.yaml", "itemActors": "catalog-item-actors.yaml",
		"actorContacts": "catalog-actors-contacts.yaml",
	} {
		if key == "actorContacts" {
			want[key] = resolveActorContacts(svc.parsed[file])
		} else {
			want[key] = svc.parsed[file][key]
		}
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("combined catalog = %v, want %v", got, want)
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
