package core

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestToolTimingRecordsProviderRoundTripsIntoTraceLine(t *testing.T) {
	tracePath := filepath.Join(t.TempDir(), "trace.jsonl")
	t.Setenv("COMPUTER_USE_TRACE_FILE", tracePath)

	timing, previous := beginToolTiming()
	RecordProviderRoundTrip("req-1", 30*time.Millisecond)
	RecordProviderRoundTrip("req-2", 20*time.Millisecond)
	time.Sleep(60 * time.Millisecond)
	finishToolTiming(timing, previous, "GUI", "screenshot,wait")

	raw, err := os.ReadFile(tracePath)
	if err != nil {
		t.Fatal(err)
	}
	var record map[string]any
	if err := json.Unmarshal(raw, &record); err != nil {
		t.Fatalf("trace line is not JSON: %v", err)
	}
	if record["kind"] != "tool_timing" || record["tool"] != "GUI" || record["action"] != "screenshot,wait" {
		t.Fatalf("unexpected identity fields: %v", record)
	}
	if record["provider_calls"] != float64(2) {
		t.Fatalf("provider_calls = %v, want 2", record["provider_calls"])
	}
	if got := record["provider_roundtrip_ms"].(float64); got != 50 {
		t.Fatalf("provider_roundtrip_ms = %v, want 50", got)
	}
	total := record["total_ms"].(float64)
	host := record["host_ms"].(float64)
	if host < 0 || total < 50 || host+50 < total-0.5 || host+50 > total+0.5 {
		t.Fatalf("host_ms %v and total_ms %v do not split into the round trip", host, total)
	}
}

func TestToolTimingIgnoresRoundTripsOutsideToolCall(t *testing.T) {
	t.Setenv("COMPUTER_USE_TRACE_FILE", "")
	RecordProviderRoundTrip("orphan", time.Millisecond)
	timing, previous := beginToolTiming()
	finishToolTiming(timing, previous, "AX", "observe")
	if timing.providerCalls != 0 {
		t.Fatalf("round trip outside a call was counted")
	}
}

func TestToolTimingNestedCallRestoresOuterCollector(t *testing.T) {
	outer, outerPrevious := beginToolTiming()
	inner, innerPrevious := beginToolTiming()
	RecordProviderRoundTrip("inner", time.Millisecond)
	finishToolTiming(inner, innerPrevious, "AX", "find")
	RecordProviderRoundTrip("outer", time.Millisecond)
	finishToolTiming(outer, outerPrevious, "GUI", "click")
	if inner.providerCalls != 1 || outer.providerCalls != 1 {
		t.Fatalf("inner=%d outer=%d, want 1 and 1", inner.providerCalls, outer.providerCalls)
	}
}

func TestToolTimingActionNamesModesAndActionTypes(t *testing.T) {
	if got := toolTimingAction(map[string]any{"mode": "find"}); got != "find" {
		t.Fatalf("mode action = %q", got)
	}
	args := map[string]any{"actions": []any{
		map[string]any{"type": "click", "x": 1},
		map[string]any{"type": "wait", "seconds": 0.5},
	}}
	if got := toolTimingAction(args); got != "click,wait" {
		t.Fatalf("gui action = %q", got)
	}
}
