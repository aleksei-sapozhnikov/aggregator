package catalog

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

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

func TestNewServiceRejectsInvalidYAML(t *testing.T) {
	dir := copyAssets(t, "../../catalog/empty", requiredFiles)
	if err := os.WriteFile(filepath.Join(dir, "catalog-contacts.yaml"), []byte("contacts: ["), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := newService(dir, "../../schemas"); err == nil || !strings.Contains(err.Error(), "catalog-contacts.yaml: invalid yaml") {
		t.Fatalf("newService() error = %v; want invalid YAML context", err)
	}
}

func TestParsedCatalogPayloadsRejectsInvalidYAML(t *testing.T) {
	if _, err := parsedCatalogPayloads(map[string][]byte{"broken.yaml": []byte("[")}); err == nil || !strings.Contains(err.Error(), "broken.yaml") {
		t.Fatalf("parsedCatalogPayloads() error = %v; want filename context", err)
	}
}
