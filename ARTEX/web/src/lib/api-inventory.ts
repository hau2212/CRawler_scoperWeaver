export type InventoryKey = { project_id: string; origin: string; method: string; path: string };
export type InventoryTrigger = { action_id: string; traffic_id: string; trigger_name: string; trigger_path: string[]; action_type: string; status: 'candidate' };
export type InventorySummary = { id: string; key: InventoryKey; hits: number; accounts: string[]; roles: string[]; task_ids: string[]; query_names: string[]; status_counts: Record<string, number>; candidate_links: number; trigger_preview: InventoryTrigger[]; first_seen: number; last_seen: number };
export type InventoryEvidence = { key: InventoryKey; traffic_id: string; timestamp: number; owner: { project_id: string; task_id: string; session_id: string; account_tag: string; role_tag: string; proxy_port: number; target_origin: string }; status: number; content_type: string; rewritten: boolean; class: string; reason: string; query_names: string[]; trigger_status: string; triggers: InventoryTrigger[] };
export type InventoryStats = { unique_apis: number; requests: number; candidate_links: number; apis_with_candidate: number; accounts: string[]; roles: string[] };
export type InventoryBase = { project_id: string; origin: string; link_status: string; snapshot_consistency: string; stats: InventoryStats; total: number; offset: number; limit: number };
export type InventoryList = InventoryBase & { items: InventorySummary[] };
export type InventoryDetail = InventoryBase & { endpoint: InventorySummary; evidence: InventoryEvidence[] };
export type InventoryFilters = { tasks: string; project: string; origin: string; account: string; role: string; method: string; q: string; trigger: string };
export const emptyInventoryFilters: InventoryFilters = { tasks: '', project: '', origin: '', account: '', role: '', method: '', q: '', trigger: '' };

// Keep task IDs as strings: Go IDs may exceed JS safe integer range.
export function inventoryQuery(f: InventoryFilters, offset = 0, limit = 25, id?: string): string {
  const tasks = f.tasks.trim().split(/[\s,]+/);
  if (tasks.length < 1 || tasks.length > 8 || new Set(tasks).size !== tasks.length || tasks.some(t => !/^[1-9][0-9]{0,18}$/.test(t) || (t.length === 19 && t > '9223372036854775807'))) {
    throw new Error('Enter 1–8 distinct, positive task IDs.');
  }
  if (!Number.isInteger(offset) || offset < 0 || offset > 16000 || !Number.isInteger(limit) || limit < 1 || limit > 100) throw new Error('Invalid inventory pagination.');
  const p = new URLSearchParams();
  tasks.forEach(t => p.append('task_id', t));
  for (const k of ['project', 'origin', 'account', 'role', 'method', 'q', 'trigger'] as const) {
    const v = f[k].trim();
    if (new TextEncoder().encode(v).length > 256) throw new Error(`${k} is too long.`);
    if (v) p.set(k, v);
  }
  p.set('offset', String(offset)); p.set('limit', String(limit));
  if (id !== undefined) {
    if (!/^[0-9a-f]{64}$/.test(id)) throw new Error('Invalid endpoint ID.');
    p.set('id', id);
  }
  if (p.toString().length > 8192) throw new Error('Inventory query is too long.');
  return p.toString();
}

// Export is a single bounded server snapshot, never assembled from UI pages.
export function inventoryExportQuery(f: InventoryFilters): string {
  const p = new URLSearchParams(inventoryQuery(f));
  p.delete('offset'); p.delete('limit');
  return p.toString();
}
export type InventoryExport = {
  schema_version: string; project_id: string; origin: string; link_status: string;
  snapshot_consistency: string; total: number; selected_task_ids: string[];
  endpoints: (InventorySummary & { evidence: InventoryEvidence[] })[];
};
export function validateInventoryExport(data: InventoryExport, f: InventoryFilters, project: string, origin: string): void {
  const ids = new URLSearchParams(inventoryExportQuery(f)).getAll('task_id');
  if (data.schema_version !== 'artex.api-inventory.v1' || data.link_status !== 'candidate_only' || data.project_id !== project || data.origin !== origin || !Array.isArray(data.endpoints) || data.total !== data.endpoints.length || !Array.isArray(data.selected_task_ids) || data.selected_task_ids.length !== ids.length || ids.some((id, i) => id !== data.selected_task_ids[i])) {
    throw new Error('Unexpected export scope or schema. No file downloaded.');
  }
}
