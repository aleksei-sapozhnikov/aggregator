package catalog

import (
	"fmt"
	"strings"

	"gopkg.in/yaml.v3"
)

// validateCatalogFile checks YAML syntax for all files and selected fields for items, dependencies, and signals.
// It intentionally does not enforce published schemas or cross-file references.
func validateCatalogFile(name string, content []byte) error {
	var payload map[string]any
	if err := yaml.Unmarshal(content, &payload); err != nil {
		return fmt.Errorf("%s: invalid yaml: %w", name, err)
	}
	switch name {
	case "catalog-items.yaml":
		items, err := requireArray(payload, "items")
		if err != nil {
			return fmt.Errorf("%s: %w", name, err)
		}
		for i, row := range items {
			entry, ok := row.(map[string]any)
			if !ok {
				return fmt.Errorf("%s: items[%d] must be an object", name, i)
			}
			if err := requireText(entry, "id"); err != nil {
				return fmt.Errorf("%s: items[%d].id: %w", name, i, err)
			}
			if err := requireText(entry, "title"); err != nil {
				return fmt.Errorf("%s: items[%d].title: %w", name, i, err)
			}
			if err := optionalText(entry, "shortDescription"); err != nil {
				return fmt.Errorf("%s: items[%d].shortDescription: %w", name, i, err)
			}
			if err := optionalText(entry, "fullDescription"); err != nil {
				return fmt.Errorf("%s: items[%d].fullDescription: %w", name, i, err)
			}
		}
	case "catalog-dependencies.yaml":
		deps, err := requireArray(payload, "dependencies")
		if err != nil {
			return fmt.Errorf("%s: %w", name, err)
		}
		for i, row := range deps {
			entry, ok := row.(map[string]any)
			if !ok {
				return fmt.Errorf("%s: dependencies[%d] must be an object", name, i)
			}
			if err := requireText(entry, "sourceId"); err != nil {
				return fmt.Errorf("%s: dependencies[%d].sourceId: %w", name, i, err)
			}
			if err := requireText(entry, "targetId"); err != nil {
				return fmt.Errorf("%s: dependencies[%d].targetId: %w", name, i, err)
			}
		}
	case "signals-http-poll.yaml":
		signals, err := requireArray(payload, "signals")
		if err != nil {
			return fmt.Errorf("%s: %w", name, err)
		}
		for i, row := range signals {
			entry, ok := row.(map[string]any)
			if !ok {
				return fmt.Errorf("%s: signals[%d] must be an object", name, i)
			}
			if err := requireText(entry, "id"); err != nil {
				return fmt.Errorf("%s: signals[%d].id: %w", name, i, err)
			}
			if err := requireText(entry, "itemId"); err != nil {
				return fmt.Errorf("%s: signals[%d].itemId: %w", name, i, err)
			}
			if err := requireText(entry, "url"); err != nil {
				return fmt.Errorf("%s: signals[%d].url: %w", name, i, err)
			}
		}
	}
	return nil
}

// requireArray rejects missing or null collections; an explicit empty array is valid.
func requireArray(payload map[string]any, field string) ([]any, error) {
	raw, ok := payload[field]
	if !ok {
		return nil, fmt.Errorf("missing field %q", field)
	}
	result, ok := raw.([]any)
	if !ok {
		return nil, fmt.Errorf("field %q must be an array", field)
	}
	return result, nil
}

// requireText rejects missing, non-string, and whitespace-only values without normalizing stored text.
func requireText(payload map[string]any, field string) error {
	raw, ok := payload[field]
	if !ok {
		return fmt.Errorf("missing field")
	}
	value, ok := raw.(string)
	if !ok {
		return fmt.Errorf("must be a string")
	}
	if strings.TrimSpace(value) == "" {
		return fmt.Errorf("must be non-empty")
	}
	return nil
}

// optionalText permits omitted or null descriptions but requires nonblank text when supplied.
func optionalText(payload map[string]any, field string) error {
	raw, ok := payload[field]
	if !ok || raw == nil {
		return nil
	}
	value, ok := raw.(string)
	if !ok {
		return fmt.Errorf("must be a string")
	}
	if strings.TrimSpace(value) == "" {
		return fmt.Errorf("must be non-empty")
	}
	return nil
}
