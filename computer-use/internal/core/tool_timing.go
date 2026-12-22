package core

import (
	"encoding/json"
	"os"
	"path/filepath"
	"sync"
	"time"
)

// toolTiming collects host-side stage times for one tool call. The provider
// round trips it sees are the calls made while the tool runs; nested tool
// calls get their own collector and restore the outer one when they finish.
type toolTiming struct {
	started       time.Time
	providerNanos int64
	providerCalls int
	requestIDs    []string
}

var (
	toolTimingMu     sync.Mutex
	activeToolTiming *toolTiming
)

// beginToolTiming starts a collector for one tool call and returns the one it
// replaces, which finishToolTiming restores.
func beginToolTiming() (*toolTiming, *toolTiming) {
	timing := &toolTiming{started: time.Now()}
	toolTimingMu.Lock()
	previous := activeToolTiming
	activeToolTiming = timing
	toolTimingMu.Unlock()
	return timing, previous
}

// RecordProviderRoundTrip adds one provider request's round trip (write, the
// provider's work, read and decode) to the tool call in progress. It does
// nothing outside a tool call.
func RecordProviderRoundTrip(requestID string, elapsed time.Duration) {
	toolTimingMu.Lock()
	defer toolTimingMu.Unlock()
	if activeToolTiming == nil {
		return
	}
	activeToolTiming.providerNanos += elapsed.Nanoseconds()
	activeToolTiming.providerCalls++
	activeToolTiming.requestIDs = append(activeToolTiming.requestIDs, requestID)
}

// finishToolTiming ends a collector and, when COMPUTER_USE_TRACE_FILE is set,
// appends a tool_timing line. The provider's own phase times arrive as
// linux_provider_diagnostic lines with the same request ids; the total is
// measured here, so the host part is the time outside every provider round
// trip. The trace is diagnostic only and never reaches the model.
func finishToolTiming(timing, previous *toolTiming, tool, action string) {
	toolTimingMu.Lock()
	activeToolTiming = previous
	toolTimingMu.Unlock()

	path := TracePath()
	if path == "" {
		return
	}
	total := time.Since(timing.started)
	roundTrip := time.Duration(timing.providerNanos)
	record := map[string]any{
		"kind":                  "tool_timing",
		"at":                    time.Now().Format(time.RFC3339Nano),
		"tool":                  tool,
		"action":                action,
		"total_ms":              millis(total),
		"provider_roundtrip_ms": millis(roundTrip),
		"host_ms":               millis(total - roundTrip),
		"provider_calls":        timing.providerCalls,
		"request_ids":           timing.requestIDs,
	}
	line, err := json.Marshal(record)
	if err != nil {
		return
	}
	if dir := filepath.Dir(path); dir != "" && dir != "." {
		if os.MkdirAll(dir, 0o755) != nil {
			return
		}
	}
	file, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer file.Close()
	file.Write(append(line, '\n'))
}

func millis(d time.Duration) float64 {
	return float64(d.Microseconds()) / 1000
}

// toolTimingAction names the action of a GUI or AX call for the trace: the
// AX mode or the GUI action types. It reads arguments only, never results.
func toolTimingAction(args map[string]any) string {
	if mode, ok := args["mode"].(string); ok && mode != "" {
		return mode
	}
	actions, ok := args["actions"].([]any)
	if !ok {
		return ""
	}
	kinds := ""
	for _, raw := range actions {
		action, ok := raw.(map[string]any)
		if !ok {
			continue
		}
		kind, _ := action["type"].(string)
		if kinds != "" {
			kinds += ","
		}
		kinds += kind
	}
	return kinds
}
