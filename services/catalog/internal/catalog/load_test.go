package catalog

import (
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

// copyAssets gives startup failure tests private files without altering shipped configuration.
func copyAssets(t *testing.T, source string, names []string) string {
	t.Helper()
	dir := t.TempDir()
	for _, name := range names {
		content, err := os.ReadFile(filepath.Join(source, name))
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, name), content, 0600); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

// TestNewHandlerRequiresCompleteSnapshot prevents partial catalogs from being served after startup.
func TestNewHandlerRequiresCompleteSnapshot(t *testing.T) {
	for _, name := range requiredFiles {
		t.Run(name, func(t *testing.T) {
			dir := copyAssets(t, "../../catalog/empty", requiredFiles)
			if err := os.Remove(filepath.Join(dir, name)); err != nil {
				t.Fatal(err)
			}
			handler, err := NewHandler(dir, "../../schemas")
			if handler != nil || err == nil || !strings.Contains(err.Error(), name) {
				t.Fatalf("NewHandler() = %v, %v; want missing %s", handler, err, name)
			}
		})
	}
	for _, name := range requiredSchemaFiles {
		t.Run(name, func(t *testing.T) {
			dir := copyAssets(t, "../../schemas", requiredSchemaFiles)
			if err := os.Remove(filepath.Join(dir, name)); err != nil {
				t.Fatal(err)
			}
			if _, err := NewHandler("../../catalog/empty", dir); err == nil || !strings.Contains(err.Error(), name) {
				t.Fatalf("NewHandler() error = %v; want missing %s", err, name)
			}
		})
	}
}

// TestNewServiceRejectsInvalidYAML checks syntax even for collections without field validation.
func TestNewServiceRejectsInvalidYAML(t *testing.T) {
	dir := copyAssets(t, "../../catalog/empty", requiredFiles)
	if err := os.WriteFile(filepath.Join(dir, "catalog-contacts.yaml"), []byte("contacts: ["), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := newService(dir, "../../schemas"); err == nil || !strings.Contains(err.Error(), "catalog-contacts.yaml: invalid yaml") {
		t.Fatalf("newService() error = %v; want invalid YAML context", err)
	}
}

// TestParsedCatalogPayloadsRejectsInvalidYAML guards against silently disappearing JSON collections.
func TestParsedCatalogPayloadsRejectsInvalidYAML(t *testing.T) {
	if _, err := parsedCatalogPayloads(map[string][]byte{"broken.yaml": []byte("[")}); err == nil || !strings.Contains(err.Error(), "broken.yaml") {
		t.Fatalf("parsedCatalogPayloads() error = %v; want filename context", err)
	}
}

// TestResolveActorContacts preserves the legacy alias and canonical-key precedence, including null.
func TestResolveActorContacts(t *testing.T) {
	for _, test := range []struct {
		name    string
		payload map[string]any
		want    any
	}{
		{"absent", nil, nil},
		{"legacy", map[string]any{"actorsContacts": []any{"legacy"}}, []any{"legacy"}},
		{"canonical", map[string]any{"actorContacts": []any{}, "actorsContacts": []any{"legacy"}}, []any{}},
		{"null canonical", map[string]any{"actorContacts": nil, "actorsContacts": []any{"legacy"}}, nil},
	} {
		t.Run(test.name, func(t *testing.T) {
			if got := resolveActorContacts(test.payload); !reflect.DeepEqual(got, test.want) {
				t.Fatalf("resolveActorContacts() = %v, want %v", got, test.want)
			}
		})
	}
}
