package apiinventory

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"regexp"
	"sync"
)

const UIActionStoreDir = "crawl-ui-actions"
const maxActionsPerTask = 4096

var actionIDPattern = regexp.MustCompile(`^[0-9a-f]{32}$`)
var actionStoreMu sync.Mutex

func privateActionDir(p string) bool {
	st, err := os.Lstat(p)
	return err == nil && st.IsDir() && st.Mode().Perm() == 0700
}

// SaveUIActionDeclaration accepts only server-created declarations. The root
// must already be protected by privileged startup; never create it on demand.
// A declaration is not proof of a browser action or of an HTTP exchange.
func SaveUIActionDeclaration(root string, a UIActionDeclaration) error {
	bad := errors.New("UI action storage unavailable")
	if validateUIActionScope(a.Scope) != nil || !actionIDPattern.MatchString(a.ActionID) || a.Status != "declared" || a.DeclaredAtMS <= 0 {
		return bad
	}
	draft, err := json.Marshal(a.UIActionDraft)
	if err != nil {
		return bad
	}
	if _, err := DecodeUIActionDraft(draft); err != nil {
		return bad
	}
	raw, err := json.Marshal(a)
	if err != nil || len(raw) > 32768 {
		return bad
	}
	actionStoreMu.Lock()
	defer actionStoreMu.Unlock()
	if !privateActionDir(root) {
		return bad
	}
	dir := filepath.Join(root, a.Scope.Owner.TaskID)
	if err := os.Mkdir(dir, 0700); err != nil && !os.IsExist(err) {
		return bad
	}
	if !privateActionDir(dir) {
		return bad
	}
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) >= maxActionsPerTask {
		return bad
	}
	f, err := os.CreateTemp(dir, ".pending-")
	if err != nil {
		return bad
	}
	tmp := f.Name()
	defer os.Remove(tmp)
	_, we := f.Write(raw)
	se := f.Sync()
	ce := f.Close()
	if we != nil || se != nil || ce != nil {
		return bad
	}
	// Publish only a complete file; never replace an existing Action ID.
	if err := os.Link(tmp, filepath.Join(dir, a.ActionID+".json")); err != nil {
		return bad
	}
	if err := os.Remove(tmp); err != nil {
		return bad
	}
	d, err := os.Open(dir)
	if err != nil {
		return bad
	}
	defer d.Close()
	if d.Sync() != nil {
		return bad
	}
	// Sync the root as well, because the task directory may be newly created.
	r, err := os.Open(root)
	if err != nil {
		return bad
	}
	defer r.Close()
	if r.Sync() != nil {
		return bad
	}
	return nil
}
