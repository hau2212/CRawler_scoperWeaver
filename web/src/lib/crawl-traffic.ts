// Operator filters only; never infer ownership from HTTP headers.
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
