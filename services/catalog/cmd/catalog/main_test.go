package main

import "testing"

// TestDefaultIfBlank preserves environment defaults and whitespace trimming.
func TestDefaultIfBlank(t *testing.T) {
	for _, test := range []struct{ input, want string }{
		{"", "fallback"},
		{" \t\n", "fallback"},
		{" ./catalog/demo \t", "./catalog/demo"},
	} {
		if got := defaultIfBlank(test.input, "fallback"); got != test.want {
			t.Errorf("defaultIfBlank(%q) = %q, want %q", test.input, got, test.want)
		}
	}
}
