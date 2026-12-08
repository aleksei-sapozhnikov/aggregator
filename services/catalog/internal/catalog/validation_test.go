package catalog

import (
	"strings"
	"testing"
)

// TestCatalogItemsAcceptOptionalDescriptions preserves compatibility with legacy items and multiline text.
func TestCatalogItemsAcceptOptionalDescriptions(t *testing.T) {
	content := []byte(strings.TrimSpace(`
items:
  - id: checkout
    title: Checkout
    shortDescription: Handles customer checkout.
    fullDescription: |
      Checkout lets customers submit orders.

      It coordinates the order flow.
  - id: legacy
    title: Legacy
`) + "\n")

	if err := validateCatalogFile("catalog-items.yaml", content); err != nil {
		t.Fatalf("validateCatalogFile() unexpected error: %v", err)
	}
}

// TestValidationContracts preserves selected field checks without expanding validation to other collections.
func TestValidationContracts(t *testing.T) {
	for _, test := range []struct {
		name, content, wantError string
	}{
		{"catalog-items.yaml", "items: []", ""},
		{"catalog-items.yaml", "{}", "missing field"},
		{"catalog-items.yaml", "items: null", "must be an array"},
		{"catalog-items.yaml", "items: [text]", "items[0] must be an object"},
		{"catalog-items.yaml", "items: [{title: Name}]", "items[0].id"},
		{"catalog-items.yaml", "items: [{id: 1, title: Name}]", "must be a string"},
		{"catalog-items.yaml", "items: [{id: ' ', title: Name}]", "must be non-empty"},
		{"catalog-items.yaml", "items: [{id: item}]", "items[0].title"},
		{"catalog-items.yaml", "items: [{id: item, title: Name, shortDescription: 5}]", "shortDescription"},
		{"catalog-items.yaml", "items: [{id: item, title: Name, shortDescription: null, fullDescription: null}]", ""},
		{"catalog-dependencies.yaml", "dependencies: []", ""},
		{"catalog-dependencies.yaml", "{}", "missing field"},
		{"catalog-dependencies.yaml", "dependencies: [text]", "dependencies[0] must be an object"},
		{"catalog-dependencies.yaml", "dependencies: [{}]", "sourceId"},
		{"catalog-dependencies.yaml", "dependencies: [{sourceId: source}]", "targetId"},
		{"catalog-dependencies.yaml", "dependencies: [{sourceId: source, targetId: target}]", ""},
		{"signals-http-poll.yaml", "signals: []", ""},
		{"signals-http-poll.yaml", "{}", "missing field"},
		{"signals-http-poll.yaml", "signals: [text]", "signals[0] must be an object"},
		{"signals-http-poll.yaml", "signals: [{}]", "signals[0].id"},
		{"signals-http-poll.yaml", "signals: [{id: check}]", "itemId"},
		{"signals-http-poll.yaml", "signals: [{id: check, itemId: item}]", "url"},
		{"signals-http-poll.yaml", "signals: [{id: check, itemId: item, url: 'http://example.test'}]", ""},
		{"catalog-contacts.yaml", "contacts: [", "invalid yaml"},
		{"catalog-contacts.yaml", "custom: value", ""},
	} {
		t.Run(test.name+"/"+test.content, func(t *testing.T) {
			err := validateCatalogFile(test.name, []byte(test.content))
			if test.wantError == "" {
				if err != nil {
					t.Fatalf("unexpected validation error: %v", err)
				}
			} else if err == nil || !strings.Contains(err.Error(), test.wantError) || !strings.Contains(err.Error(), test.name) {
				t.Fatalf("validation error = %v, want %q with filename context", err, test.wantError)
			}
		})
	}
}

// TestCatalogItemsRejectBlankOptionalDescriptions prevents empty descriptions from passing as useful text.
func TestCatalogItemsRejectBlankOptionalDescriptions(t *testing.T) {
	content := []byte(strings.TrimSpace(`
items:
  - id: checkout
    title: Checkout
    fullDescription: "   "
`) + "\n")

	err := validateCatalogFile("catalog-items.yaml", content)
	if err == nil {
		t.Fatal("validateCatalogFile() expected error")
	}
	if !strings.Contains(err.Error(), "fullDescription") {
		t.Fatalf("validateCatalogFile() error = %q, want fullDescription", err.Error())
	}
}
