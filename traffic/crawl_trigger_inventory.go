package traffic

import (
	"context"
	"github.com/Autumn-27/artex/internal/apiinventory"
)

// ManagedTriggerInventory is an internal, read-only adapter. The caller must
// resolve the exact owner and protected action root from trusted server state.
// Use for stopped/completed tasks: action files and SQLite are not a shared
// transactional snapshot, so running tasks can produce incomplete results.
func (t *Traffic) ManagedTriggerInventory(ctx context.Context, root string, owner apiinventory.Ownership, limit int, reviewed []apiinventory.ReviewedRoute) (apiinventory.TriggerSnapshot, error) {
	inputs, e := t.ManagedInventoryInputs(ctx, owner, limit)
	if e != nil {
		return apiinventory.TriggerSnapshot{}, e
	}
	if e = ctx.Err(); e != nil {
		return apiinventory.TriggerSnapshot{}, e
	}
	out, e := apiinventory.BuildTriggerInventory(root, owner, inputs, reviewed)
	if e != nil {
		return apiinventory.TriggerSnapshot{}, e
	}
	if e = ctx.Err(); e != nil {
		return apiinventory.TriggerSnapshot{}, e
	}
	return out, nil
}
