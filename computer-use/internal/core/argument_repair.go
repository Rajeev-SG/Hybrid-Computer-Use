package core

import (
	"encoding/json"
	"math"

	"github.com/microsoft/Hybrid-Computer-Use/computer-use/internal/contract"
)

// A rejected call costs the caller a full model turn. The repairs here cover
// calls that break the published schema but have one possible meaning, which
// the error text would only ask the caller to spell out:
//
//   - a GUI batch that ends with a screenshot action: every batch already
//     returns one;
//   - a GUI action padded with fields that say nothing: an empty list or null;
//   - a GUI wait with a duration: that many one-second waits;
//   - a GUI open that names its target as a path, file, app, name, url, text
//     or value;
//   - an AX observe with a query: a find;
//   - an AX observe or find that names no window: the focused window;
//   - an AX observe that asks for no evidence: the default tree;
//   - an AX wait step that names no condition, after an input step: settle.
//
// Everything else reaches the schema unchanged and is rejected there. A
// repair never adds input or changes the target of an input step. A field
// with a value is never dropped: a wait with a position may have been meant
// as a click, and the input after it would then go to the wrong place.

// repairToolArguments returns args, or a repaired copy.
func (s *Service) repairToolArguments(name string, args map[string]any) map[string]any {
	switch name {
	case contract.PublicToolGUI:
		return repairGUIArguments(args)
	case contract.PublicToolAX:
		return s.repairAXArguments(args)
	}
	return args
}

func repairGUIArguments(args map[string]any) map[string]any {
	actions, ok := args["actions"].([]any)
	if !ok || len(actions) == 0 {
		return args
	}
	repaired := []any{}
	changed := false
	for index, raw := range actions {
		action, ok := raw.(map[string]any)
		if !ok {
			return args
		}
		if trimmed, ok := trimGUIPadding(action); ok {
			action, raw = trimmed, trimmed
			changed = true
		}
		switch action["type"] {
		case "screenshot":
			if index > 0 && index == len(actions)-1 && len(action) == 1 {
				changed = true
				continue
			}
		case "wait":
			if seconds, ok := guiWaitSeconds(action); ok {
				for range seconds {
					repaired = append(repaired, map[string]any{"type": "wait"})
				}
				changed = true
				continue
			}
		}
		if target, ok := guiOpenTarget(action); ok {
			raw = map[string]any{"type": "open", "target": target}
			changed = true
		}
		repaired = append(repaired, raw)
	}
	if !changed {
		return args
	}
	copied := contract.CloneObject(args)
	copied["actions"] = repaired
	return copied
}

// trimGUIPadding removes fields without meaning from an action. Models that
// fill every field of the action union send them. The keys of a keypress and
// the path of a drag are what the action is about, so they stay.
func trimGUIPadding(action map[string]any) (map[string]any, bool) {
	padding := func(field string, value any) bool {
		if action["type"] == "keypress" && field == "keys" || action["type"] == "drag" && field == "path" {
			return false
		}
		list, ok := value.([]any)
		return value == nil || ok && len(list) == 0
	}
	trimmed := map[string]any{}
	for field, value := range action {
		if !padding(field, value) {
			trimmed[field] = value
		}
	}
	return trimmed, len(trimmed) < len(action)
}

// guiOpenTarget reads the target of an open that gives it under another name.
func guiOpenTarget(action map[string]any) (string, bool) {
	if action["type"] != "open" || len(action) != 2 {
		return "", false
	}
	for _, field := range []string{"path", "file", "app", "name", "url", "text", "value"} {
		if target, ok := action[field].(string); ok {
			return target, true
		}
	}
	return "", false
}

// guiWaitSeconds reads the one duration field of a wait, in whole seconds.
func guiWaitSeconds(action map[string]any) (int, bool) {
	if len(action) != 2 {
		return 0, false
	}
	for field, scale := range map[string]float64{
		"timeout_ms": 1000, "ms": 1000, "duration_ms": 1000, "seconds": 1, "duration": 1,
	} {
		if raw, present := action[field]; present {
			value, ok := repairNumber(raw)
			if !ok || value <= 0 || value/scale > contract.GUIMaxTotalWait {
				return 0, false
			}
			return int(math.Ceil(value / scale)), true
		}
	}
	return 0, false
}

func repairNumber(raw any) (float64, bool) {
	switch typed := raw.(type) {
	case json.Number:
		value, err := typed.Float64()
		return value, err == nil
	case float64:
		return typed, true
	case int:
		return float64(typed), true
	}
	return 0, false
}

func (s *Service) repairAXArguments(args map[string]any) map[string]any {
	copied := contract.CloneObject(args)
	changed := false
	switch args["mode"] {
	case contract.AXModeObserve:
		if query, ok := args["query"].(map[string]any); ok && len(query) > 0 {
			copied["mode"] = contract.AXModeFind
			delete(copied, "observe")
			s.repairAXWindow(copied)
			return copied
		}
		if args["observe"] == contract.ObserveNone {
			delete(copied, "observe")
			changed = true
		}
		changed = s.repairAXWindow(copied) || changed
	case contract.AXModeFind:
		changed = s.repairAXWindow(copied)
	case contract.AXModeAct:
		changed = repairAXWaits(copied)
	}
	if !changed {
		return args
	}
	return copied
}

// repairAXWindow points a read without a window at the focused one. A read
// sends no input, so the worst case is a tree of the wrong window, which
// names itself in the result.
func (s *Service) repairAXWindow(args map[string]any) bool {
	for _, field := range []string{"app", "window_ref", "cursor", "root", "read_text"} {
		if _, present := args[field]; present {
			return false
		}
	}
	window, err := s.resolveFocusedWindow()
	if err != nil || window == nil || window.ref == "" {
		return false
	}
	args["window_ref"] = window.ref
	return true
}

func repairAXWaits(args map[string]any) bool {
	actions, ok := args["actions"].([]any)
	if !ok || contract.Ablated(contract.AblateWait) {
		return false
	}
	repaired := make([]any, len(actions))
	changed, input := false, false
	for index, raw := range actions {
		repaired[index] = raw
		step, ok := raw.(map[string]any)
		if !ok {
			return false
		}
		if step["type"] != "wait" {
			input = true
			continue
		}
		_, timed := step["timeout_ms"]
		if input && (len(step) == 1 || len(step) == 2 && timed) {
			settle := contract.CloneObject(step)
			settle["settle"] = true
			repaired[index] = settle
			changed = true
		}
	}
	if changed {
		args["actions"] = repaired
	}
	return changed
}
