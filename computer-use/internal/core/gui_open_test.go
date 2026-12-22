package core

import (
	"testing"

	"github.com/microsoft/Hybrid-Computer-Use/computer-use/internal/contract"
)

func TestGUIOpenReachesOnlyTheLinuxProvider(t *testing.T) {
	for platform, accepted := range map[string]bool{"linux": true, "darwin": false, "windows": false} {
		backend := &platformRecordingBackend{
			recordingPlatformBackend: &recordingPlatformBackend{
				desktopResponse: &ProviderDesktopResult{OK: true},
			},
			platform: platform,
		}
		result := NewServiceWithBackend(backend).CallForModel(contract.PublicToolGUI, map[string]any{
			"actions": []any{map[string]any{"type": "open", "target": "~/Documents"}},
		}, false)
		if reached := len(backend.desktopRequests) == 1; reached != accepted {
			t.Fatalf("%s: open reached the provider = %v: %s", platform, reached, ResultText(result))
		}
		if accepted && backend.desktopRequests[0].Actions[0].Target != "~/Documents" {
			t.Fatalf("open lost its target: %+v", backend.desktopRequests[0].Actions)
		}
		if !accepted && !result.IsError {
			t.Fatalf("%s: open must be rejected", platform)
		}
	}
}

func TestGUIOpenCountsAgainstTheWaitBudget(t *testing.T) {
	backend := &platformRecordingBackend{recordingPlatformBackend: &recordingPlatformBackend{}, platform: "linux"}
	open := map[string]any{"type": "open", "target": "Files"}
	result := NewServiceWithBackend(backend).CallForModel(contract.PublicToolGUI, map[string]any{
		"actions": []any{open, open, open},
	}, false)
	if !result.IsError || len(backend.desktopRequests) != 0 {
		t.Fatalf("three opens exceed the wait budget: %s", ResultText(result))
	}
}
