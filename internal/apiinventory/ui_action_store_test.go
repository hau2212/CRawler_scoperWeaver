package apiinventory

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestUIActionStoreV643B(t *testing.T) {
	root := filepath.Join(t.TempDir(), UIActionStoreDir)
	a, err := NewUIActionDeclaration(actionScopeV643(), []byte(actionFixtureV643))
	if err != nil {
		t.Fatal(err)
	}
	if SaveUIActionDeclaration(root, a) == nil {
		t.Fatal("created unprepared root")
	}
	if err := os.Mkdir(root, 0700); err != nil {
		t.Fatal(err)
	}
	if err := SaveUIActionDeclaration(root, a); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, a.Scope.Owner.TaskID, a.ActionID+".json")
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var got UIActionDeclaration
	if json.Unmarshal(raw, &got) != nil || got.ActionID != a.ActionID || got.Scope != a.Scope || got.Status != "declared" {
		t.Fatal("bad stored declaration")
	}
	st, err := os.Stat(path)
	if err != nil || st.Mode().Perm() != 0600 {
		t.Fatal("unsafe file mode", err)
	}
	a.TriggerName = "Other label"
	if SaveUIActionDeclaration(root, a) == nil {
		t.Fatal("overwrote existing action")
	}
	after, err := os.ReadFile(path)
	if err != nil || string(after) != string(raw) {
		t.Fatal("original changed")
	}
}

func TestUIActionStoreRejectV643B(t *testing.T) {
	root := t.TempDir()
	a, err := NewUIActionDeclaration(actionScopeV643(), []byte(actionFixtureV643))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(root, 0755); err != nil {
		t.Fatal(err)
	}
	if SaveUIActionDeclaration(root, a) == nil {
		t.Fatal("accepted nonprivate root")
	}
	if err := os.Chmod(root, 0700); err != nil {
		t.Fatal(err)
	}
	target := t.TempDir()
	if err := os.Symlink(target, filepath.Join(root, a.Scope.Owner.TaskID)); err != nil {
		t.Fatal(err)
	}
	if SaveUIActionDeclaration(root, a) == nil {
		t.Fatal("accepted symlink")
	}
	entries, err := os.ReadDir(target)
	if err != nil || len(entries) != 0 {
		t.Fatal("wrote through symlink")
	}
	a.Status = "matched"
	if SaveUIActionDeclaration(root, a) == nil {
		t.Fatal("accepted verified claim")
	}
}
