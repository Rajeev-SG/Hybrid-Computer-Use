package core

import (
	"os"
	"strings"

	"github.com/microsoft/Hybrid-Computer-Use/computer-use/internal/contract"
)

// GUISettledTreeEnv is an opt-in switch. When it is "1", a GUI input batch
// that succeeded also returns the accessibility tree of the window that now
// holds keyboard focus, so the follow-up AX observe call is not needed. The
// full-desktop screenshot that every GUI result carries stays the fallback
// when no window is focused. Off by default: the tool contract, its
// descriptions and the default result are unchanged.
const GUISettledTreeEnv = "COMPUTER_USE_GUI_SETTLED_TREE"

func guiSettledTreeEnabled() bool {
	return strings.TrimSpace(os.Getenv(GUISettledTreeEnv)) == "1"
}

// attachGUISettledTree appends the focused window's tree to a successful GUI
// result. A failure to read the tree leaves the result as it was.
func (s *Service) attachGUISettledTree(result *ToolCallResult) {
	if !guiSettledTreeEnabled() || result.IsError {
		return
	}
	focus, argErr := s.resolveFocusedWindow()
	if argErr != nil || focus == nil {
		return
	}
	tree := s.axObserve(&axRequest{
		mode:      contract.AXModeObserve,
		windowRef: focus.ref,
		observe:   contract.ObserveTree,
	}, observation{mode: contract.ObserveTree})
	if tree.IsError || len(tree.Content) == 0 {
		return
	}
	result.Content = append(result.Content, tree.Content...)
}
