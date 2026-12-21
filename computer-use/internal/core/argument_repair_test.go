package core

import (
	"encoding/json"
	"testing"

	"github.com/microsoft/Hybrid-Computer-Use/computer-use/internal/contract"
)

func decodeRepairArguments(t *testing.T, text string) map[string]any {
	t.Helper()
	var args map[string]any
	if err := json.Unmarshal([]byte(text), &args); err != nil {
		t.Fatal(err)
	}
	return args
}

func TestArgumentRepairCoversOnlyUnambiguousCalls(t *testing.T) {
	windows := editorApps(
		testWindow{testHandleReport, "Report", false},
		testWindow{testHandleNotes, "Notes", true},
	)
	for name, test := range map[string]struct{ tool, args, want string }{
		"trailing screenshot is dropped": {contract.PublicToolGUI,
			`{"actions":[{"type":"click","x":1,"y":2},{"type":"screenshot"}]}`,
			`{"actions":[{"type":"click","x":1,"y":2}]}`},
		"lone screenshot stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"screenshot"}]}`, `{"actions":[{"type":"screenshot"}]}`},
		"screenshot before input stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"screenshot"},{"type":"wait"}]}`,
			`{"actions":[{"type":"screenshot"},{"type":"wait"}]}`},
		"wait duration rounds up to whole waits": {contract.PublicToolGUI,
			`{"actions":[{"type":"wait","timeout_ms":1500}]}`,
			`{"actions":[{"type":"wait"},{"type":"wait"}]}`},
		"wait beyond the batch budget stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"wait","seconds":60}]}`, `{"actions":[{"type":"wait","seconds":60}]}`},
		"wait with an unknown field stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"wait","until":"idle"}]}`, `{"actions":[{"type":"wait","until":"idle"}]}`},
		"padding is dropped": {contract.PublicToolGUI,
			`{"actions":[{"type":"click","x":1,"y":2,"keys":[]},{"type":"wait","keys":[],"x":null},{"type":"open","target":"Files","keys":[]}]}`,
			`{"actions":[{"type":"click","x":1,"y":2},{"type":"wait"},{"type":"open","target":"Files"}]}`},
		"wait with a position stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"wait","x":500,"y":300},{"type":"type","text":"a"}]}`,
			`{"actions":[{"type":"wait","x":500,"y":300},{"type":"type","text":"a"}]}`},
		"wait at the origin stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"wait","x":0,"y":0}]}`, `{"actions":[{"type":"wait","x":0,"y":0}]}`},
		"wait with keys stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"type","text":"a"},{"type":"wait","keys":["ESCAPE"]},{"type":"keypress","keys":["ENTER"]}]}`,
			`{"actions":[{"type":"type","text":"a"},{"type":"wait","keys":["ESCAPE"]},{"type":"keypress","keys":["ENTER"]}]}`},
		"open with an unknown field stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"open","mode":"new"}]}`, `{"actions":[{"type":"open","mode":"new"}]}`},
		"a field with a value stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"click","x":1,"y":2,"ref":"r1"}]}`,
			`{"actions":[{"type":"click","x":1,"y":2,"ref":"r1"}]}`},
		"open accepts a path field as its target": {contract.PublicToolGUI,
			`{"actions":[{"type":"open","path":"~/a.txt"}]}`, `{"actions":[{"type":"open","target":"~/a.txt"}]}`},
		"open with two names stays": {contract.PublicToolGUI,
			`{"actions":[{"type":"open","path":"~/a.txt","app":"Editor"}]}`,
			`{"actions":[{"type":"open","path":"~/a.txt","app":"Editor"}]}`},
		"observe without a window reads the focused one": {contract.PublicToolAX,
			`{"mode":"observe","observe":"none"}`, `{"mode":"observe","window_ref":"w2"}`},
		"observe with a query is a find": {contract.PublicToolAX,
			`{"mode":"observe","window_ref":"w1","query":{"role":"button"}}`,
			`{"mode":"find","window_ref":"w1","query":{"role":"button"}}`},
		"observe with a window stays": {contract.PublicToolAX,
			`{"mode":"observe","window_ref":"w1"}`, `{"mode":"observe","window_ref":"w1"}`},
		"find without a window searches the focused one": {contract.PublicToolAX,
			`{"mode":"find","query":"Save"}`, `{"mode":"find","query":"Save","window_ref":"w2"}`},
		"bare wait after input settles": {contract.PublicToolAX,
			`{"mode":"act","actions":[{"type":"click","ref":"r1"},{"type":"wait","timeout_ms":500}]}`,
			`{"mode":"act","actions":[{"type":"click","ref":"r1"},{"type":"wait","timeout_ms":500,"settle":true}]}`},
		"bare wait before input stays": {contract.PublicToolAX,
			`{"mode":"act","actions":[{"type":"wait"}]}`, `{"mode":"act","actions":[{"type":"wait"}]}`},
		"wait with a condition stays": {contract.PublicToolAX,
			`{"mode":"act","actions":[{"type":"click","ref":"r1"},{"type":"wait","window":"Save"}]}`,
			`{"mode":"act","actions":[{"type":"click","ref":"r1"},{"type":"wait","window":"Save"}]}`},
	} {
		t.Run(name, func(t *testing.T) {
			service, _ := windowScriptService(windows)
			args := decodeRepairArguments(t, test.args)
			got, _ := json.Marshal(service.repairToolArguments(test.tool, args))
			want, _ := json.Marshal(decodeRepairArguments(t, test.want))
			if string(got) != string(want) {
				t.Fatalf("repaired to %s, want %s", got, want)
			}
			after, _ := json.Marshal(args)
			before, _ := json.Marshal(decodeRepairArguments(t, test.args))
			if string(after) != string(before) {
				t.Fatalf("repair changed the caller's arguments: %s", after)
			}
		})
	}
}

func TestArgumentRepairWithoutAFocusedWindowLeavesTheRead(t *testing.T) {
	service, _ := windowScriptService(editorApps(testWindow{testHandleReport, "Report", false}))
	args := service.repairToolArguments(contract.PublicToolAX, map[string]any{"mode": "observe"})
	if _, present := args["window_ref"]; present {
		t.Fatalf("a read was pointed at an unfocused window: %v", args)
	}
}
