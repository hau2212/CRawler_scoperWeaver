"use client";

import * as React from "react";
import { http, ApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { emptyInventoryFilters, inventoryQuery, inventoryExportQuery, validateInventoryExport, type InventoryExport, type InventoryFilters, type InventoryList, type InventoryDetail, type InventoryTrigger } from "@/lib/api-inventory";

const pageSize = 25;
const evidenceSize = 10;
const fields: { key: keyof InventoryFilters; label: string; placeholder: string }[] = [
  { key: "tasks", label: "Completed task IDs (required)", placeholder: "15, 16" },
  { key: "project", label: "Project", placeholder: "Exact project ID (optional)" },
  { key: "origin", label: "Target origin", placeholder: "http://host.docker.internal:5101" },
  { key: "account", label: "Account", placeholder: "alice" },
  { key: "role", label: "Role", placeholder: "user" },
  { key: "method", label: "HTTP method", placeholder: "GET" },
  { key: "q", label: "Endpoint search", placeholder: "/api/products" },
  { key: "trigger", label: "Trigger search", placeholder: "View Detail" },
];
function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 409) return "Selected tasks are unavailable or inventory is incomplete. Use terminal managed tasks in one project/origin, within server limits.";
    if (e.status === 503) return "Inventory is busy. Retry manually.";
    if (e.status === 413) return "Response exceeds server limits. Narrow the selected tasks or filters.";
    if (e.status === 404) return "Inventory endpoint not found in this scope, or backend has not been upgraded.";
  }
  return e instanceof Error ? e.message : "Inventory request failed.";
}
function TriggerList({ entries }: { entries: InventoryTrigger[] | null | undefined }) {
  if (!entries?.length) return <span className="text-muted-foreground">No candidate trigger</span>;
  return <div className="space-y-2">{entries.map((t, i) => <div key={`${t.action_id}:${t.traffic_id}:${i}`} className="break-words">
    <div className="font-medium">{t.trigger_name}</div>
    <div className="text-xs text-muted-foreground">{(t.trigger_path ?? []).join(" > ")}</div>
    <div className="text-xs">Candidate · {t.action_type}</div>
  </div>)}</div>;
}
function Pager({ offset, limit, total, busy, load }: { offset: number; limit: number; total: number; busy: boolean; load: (offset: number) => void }) {
  return <div className="flex flex-wrap items-center gap-2 text-sm">
    <span className="mr-auto text-muted-foreground">{total ? offset + 1 : 0}–{Math.min(total, offset + limit)} of {total}</span>
    <Button variant="outline" size="sm" disabled={busy || offset <= 0} onClick={() => load(Math.max(0, offset - limit))}>Previous</Button>
    <Button variant="outline" size="sm" disabled={busy || offset + limit >= total} onClick={() => load(offset + limit)}>Next</Button>
  </div>;
}
export default function APIInventoryPage() {
  const [draft, setDraft] = React.useState<InventoryFilters>(emptyInventoryFilters);
  const [applied, setApplied] = React.useState<InventoryFilters | null>(null);
  const [list, setList] = React.useState<InventoryList | null>(null);
  const [detail, setDetail] = React.useState<InventoryDetail | null>(null);
  const [selected, setSelected] = React.useState("");
  const [loading, setLoading] = React.useState(false);
  const [detailLoading, setDetailLoading] = React.useState(false);
  const [error, setError] = React.useState("");
  const [detailError, setDetailError] = React.useState("");
  const [copyMessage, setCopyMessage] = React.useState("");
  const [exporting, setExporting] = React.useState(false);
  const [exportMessage, setExportMessage] = React.useState("");
  const exportRequest = React.useRef<AbortController | null>(null);
  const listRequest = React.useRef<AbortController | null>(null);
  const detailRequest = React.useRef<AbortController | null>(null);
  React.useEffect(() => () => { listRequest.current?.abort(); detailRequest.current?.abort(); exportRequest.current?.abort(); }, []);

  async function loadList(filters: InventoryFilters, offset: number) {
    listRequest.current?.abort(); detailRequest.current?.abort(); exportRequest.current?.abort();
    setExporting(false); setExportMessage("");
    setDetail(null); setSelected(""); setDetailError(""); setDetailLoading(false); setCopyMessage("");
    setList(null); setApplied(null); setError(""); setLoading(true);
    const ctl = new AbortController(); listRequest.current = ctl;
    try {
      const query = inventoryQuery(filters, offset, pageSize);
      const result = await http<InventoryList>(`/api-inventory?${query}`, { signal: ctl.signal, cache: "no-store" });
      if (ctl.signal.aborted) return;
      if (result.link_status !== "candidate_only" || !Array.isArray(result.items) || !result.stats) throw new Error("Unexpected inventory response.");
      setApplied({ ...filters }); setList(result);
    } catch (e) { if (!ctl.signal.aborted) setError(errorMessage(e)); }
    finally { if (!ctl.signal.aborted) setLoading(false); }
  }
  async function loadDetail(id: string, offset: number) {
    if (!applied || !list?.items.some(item => item.id === id)) return;
    detailRequest.current?.abort();
    const ctl = new AbortController(); detailRequest.current = ctl;
    setSelected(id); setDetail(null); setDetailLoading(true); setDetailError(""); setCopyMessage("");
    try {
      const q = inventoryQuery(applied, offset, evidenceSize, id);
      const result = await http<InventoryDetail>(`/api-inventory/detail?${q}`, { signal: ctl.signal, cache: "no-store" });
      if (ctl.signal.aborted) return;
      if (result.link_status !== "candidate_only" || result.endpoint?.id !== id || !Array.isArray(result.evidence) || result.project_id !== list.project_id || result.origin !== list.origin) throw new Error("Unexpected evidence scope.");
      setDetail(result);
    } catch (e) { if (!ctl.signal.aborted) setDetailError(errorMessage(e)); }
    finally { if (!ctl.signal.aborted) setDetailLoading(false); }
  }
  async function exportJSON() {
    if (!applied || !list || exporting) return;
    exportRequest.current?.abort();
    const ctl = new AbortController(); exportRequest.current = ctl;
    setExporting(true); setExportMessage("");
    try {
      const q = inventoryExportQuery(applied);
      const data = await http<InventoryExport>(`/api-inventory/export?${q}`, { signal: ctl.signal, cache: "no-store" });
      if (ctl.signal.aborted) return;
      validateInventoryExport(data, applied, list.project_id, list.origin);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = "artex-api-inventory.json";
      try { document.body.appendChild(a); a.click(); }
      finally { a.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
      setExportMessage("Export prepared. Review sensitive paths and labels before sharing.");
    } catch (e) { if (!ctl.signal.aborted) setExportMessage(errorMessage(e)); }
    finally { if (!ctl.signal.aborted) setExporting(false); }
  }
  async function copyID(id: string) {
    try { await navigator.clipboard.writeText(id); setCopyMessage("Traffic ID copied."); }
    catch { setCopyMessage("Clipboard unavailable. Select and copy the ID manually."); }
  }
  return <div className="space-y-4 p-4">
    <div><h1 className="text-2xl font-semibold">API Inventory</h1><p className="text-sm text-muted-foreground">Read-only inventory of observed APIs and candidate UI triggers.</p></div>
    <Card className="space-y-4 p-4">
      <p className="text-sm">Select 1–8 completed managed task IDs from the <a className="underline" href="/function/tasks">Tasks page</a>. Tasks must share one project and target origin. This operator view uses explicit tasks, not the active task or company filter.</p>
      <form className="space-y-3" onSubmit={e => { e.preventDefault(); void loadList({ ...draft, method: draft.method.toUpperCase() }, 0); }}>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">{fields.map(f => <label key={f.key} className="grid gap-1 text-sm"><span>{f.label}</span><Input value={draft[f.key]} maxLength={256} required={f.key === "tasks"} placeholder={f.placeholder} onChange={e => setDraft(prev => ({ ...prev, [f.key]: e.target.value }))} /></label>)}</div>
        <Button type="submit" disabled={loading}>{loading ? "Loading…" : "Load inventory"}</Button>
      </form>
      <p className="text-xs text-muted-foreground">Maximum 2,000 traffic records per task. Trigger candidates are not verified causal links. Results may change between requests.</p>
      {error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}
    </Card>
    {list && applied && <>
      <div className="flex flex-wrap items-center gap-3"><Button variant="outline" disabled={loading || exporting} onClick={() => void exportJSON()}>{exporting ? "Exporting…" : "Export JSON"}</Button><span className="text-xs text-muted-foreground">All matching APIs and evidence metadata, not just this page. Review sensitive paths and labels before sharing.</span></div>
      {exportMessage && <p role="status" className="break-words text-sm">{exportMessage}</p>}
      <div className="break-words text-sm text-muted-foreground">Project: {list.project_id} · Target: {list.origin} · Loaded tasks: {applied.tasks} · Statistics reflect the applied filters.</div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[["Unique APIs", list.stats.unique_apis], ["Requests", list.stats.requests], ["APIs with candidates", list.stats.apis_with_candidate], ["Candidate links", list.stats.candidate_links]].map(([label, count]) => <Card key={label} className="p-4"><div className="text-sm text-muted-foreground">{label}</div><div className="text-2xl font-semibold tabular-nums">{count}</div></Card>)}</div>
      <Card className="space-y-3 p-4"><div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead className="border-b"><tr>{["Method / Endpoint", "Trigger name / path (preview)", "Accounts / Roles", "Requests", "Details"].map(h => <th key={h} className="p-2 font-medium">{h}</th>)}</tr></thead><tbody>{list.items.map(row => <tr key={row.id} className="border-b align-top"><td className="max-w-sm p-2"><div className="font-semibold">{row.key.method}</div><div className="break-all font-mono text-xs">{row.key.path}</div></td><td className="max-w-sm p-2"><TriggerList entries={row.trigger_preview} /><div className="text-xs text-muted-foreground">{row.candidate_links} candidate links</div></td><td className="max-w-xs break-all p-2">{(row.accounts ?? []).join(", ")}<div className="text-xs text-muted-foreground">{(row.roles ?? []).join(", ")}</div></td><td className="p-2 tabular-nums">{row.hits}</td><td className="p-2"><Button variant="outline" size="sm" onClick={() => void loadDetail(row.id, 0)}>{selected === row.id ? "Selected" : "View"}</Button></td></tr>)}</tbody></table></div>
      {!list.items.length && <p className="text-sm text-muted-foreground">No observed API candidates in the selected scope.</p>}
      <Pager {...list} busy={loading} load={offset => void loadList(applied, offset)} />
      </Card>
    </>}
    {selected && <Card className="space-y-3 p-4"><div className="flex items-center justify-between gap-2"><h2 className="text-lg font-semibold">API evidence</h2><Button variant="outline" size="sm" onClick={() => { detailRequest.current?.abort(); setSelected(""); setDetail(null); setDetailLoading(false); setDetailError(""); }}>Close</Button></div>
      {detailLoading && <p role="status">Loading evidence…</p>}{detailError && <p role="alert" className="text-destructive">{detailError}</p>}
      {detail && <><div className="break-all font-mono text-sm">{detail.endpoint.key.method} {detail.endpoint.key.path}</div><div className="break-words text-xs">Query parameter names: {(detail.endpoint.query_names ?? []).join(", ") || "None"} · Status counts: {Object.entries(detail.endpoint.status_counts ?? {}).map(([code, count]) => `${code}: ${count}`).join(", ")}</div>
        {detail.evidence.map(e => <div key={e.traffic_id} className="space-y-2 rounded-md border p-3 text-sm"><div className="break-all font-mono text-xs">{e.key.method} {e.key.path} · HTTP {e.status}</div><div className="break-all">Account: {e.owner.account_tag} · Role: {e.owner.role_tag} · Task: {e.owner.task_id}</div><div className="break-all text-xs text-muted-foreground">Session: {e.owner.session_id} · Proxy: {e.owner.proxy_port} · {e.rewritten ? "Rewritten" : "Original"}</div><TriggerList entries={e.triggers}/><div className="flex flex-wrap items-center gap-2"><span className="break-all font-mono text-xs">Traffic ID: {e.traffic_id}</span><Button variant="outline" size="sm" onClick={() => void copyID(e.traffic_id)}>Copy ID</Button></div></div>)}
        <p role="status" className="text-xs text-muted-foreground">{copyMessage}</p><p className="text-xs text-muted-foreground">Use the Traffic ID in <a className="underline" href="/function/traffic">Traffic</a> to inspect original evidence. Raw request/response and credentials are not included in Inventory.</p>
        <Pager {...detail} busy={detailLoading} load={offset => void loadDetail(selected, offset)}/>
      </>}
    </Card>}
  </div>;
}
