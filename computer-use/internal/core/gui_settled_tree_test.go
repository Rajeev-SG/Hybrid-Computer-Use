package core

import "testing"

func TestGUISettledTreeIsOffByDefault(t *testing.T) {
	t.Setenv(GUISettledTreeEnv, "")
	result := TextResult("evidence", false)
	before := len(result.Content)
	var s *Service
	s.attachGUISettledTree(&result)
	if len(result.Content) != before {
		t.Fatalf("content changed with the switch off: got %d items, want %d", len(result.Content), before)
	}
}
