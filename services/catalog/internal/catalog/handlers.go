package catalog

import (
	"bytes"
	"encoding/json"
	"log"
	"net/http"
	"strings"
)

// apiToFile preserves the public collection routes independently of YAML file names.
var apiToFile = map[string]string{
	"catalog/items":          "catalog-items.yaml",
	"catalog/dependencies":   "catalog-dependencies.yaml",
	"catalog/contacts":       "catalog-contacts.yaml",
	"catalog/item-contacts":  "catalog-item-contacts.yaml",
	"catalog/actors":         "catalog-actors.yaml",
	"catalog/item-actors":    "catalog-item-actors.yaml",
	"catalog/actor-contacts": "catalog-actors-contacts.yaml",
	"signals/http-poll":      "signals-http-poll.yaml",
}

// NewHandler loads a catalog snapshot and returns its health, JSON, YAML, and schema routes.
// Paths are relative to the working directory unless absolute; files are never reloaded.
func NewHandler(baseDir, schemaDir string) (http.Handler, error) {
	svc, err := newService(baseDir, schemaDir)
	if err != nil {
		return nil, err
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/health", svc.healthHandler)
	mux.HandleFunc("/", svc.fileHandler)
	return mux, nil
}

// healthHandler reports process readiness after startup, without probing catalog dependencies.
func (s *service) healthHandler(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	writeJSON(w, r, http.StatusOK, map[string]string{"status": "UP"})
}

// fileHandler limits reads to known snapshot files and accepts GET and HEAD only.
func (s *service) fileHandler(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}

	name := strings.TrimPrefix(r.URL.Path, "/")
	if name == "" {
		w.WriteHeader(http.StatusNotFound)
		return
	}

	if strings.HasPrefix(name, "api/") {
		s.handleAPI(w, r, strings.TrimPrefix(name, "api/"))
		return
	}

	if strings.HasPrefix(name, "schemas/") {
		schemaName := strings.TrimPrefix(name, "schemas/")
		schema, ok := s.schemas[schemaName]
		if !ok {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.Header().Set("Content-Type", "application/yaml; charset=utf-8")
		w.WriteHeader(http.StatusOK)
		if r.Method == http.MethodHead {
			return
		}
		writeBody(w, r, schema)
		return
	}

	content, ok := s.files[name]
	if !ok {
		w.WriteHeader(http.StatusNotFound)
		return
	}

	w.Header().Set("Content-Type", "application/yaml; charset=utf-8")
	w.WriteHeader(http.StatusOK)
	if r.Method == http.MethodHead {
		return
	}
	writeBody(w, r, content)
}

// handleAPI dispatches collection and individual signal requests against the same snapshot.
func (s *service) handleAPI(w http.ResponseWriter, r *http.Request, endpoint string) {
	if _, isCollection := apiToFile[endpoint]; !isCollection &&
		strings.HasPrefix(endpoint, "signals/") {
		s.handleSignalByID(w, r, strings.TrimPrefix(endpoint, "signals/"))
		return
	}
	if endpoint == "catalog" {
		writeJSON(w, r, http.StatusOK, s.catalogAll)
		return
	}
	fileName, ok := apiToFile[endpoint]
	if !ok {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	payload, ok := s.parsed[fileName]
	if !ok {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	writeJSON(w, r, http.StatusOK, payload)
}

// handleSignalByID adds the source type to a copy, preserving the original signal collection.
func (s *service) handleSignalByID(w http.ResponseWriter, r *http.Request, id string) {
	if id == "" || strings.Contains(id, "/") {
		http.NotFound(w, r)
		return
	}
	for endpoint, fileName := range apiToFile {
		if !strings.HasPrefix(endpoint, "signals/") {
			continue
		}
		payload := s.parsed[fileName]
		signals, ok := payload["signals"].([]any)
		if !ok {
			continue
		}
		for _, value := range signals {
			signal, ok := value.(map[string]any)
			if !ok || signal["id"] != id {
				continue
			}
			details := make(map[string]any, len(signal)+1)
			for key, value := range signal {
				details[key] = value
			}
			details["type"] = strings.TrimPrefix(endpoint, "signals/")
			writeJSON(w, r, http.StatusOK, details)
			return
		}
	}
	http.NotFound(w, r)
}

// writeJSON encodes before committing headers so invalid payloads can return 500.
// HEAD preserves the normal headers without encoding or sending the body.
func writeJSON(w http.ResponseWriter, r *http.Request, status int, payload any) {
	if r.Method == http.MethodHead {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		return
	}
	var body bytes.Buffer
	if err := json.NewEncoder(&body).Encode(payload); err != nil {
		log.Printf("encode JSON response for %s %s: %v", r.Method, r.URL.Path, err)
		http.Error(w, http.StatusText(http.StatusInternalServerError), http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	writeBody(w, r, body.Bytes())
}

// writeBody logs transport failures after headers are committed; another response cannot repair them.
func writeBody(w http.ResponseWriter, r *http.Request, body []byte) {
	if _, err := w.Write(body); err != nil {
		log.Printf("write response for %s %s: %v", r.Method, r.URL.Path, err)
	}
}
