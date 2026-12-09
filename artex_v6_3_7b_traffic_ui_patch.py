#!/usr/bin/env python3
"""V6.3.7B: operator traffic ownership filters, list/detail metadata, scoped HAR.
Source-only, no runtime changes. Run from ARTEX root.
"""
import argparse
import shutil
from datetime import datetime
from pathlib import Path

PAGE = 'web/src/app/(main)/function/traffic/page.tsx'
API = 'web/src/lib/api.ts'
HELPER = 'web/src/lib/crawl-traffic.ts'
HELPER_SRC = '''// Operator filters only; never infer ownership from HTTP headers.
export const CRAWL_FIELDS = [
  ["crawl_project_id", "Project ID"],
  ["crawl_task_id", "Task ID"],
  ["crawl_session_id", "Session ID"],
  ["crawl_account_tag", "Account"],
  ["crawl_role_tag", "Role"],
  ["crawl_proxy_port", "Proxy port"],
  ["crawl_target_origin", "Target origin"],
] as const;
export type CrawlField = (typeof CRAWL_FIELDS)[number][0];
export type CrawlMode = "all" | "managed" | "legacy";
export type CrawlFilters = Partial<Record<CrawlField, string>> & { crawl_mode?: CrawlMode };
export type CrawlOwnership = Partial<Record<Exclude<CrawlField, "crawl_proxy_port">, string>> & {
  crawl_proxy_port?: number;
};

export function crawlParams(filters?: CrawlFilters): URLSearchParams {
  const qs = new URLSearchParams();
  if (!filters) return qs;
  if (filters.crawl_mode && filters.crawl_mode !== "all") qs.set("crawl_mode", filters.crawl_mode);
  for (const [key] of CRAWL_FIELDS) {
    const value = filters[key]?.trim();
    if (value) qs.set(key, value);
  }
  return qs;
}

export function crawlQuerySuffix(filters?: CrawlFilters): string {
  const qs = crawlParams(filters).toString();
  return qs ? `&${qs}` : "";
}
'''

def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'expected one anchor, got {s.count(a)}: {a[:150]!r}')
    return s.replace(a,b,1)

def transform(page,api):
    a='import { api } from "@/lib/api";'
    page=once(page,a,a+'\nimport { CRAWL_FIELDS, crawlParams, type CrawlFilters, type CrawlMode, type CrawlOwnership } from "@/lib/crawl-traffic";')
    a='export default function TrafficPage() {'
    page=once(page,a,'''type OwnedExchange = TrafficExchange & CrawlOwnership;

'''+a)
    a='  const [traffic, setTraffic] = React.useState<TrafficResp | null>(null);'
    page=once(page,a,'''  const [crawlDraft, setCrawlDraft] = React.useState<CrawlFilters>({});
  const [crawlFilter, setCrawlFilter] = React.useState<CrawlFilters>({});
  const crawlActive = crawlParams(crawlFilter).toString() !== "";
  const crawlPending = crawlParams(crawlDraft).toString() !== crawlParams(crawlFilter).toString();
  const requestKey = JSON.stringify([page, size, hostQ, method, queryQ, bodyQ, pathQ, statusFilter,
    rewrittenFilter, respMinQ, respMaxQ, sort, companyId, crawlParams(crawlFilter).toString()]);
  const [trafficSnapshot, setTraffic] = React.useState<{ key: string; data: TrafficResp } | null>(null);
  const [trafficError, setTrafficError] = React.useState<{ key: string; message: string } | null>(null);
  // Never display the previous scope while a new filter is loading or has failed.
  const traffic = trafficSnapshot?.key === requestKey ? trafficSnapshot.data : null;''')
    page=once(page,'React.useState<TrafficExchange | null>(null)','React.useState<OwnedExchange | null>(null)')
    a='company: companyId,\n        })'
    page=once(page,a,'company: companyId,\n          crawl: crawlFilter,\n        })')
    a='''          if (alive) setTraffic(r);
        })
        .catch(() => {
          // Keep the last successful snapshot during transient refresh failures.
        });'''
    page=once(page,a,'''          if (alive) {
            setTraffic({ key: requestKey, data: r });
            setTrafficError(null);
          }
        })
        .catch((error: unknown) => {
          if (alive) setTrafficError({ key: requestKey, message: error instanceof Error ? error.message : String(error) });
        });''')
    page=once(page,'    reloadTick,\n    companyId,\n  ]);','    reloadTick,\n    companyId,\n    crawlFilter,\n    requestKey,\n  ]);')
    # Explicit Apply/reset keeps the selected scope stable while editing.
    a='  // Delete traffic for the current host filter (substring) or the checked'
    page=once(page,a,'''  const applyCrawl = (next: CrawlFilters) => {
    setCrawlFilter(next);
    setCrawlDraft(next);
    setPage(0);
    setSelectedFlows(new Set());
    setSelectedHosts([]);
    setSelected(null);
    setDetail(null);
    setLinking(false);
    setDeleteMode(null);
    setPickerOpen(false);
  };
  // Company scoping is not currently supported by HAR export; do not silently
  // export a wider dataset. Bulk deletion also ignores the new ownership filters.
  const bulkBlocked = crawlActive || crawlPending || Boolean(companyId);
  const exportBlocked = crawlPending || Boolean(companyId) ||
    host.trim() !== hostQ || query.trim() !== queryQ || body.trim() !== bodyQ ||
    path.trim() !== pathQ || respMin.trim() !== respMinQ || respMax.trim() !== respMaxQ;

'''+a)
    page=once(page,'    if (!deleteMode) return;','    if (!deleteMode || bulkBlocked) return;')
    page=once(page,'if (mode === "all") toast.error(t("Purge failed: {error}", { error: (e as Error).message }));','toast.error((e as Error).message);')
    page=once(page,'    setHarExporting(true);','    if (exportBlocked || !traffic || !total) return;\n    setHarExporting(true);')
    page=once(page,'        respMax: respMaxQ,\n      });','        respMax: respMaxQ,\n        crawl: crawlFilter,\n        sort: sort.field,\n        order: sort.direction,\n      });')
    page=once(page,'disabled={harExporting || !traffic?.count}','disabled={harExporting || exportBlocked || !total}\n            title={companyId ? "HAR export is unavailable with a company selected. Clear the company filter first." : "Export all matching exchanges, subject to server limits"}')
    page=once(page,'disabled={selectedHosts.length === 0}','disabled={selectedHosts.length === 0 || bulkBlocked}')
    page=once(page,'disabled={!hostQ || deleting}','disabled={!hostQ || deleting || bulkBlocked}')
    page=once(page,'disabled={!traffic?.count || deleting}','disabled={!traffic?.count || deleting || bulkBlocked}')
    page=once(page,'disabled={deleting}\n              className="bg-destructive','disabled={deleting || bulkBlocked}\n              className="bg-destructive')
    a='      {/* History table */}'
    # Put controls before link-to-finding row, not inside table or hooks.
    pos='''      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-muted-foreground">
          {t("{count} flows selected", { count: selectedFlows.size })}'''
    panel='''      <section className="space-y-2 rounded-md border p-3" aria-label="Crawl ownership filters">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-sm">Crawl ownership</span>
          <select
            aria-label="Traffic ownership mode"
            className="h-8 rounded-md border bg-background px-2 text-xs"
            value={crawlDraft.crawl_mode ?? "all"}
            onChange={(e) => {
              const mode = e.target.value as CrawlMode;
              setCrawlDraft((old) => mode === "legacy" ? { crawl_mode: mode } : { ...old, crawl_mode: mode });
            }}
          >
            <option value="all">All traffic</option>
            <option value="managed">Managed</option>
            <option value="legacy">Legacy / unowned</option>
          </select>
          <Button size="sm" variant="outline" disabled={!crawlPending} onClick={() => applyCrawl(crawlDraft)}>Apply</Button>
          <Button size="sm" variant="ghost" disabled={!crawlActive && !crawlPending} onClick={() => applyCrawl({})}>Reset ownership</Button>
          <span className="text-xs text-muted-foreground">{crawlPending ? "Unapplied changes" : crawlActive ? "Ownership filter active" : "No ownership filter"}</span>
        </div>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-7">
          {CRAWL_FIELDS.map(([key, label]) => (
            <label key={key} className="min-w-0 space-y-1 text-xs text-muted-foreground">
              <span>{label}</span>
              <Input className="h-8 font-mono text-xs" value={crawlDraft[key] ?? ""}
                disabled={crawlDraft.crawl_mode === "legacy"}
                placeholder="Exact value"
                onChange={(e) => setCrawlDraft((old) => ({ ...old, [key]: e.target.value }))} />
            </label>
          ))}
        </div>
        <p className="text-xs text-muted-foreground">Exact server-side filters. HAR uses the applied ownership filters. Bulk deletion is disabled while a company or ownership filter is selected.</p>
        {Boolean(companyId) && <p className="text-xs text-muted-foreground">Clear the company filter to export HAR.</p>}
        {trafficError?.key === requestKey && <p role="alert" className="text-xs text-destructive">Traffic load failed: {trafficError.message}</p>}
      </section>

'''
    page=once(page,pos,panel+pos)
    page=once(page,'                  <TableHead>URL</TableHead>','                  <TableHead>URL</TableHead>\n                  <TableHead className="w-40">Account / Role</TableHead>')
    a='''                    <TableCell>
                      <span
                        className={cn("font-mono text-xs font-semibold tabular-nums", httpStatusTone(e.status))}'''
    page=once(page,a,'''                    <TableCell className="max-w-40 text-xs">
                      {e.crawl_task_id ? (
                        <div className="space-y-0.5" title={`${e.crawl_project_id ?? ""} / Task ${e.crawl_task_id}`}>
                          <div className="truncate font-medium">{e.crawl_account_tag ?? "—"}</div>
                          <div className="truncate text-muted-foreground">{e.crawl_role_tag ?? "—"} · Task {e.crawl_task_id}</div>
                        </div>
                      ) : <span className="text-muted-foreground">Legacy / unowned</span>}
                    </TableCell>
'''+a)
    page=once(page,'  const exchanges = React.useMemo(() => traffic?.exchanges ?? [], [traffic]);','  const exchanges = React.useMemo<OwnedExchange[]>(() => traffic?.exchanges ?? [], [traffic]);')
    page=once(page,'colSpan={8} className="py-12','colSpan={9} className="py-12')
    page=once(page,'{traffic === null ? t("Loading…") : t("No matching traffic.")}','{trafficError?.key === requestKey && !traffic ? "Unable to load traffic" : traffic === null ? t("Loading…") : t("No matching traffic.")}')
    a='                <SheetDescription className="break-all font-mono">{selected.url}</SheetDescription>'
    page=once(page,a,a+'''
                {selected.crawl_task_id ? (
                  <dl className="grid grid-cols-2 gap-x-3 gap-y-1 rounded-md border p-2 text-xs">
                    {CRAWL_FIELDS.map(([key, label]) => (
                      <div key={key} className="min-w-0">
                        <dt className="text-muted-foreground">{label}</dt>
                        <dd className="break-all font-mono">{selected[key] ?? "—"}</dd>
                      </div>
                    ))}
                  </dl>
                ) : <p className="text-xs text-muted-foreground">Legacy / unowned — no verified crawl ownership</p>}''')
    # Managed replay would go through global replay rather than the assigned account proxy.
    page=once(page,'<TabsTrigger value="replay">{t("Replay")}</TabsTrigger>','<TabsTrigger value="replay" disabled={Boolean(selected.crawl_task_id)} title={selected.crawl_task_id ? "Managed traffic replay is not scoped to its crawl session" : undefined}>{t("Replay")}</TabsTrigger>')
    page=once(page,'                {!hasStream && (\n                  // Kept mounted','                {!hasStream && !selected.crawl_task_id && (\n                  // Kept mounted')
    a='import { t } from "@/i18n";'
    api=once(api,a,a+'\nimport { crawlParams, crawlQuerySuffix, type CrawlFilters } from "@/lib/crawl-traffic";')
    a='      company?: number | null;\n    } = {},\n  ) =>\n    get<TrafficResp>('
    api=once(api,a,'      company?: number | null;\n      crawl?: CrawlFilters;\n    } = {},\n  ) =>\n    get<TrafficResp>(')
    api=once(api,'        (opts.company ? `&company=${opts.company}` : ""),\n    ),\n  trafficExchange:', '        (opts.company ? `&company=${opts.company}` : "") + crawlQuerySuffix(opts.crawl),\n    ),\n  trafficExchange:')
    a='      respMax?: string;\n    } = {},\n  ): Promise<TrafficHARExportMeta>'
    api=once(api,a,'      respMax?: string;\n      crawl?: CrawlFilters;\n      sort?: string;\n      order?: string;\n    } = {},\n  ): Promise<TrafficHARExportMeta>')
    api=once(api,'    const qs = new URLSearchParams();\n    if (opts.host) qs.set("host", opts.host);','    const qs = crawlParams(opts.crawl);\n    if (opts.sort) qs.set("sort", opts.sort);\n    if (opts.order) qs.set("order", opts.order);\n    if (opts.host) qs.set("host", opts.host);')
    return {PAGE:page, API:api, HELPER:HELPER_SRC}

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--check',action='store_true');args=ap.parse_args();root=Path.cwd()
    try:
        if (root/HELPER).exists(): raise ValueError('helper already exists; refusing overwrite')
        for f in [PAGE,API]:
            if not (root/f).is_file(): raise ValueError('missing '+f)
        out=transform((root/PAGE).read_text(),(root/API).read_text())
    except (OSError,ValueError) as e: raise SystemExit('STOP: '+str(e))
    print('PASS: exact frontend anchors and filter wiring; no runtime changes')
    if args.check:return
    backup=Path.home()/'artex-v6-backup'/('v637b-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    for f in [PAGE,API]:
        dest=backup/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/f,dest)
    for f,s in out.items():
        (root/f).write_text(s,encoding='utf-8');print('Updated:',f)
    print('Backup:',backup)
    print('NOTE: UI only; company HAR and filtered bulk deletion disabled; managed replay disabled in this page only; build/runtime verification pending')
if __name__=='__main__':main()
