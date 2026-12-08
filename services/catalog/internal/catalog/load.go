package catalog

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"

	"gopkg.in/yaml.v3"
)

// requiredFiles defines the complete startup snapshot, including empty collections.
var requiredFiles = []string{
	"catalog-items.yaml",
	"catalog-dependencies.yaml",
	"catalog-contacts.yaml",
	"catalog-item-contacts.yaml",
	"catalog-actors.yaml",
	"catalog-item-actors.yaml",
	"catalog-actors-contacts.yaml",
	"signals-http-poll.yaml",
}

// requiredSchemaFiles lists published schema assets; their contents are served without validation.
var requiredSchemaFiles = []string{
	"catalog-items.schema.yaml",
	"catalog-dependencies.schema.yaml",
	"catalog-contacts.schema.yaml",
	"catalog-item-contacts.schema.yaml",
	"catalog-actors.schema.yaml",
	"catalog-item-actors.schema.yaml",
	"catalog-actors-contacts.schema.yaml",
	"signals-http-poll.schema.yaml",
}

// service owns an immutable startup snapshot shared by concurrent HTTP requests.
// Its maps and byte slices must not be mutated after initialization.
type service struct {
	files      map[string][]byte
	parsed     map[string]map[string]any
	schemas    map[string][]byte
	catalogAll map[string]any
}

// newService requires every data and schema file so the server never exposes a partial snapshot.
// Only selected catalog fields are validated; schemas are published for consumers.
func newService(baseDir string, schemaDir string) (*service, error) {
	files := make(map[string][]byte, len(requiredFiles))
	for _, name := range requiredFiles {
		content, err := readRequiredFile(baseDir, name)
		if err != nil {
			return nil, err
		}
		if err := validateCatalogFile(name, content); err != nil {
			return nil, err
		}
		files[name] = content
	}

	schemas := make(map[string][]byte, len(requiredSchemaFiles))
	for _, name := range requiredSchemaFiles {
		content, err := readRequiredFile(schemaDir, name)
		if err != nil {
			return nil, err
		}
		schemas[name] = content
	}

	parsed, err := parsedCatalogPayloads(files)
	if err != nil {
		return nil, err
	}
	return &service{
		files:   files,
		parsed:  parsed,
		schemas: schemas,
		catalogAll: map[string]any{
			"items":         parsed["catalog-items.yaml"]["items"],
			"dependencies":  parsed["catalog-dependencies.yaml"]["dependencies"],
			"contacts":      parsed["catalog-contacts.yaml"]["contacts"],
			"itemContacts":  parsed["catalog-item-contacts.yaml"]["itemContacts"],
			"actors":        parsed["catalog-actors.yaml"]["actors"],
			"itemActors":    parsed["catalog-item-actors.yaml"]["itemActors"],
			"actorContacts": resolveActorContacts(parsed["catalog-actors-contacts.yaml"]),
		},
	}, nil
}

// readRequiredFile reads a trusted startup path and identifies missing required assets.
func readRequiredFile(baseDir string, fileName string) ([]byte, error) {
	path := filepath.Join(baseDir, fileName)
	content, err := os.ReadFile(path)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return nil, errors.New("missing file: " + path)
		}
		return nil, fmt.Errorf("read %s: %w", path, err)
	}
	return content, nil
}

// parsedCatalogPayloads prepares JSON views and fails rather than dropping an unreadable collection.
func parsedCatalogPayloads(files map[string][]byte) (map[string]map[string]any, error) {
	result := make(map[string]map[string]any, len(files))
	for name, content := range files {
		payload := map[string]any{}
		if err := yaml.Unmarshal(content, &payload); err != nil {
			return nil, fmt.Errorf("%s: invalid yaml: %w", name, err)
		}
		result[name] = payload
	}
	return result, nil
}

// resolveActorContacts prefers the canonical key while accepting the legacy actorsContacts spelling.
func resolveActorContacts(payload map[string]any) any {
	if payload == nil {
		return nil
	}
	if value, ok := payload["actorContacts"]; ok {
		return value
	}
	return payload["actorsContacts"]
}
