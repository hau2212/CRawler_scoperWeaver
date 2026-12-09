package traffic

import (
	"context"
	"github.com/Autumn-27/artex/internal/apiinventory"
	"os"
	"testing"
	"time"
)

func TestManagedTriggerInventoryV646(t *testing.T) {
	tr, e := Open(t.TempDir(), "127.0.0.1:0")
	if e != nil {
		t.Fatal(e)
	}
	defer tr.Close()
	root := t.TempDir()
	if e = os.Chmod(root, 0700); e != nil {
		t.Fatal(e)
	}
	o := inventoryOwnerV645B()
	s := apiinventory.UIActionScope{Owner: o, IntentID: 42, BrowserSession: o.SessionID + "-exp9-worker-i42"}
	a, e := apiinventory.NewUIActionDeclaration(s, []byte(`{"trigger_name":"View Product","trigger_path":["Home","Products"],"action_type":"click"}`))
	if e != nil {
		t.Fatal(e)
	}
	if e = apiinventory.SaveUIActionDeclaration(root, a); e != nil {
		t.Fatal(e)
	}
	// Test integration without a browser: a server-saved declaration without a
	// submitted observation must not fabricate any trigger-to-traffic link.
	inventorySeedV645B(t, tr, "e1", time.Now().Unix(), o, "/api/products")
	other := o
	other.AccountTag = "bob"
	inventorySeedV645B(t, tr, "e2", time.Now().Unix(), other, "/api/products")
	got, e := tr.ManagedTriggerInventory(context.Background(), root, o, 10, nil)
	if e != nil || got.Inventory.UniqueTraffic != 1 || len(got.Actions) != 1 || got.MissingObservations != 1 || len(got.Links) != 0 {
		t.Fatal(got, e)
	}
}
