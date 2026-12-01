import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowDownUp,
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  FileSpreadsheet,
  Filter,
  Search,
  Settings2,
  X,
} from "lucide-react";
import {
  downloadItemRationalisationExport,
  getItemRationalisation,
  getItemRationalisationDuplicates,
  type ItemDuplicatePair,
  type ItemRationalisationQuery,
  type ItemRationalisationResponse,
  type ItemRationalisationRow,
} from "@/lib/api";
import { COMPANY_OPTIONS, useCompany } from "@/lib/company-context";
import "./item-rationalisation.css";

type Tab = "items" | "duplicates";
type SortDirection = "asc" | "desc";
type ItemResponseWithCoverage = ItemRationalisationResponse & {
  sales_history_start?: string | null;
  sales_history_end?: string | null;
  data_notes: ItemRationalisationResponse["data_notes"] & { sales_history?: string };
};

const PAGE_SIZES = [10, 25, 50, 100, 200];
const UNGROUPED_ITEM_GROUP_FILTER = "__ungrouped__";
const CLASSIFICATIONS = ["Active", "Low Frequency", "Once-Off", "Buyout Candidate", "Dormant", "Potentially Obsolete", "No Sales History", "Stock Only"];
const RECOMMENDATIONS = ["RETAIN", "REVIEW", "MERGE", "EXCLUDE", "HOLD", "INVESTIGATE"];
const EXPORT_OPTIONS = [
  { value: "all", label: "All item records" },
  { value: "filtered", label: "Current filtered view" },
  { value: "once-off", label: "Once-off items" },
  { value: "buyout-candidates", label: "Buyout candidates" },
  { value: "dormant", label: "Dormant items" },
  { value: "potentially-obsolete", label: "Potentially obsolete" },
  { value: "no-sales-history", label: "No sales history" },
  { value: "duplicates", label: "Duplicate candidates" },
  { value: "recommendation", label: "By recommendation" },
];

const numberFormat = new Intl.NumberFormat("en-AU", { maximumFractionDigits: 1 });
const compact = (value: number | null | undefined) => value == null ? "—" : numberFormat.format(value);
const date = (value: string | null | undefined) => value ? value.slice(0, 10) : "—";
const labelCase = (value: string) => value.replace(/[_-]/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

function SelectField({
  label, value, onChange, options, testId, className = "",
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  testId: string;
  className?: string;
}) {
  return (
    <label className={`flex min-w-0 flex-col gap-1 ${className}`}>
      <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">{label}</span>
      <span className="relative">
        <select
          data-testid={testId}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className="h-9 w-full appearance-none rounded-md border border-border bg-background px-2.5 pr-8 text-xs text-foreground outline-none transition focus:border-primary focus:ring-2 focus:ring-primary/10"
        >
          {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
        <ChevronDown size={13} className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
      </span>
    </label>
  );
}

function SortHeader({
  label, field, sortBy, sortDir, onSort, align = "left",
}: {
  label: string; field: string; sortBy: string; sortDir: SortDirection;
  onSort: (field: string) => void; align?: "left" | "right";
}) {
  const active = sortBy === field;
  return (
    <th aria-sort={active ? sortDir === "asc" ? "ascending" : "descending" : "none"} className={`whitespace-nowrap px-3 py-3 text-[10px] font-semibold uppercase tracking-[0.1em] ${align === "right" ? "text-right" : "text-left"} ${active ? "text-primary" : "text-muted-foreground"}`}>
      <button data-testid={`sort-${field}`} onClick={() => onSort(field)} className={`inline-flex items-center gap-1.5 hover:text-primary ${align === "right" ? "flex-row-reverse" : ""}`}>
        {label}
        {active ? sortDir === "asc" ? <ChevronUp size={12} /> : <ChevronDown size={12} /> : <ArrowDownUp size={11} className="opacity-40" />}
      </button>
    </th>
  );
}

function ClassificationPill({ value }: { value: string }) {
  const style = /obsolete|dormant|no sales/i.test(value)
    ? "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-200"
    : /low|frequency/i.test(value)
      ? "border-border bg-muted text-foreground"
      : "border-primary/20 bg-primary/5 text-primary";
  return <span data-testid={`classification-${value.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`} className={`inline-flex rounded border px-2 py-0.5 text-[10px] font-medium ${style}`}>{value || "Unclassified"}</span>;
}

function RecommendationPill({ value }: { value: string }) {
  const review = /review|investigate|merge/i.test(value);
  return <span className={`inline-flex max-w-[150px] items-center rounded px-2 py-1 text-[10px] font-medium leading-tight ${review ? "bg-amber-100 text-amber-900 dark:bg-amber-950/50 dark:text-amber-200" : "bg-primary/10 text-primary"}`}>{value || "Unassigned"}</span>;
}

function LoadingTableRows() {
  return <>{Array.from({ length: 7 }, (_, index) => (
    <tr key={index} className="border-b border-border">
      {Array.from({ length: 17 }, (_, cell) => <td key={cell} className="px-3 py-4"><div className="h-3 animate-pulse rounded bg-muted" style={{ width: `${45 + ((index + cell) % 4) * 10}%` }} /></td>)}
    </tr>
  ))}</>;
}

function ItemInvestigation({ item, onClose }: { item: ItemRationalisationRow; onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-950/25" data-testid="item-investigation-overlay">
      <button aria-label="Close investigation" data-testid="button-close-investigation-backdrop" onClick={onClose} className="absolute inset-0 cursor-default" />
      <aside role="dialog" aria-modal="true" aria-labelledby="investigation-title" className="relative z-10 flex h-full w-full max-w-[560px] flex-col overflow-y-auto bg-[#fbfcfb] shadow-2xl">
        <div className="sticky top-0 z-10 flex items-start justify-between border-b border-slate-200 bg-[#fbfcfb]/95 px-6 py-5 backdrop-blur">
          <div>
            <p className="mb-1 text-[10px] font-semibold uppercase tracking-[0.16em] text-teal-800">Item investigation</p>
            <h2 id="investigation-title" data-testid={`investigation-item-${item.item_code}`} className="font-mono text-lg font-semibold tracking-tight text-slate-900">{item.item_code}</h2>
            <p className="mt-1 text-sm text-slate-600">{item.item_description}</p>
          </div>
          <button aria-label="Close item investigation" data-testid="button-close-investigation" onClick={onClose} className="rounded-md p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900"><X size={18} /></button>
        </div>
        <div className="space-y-6 p-6">
          <section className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-slate-200 bg-slate-200">
            <div className="bg-white p-3"><p className="text-[10px] uppercase tracking-wider text-slate-500">Group</p><p data-testid={`investigation-group-${item.item_code}`} className="mt-1 text-sm font-medium text-slate-800">{item.item_group_name || item.item_group_code || "Not assigned"}</p></div>
            <div className="bg-white p-3"><p className="text-[10px] uppercase tracking-wider text-slate-500">Alternative code</p><p data-testid={`investigation-alternative-${item.item_code}`} className="mt-1 font-mono text-sm text-slate-800">{item.alternative_code || "—"}</p></div>
            <div className="bg-white p-3"><p className="text-[10px] uppercase tracking-wider text-slate-500">Current stock</p><p data-testid={`investigation-stock-${item.item_code}`} className="mt-1 text-sm font-medium tabular-nums text-slate-800">{compact(item.current_stock)}</p></div>
            <div className="bg-white p-3"><p className="text-[10px] uppercase tracking-wider text-slate-500">Sales quantity · 12 months</p><p data-testid={`investigation-sales-${item.item_code}`} className="mt-1 text-sm font-medium tabular-nums text-slate-800">{compact(item.sales_quantity_12m)}</p></div>
          </section>

          <section>
            <div className="mb-2 flex items-center justify-between"><h3 className="text-xs font-semibold uppercase tracking-[0.12em] text-slate-700">Advisory assessment</h3><span className="text-[10px] text-slate-400">No record changes are made here</span></div>
            <div className="rounded-md border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-center gap-2"><ClassificationPill value={item.classification} /><RecommendationPill value={item.migration_recommendation} /></div>
              <p data-testid={`investigation-recommendation-reason-${item.item_code}`} className="mt-3 text-sm leading-relaxed text-slate-700">{item.recommendation_reason || "No recommendation rationale supplied."}</p>
              <div className="mt-3 border-t border-slate-100 pt-3"><p className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Classification notes</p><p data-testid={`investigation-flag-reason-${item.item_code}`} className="mt-1 text-xs leading-relaxed text-slate-600">{item.flag_reason || "No classification notes supplied."}</p></div>
              {item.classification_flags.length > 0 && <div className="mt-3 flex flex-wrap gap-1.5">{item.classification_flags.map((flag) => <span key={flag} data-testid={`item-flag-${item.item_code}-${flag}`} className="rounded border border-slate-200 bg-slate-50 px-2 py-1 text-[10px] text-slate-600">{labelCase(flag)}</span>)}</div>}
            </div>
          </section>

          <section>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-[0.12em] text-slate-700">Division breakdown</h3>
            <div className="overflow-hidden rounded-md border border-slate-200 bg-white">
              <table className="w-full text-xs">
                <thead><tr className="border-b border-slate-200 bg-slate-50 text-left text-[10px] uppercase tracking-wider text-slate-500"><th className="px-3 py-2">Division</th><th className="px-3 py-2 text-right">Sales · 12m</th><th className="px-3 py-2 text-right">Qty · 12m</th><th className="px-3 py-2 text-right">Current stock</th></tr></thead>
                <tbody>
                  {item.division_breakdown.length ? item.division_breakdown.map((division) => (
                    <tr key={division.company_no} data-testid={`division-row-${item.item_code}-${division.company_no}`} className="border-b border-slate-100 last:border-0">
                      <td className="px-3 py-2.5"><span className="font-medium text-slate-800">{division.division}</span><span className="ml-1.5 font-mono text-[10px] text-slate-400">{division.company_no}</span></td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">{compact(division.sales_count_12m)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">{compact(division.sales_quantity_12m)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">{compact(division.current_stock)}</td>
                    </tr>
                  )) : <tr><td colSpan={4} className="px-3 py-5 text-center text-slate-500">No division-level records for this item.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-[0.12em] text-slate-700">Potential duplicate</h3>
            {item.best_duplicate_item_code ? (
              <div data-testid={`duplicate-reference-${item.item_code}`} className="rounded-md border border-slate-200 bg-white p-3">
                <div className="flex items-center justify-between gap-4"><span className="font-mono text-sm font-semibold text-slate-800">{item.best_duplicate_item_code}</span><span className="font-mono text-xs text-teal-800">{item.best_duplicate_score == null ? "Confidence unavailable" : `${numberFormat.format(item.best_duplicate_score)}% match`}</span></div>
                {item.suggested_master_item_code && <p className="mt-2 text-xs text-slate-600">Suggested master: <span className="font-mono font-medium text-slate-800">{item.suggested_master_item_code}</span></p>}
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <div><p className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Matching attributes</p><p className="mt-1 text-xs text-slate-700">{item.duplicate_matching_attributes.join(", ") || "None listed"}</p></div>
                  <div><p className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Conflicting attributes</p><p className="mt-1 text-xs text-slate-700">{item.duplicate_conflicting_attributes.join(", ") || "None listed"}</p></div>
                </div>
              </div>
            ) : <p className="rounded-md border border-dashed border-slate-200 p-4 text-xs text-slate-500">No duplicate candidate is recorded.</p>}
          </section>
          <p className="border-l-2 border-amber-400 bg-amber-50/70 px-3 py-2 text-[11px] leading-relaxed text-amber-900">This page supports migration review only. Recommendations are advisory and do not merge or modify source records.</p>
        </div>
      </aside>
    </div>
  );
}

function DuplicateCard({ pair, onInspect }: { pair: ItemDuplicatePair; onInspect: (code: string) => void }) {
  const confidence = pair.confidence || "Unspecified";
  return (
    <article data-testid={`duplicate-pair-${pair.item_code_a}-${pair.item_code_b}`} className="grid gap-4 border-b border-slate-100 px-4 py-4 last:border-0 md:grid-cols-[1fr_auto_1fr_145px] md:items-center">
      <button data-testid={`inspect-duplicate-item-${pair.item_code_a}`} onClick={() => onInspect(pair.item_code_a)} className="min-w-0 text-left">
        <span className="block truncate font-mono text-xs font-semibold text-teal-900">{pair.item_code_a}</span>
        <span className="mt-1 block truncate text-xs text-slate-600">{pair.item_description_a || "Description unavailable"}</span>
        <span className="mt-1 block text-[10px] text-slate-400">Stock {compact(pair.current_stock_a)} · 24m sales {compact(pair.sales_quantity_24m_a)}</span>
      </button>
      <div className="flex items-center justify-center gap-1 text-slate-300"><span className="h-px w-5 bg-slate-200" /><ArrowDown size={13} className="-rotate-90" /><span className="h-px w-5 bg-slate-200" /></div>
      <button data-testid={`inspect-duplicate-item-${pair.item_code_b}`} onClick={() => onInspect(pair.item_code_b)} className="min-w-0 text-left">
        <span className="block truncate font-mono text-xs font-semibold text-teal-900">{pair.item_code_b}</span>
        <span className="mt-1 block truncate text-xs text-slate-600">{pair.item_description_b || "Description unavailable"}</span>
        <span className="mt-1 block text-[10px] text-slate-400">Stock {compact(pair.current_stock_b)} · 24m sales {compact(pair.sales_quantity_24m_b)}</span>
      </button>
      <div className="flex items-center justify-between gap-3 md:block md:text-right">
        <div><span className="font-mono text-sm font-semibold text-slate-800">{numberFormat.format(pair.score)}%</span><span className="ml-2 rounded bg-[#e8f1ef] px-1.5 py-0.5 text-[10px] text-teal-900">{confidence}</span></div>
        <p className="mt-1 text-[10px] text-slate-500">Suggested master <span className="font-mono text-slate-700">{pair.suggested_master_item_code}</span></p>
      </div>
      <div className="col-span-full grid gap-2 border-t border-slate-100 pt-2 text-[10px] sm:grid-cols-2">
        <p className="text-slate-500"><span className="font-semibold uppercase tracking-wider text-slate-400">Match</span><br />{pair.matching_attributes.join(", ") || "No matching attributes listed"}</p>
        <p className="text-slate-500"><span className="font-semibold uppercase tracking-wider text-slate-400">Conflict</span><br />{pair.conflicting_attributes.join(", ") || "No conflicts listed"}</p>
      </div>
    </article>
  );
}

export default function ItemRationalisationPage() {
  const { companyNos } = useCompany();
  const [tab, setTab] = useState<Tab>("items");
  const [response, setResponse] = useState<ItemResponseWithCoverage | null>(null);
  const [rowsLoading, setRowsLoading] = useState(true);
  const [rowsError, setRowsError] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [group, setGroup] = useState("");
  const [classification, setClassification] = useState("");
  const [recommendation, setRecommendation] = useState("");
  const [stockFilter, setStockFilter] = useState("");
  const [activityPeriod, setActivityPeriod] = useState("");
  const [sortBy, setSortBy] = useState("item_code");
  const [sortDir, setSortDir] = useState<SortDirection>("asc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [showThresholds, setShowThresholds] = useState(false);
  const [lowFrequencyMax, setLowFrequencyMax] = useState(3);
  const [activeMinSales, setActiveMinSales] = useState(2);
  const [dormantMonths, setDormantMonths] = useState(24);
  const [obsoleteMonths, setObsoleteMonths] = useState(36);
  const [confidence, setConfidence] = useState("");
  const [duplicatePage, setDuplicatePage] = useState(1);
  const [duplicatePageSize, setDuplicatePageSize] = useState(25);
  const [duplicateData, setDuplicateData] = useState<{ pairs: ItemDuplicatePair[]; total: number } | null>(null);
  const [duplicatesLoading, setDuplicatesLoading] = useState(false);
  const [duplicatesError, setDuplicatesError] = useState("");
  const [selectedItem, setSelectedItem] = useState<ItemRationalisationRow | null>(null);
  const [inspectionLoading, setInspectionLoading] = useState(false);
  const [exportType, setExportType] = useState("filtered");
  const [exporting, setExporting] = useState(false);
  const [exportMessage, setExportMessage] = useState("");
  const [exportRecommendation, setExportRecommendation] = useState("RETAIN");

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(searchInput.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const query = useMemo<ItemRationalisationQuery>(() => ({
    company_nos: companyNos,
    search: search || undefined,
    item_group: group || undefined,
    classification: classification || undefined,
    recommendation: recommendation || undefined,
    stock_filter: stockFilter || undefined,
    activity_period: activityPeriod || undefined,
    sort_by: sortBy,
    sort_dir: sortDir,
    page,
    page_size: pageSize,
    low_frequency_max: lowFrequencyMax,
    active_min_sales_12m: activeMinSales,
    dormant_months: dormantMonths,
    obsolete_months: obsoleteMonths,
  }), [companyNos, search, group, classification, recommendation, stockFilter, activityPeriod, sortBy, sortDir, page, pageSize, lowFrequencyMax, activeMinSales, dormantMonths, obsoleteMonths]);

  const fetchItems = useCallback(async () => {
    setRowsLoading(true);
    setRowsError("");
    try {
      const result = await getItemRationalisation(query);
      setResponse(result);
    } catch (error) {
      setRowsError(error instanceof Error ? error.message : "Unable to load item records.");
      setResponse(null);
    } finally {
      setRowsLoading(false);
    }
  }, [query]);

  useEffect(() => { void fetchItems(); }, [fetchItems]);

  const fetchDuplicates = useCallback(async () => {
    setDuplicatesLoading(true);
    setDuplicatesError("");
    try {
      const result = await getItemRationalisationDuplicates({
        company_nos: companyNos,
        page: duplicatePage,
        page_size: duplicatePageSize,
        confidence: confidence || undefined,
        low_frequency_max: lowFrequencyMax,
        active_min_sales_12m: activeMinSales,
        dormant_months: dormantMonths,
        obsolete_months: obsoleteMonths,
      });
      setDuplicateData({ pairs: result.pairs, total: result.total });
    } catch (error) {
      setDuplicatesError(error instanceof Error ? error.message : "Unable to load duplicate candidates.");
      setDuplicateData(null);
    } finally {
      setDuplicatesLoading(false);
    }
  }, [companyNos, duplicatePage, duplicatePageSize, confidence, lowFrequencyMax, activeMinSales, dormantMonths, obsoleteMonths]);

  useEffect(() => { void fetchDuplicates(); }, [fetchDuplicates]);

  const selectFilter = (setter: (value: string) => void) => (value: string) => { setter(value); setPage(1); };
  const handleSort = (field: string) => {
    setSortDir((current) => sortBy === field ? current === "asc" ? "desc" : "asc" : "asc");
    setSortBy(field);
    setPage(1);
  };
  const groups = response?.groups ?? [];
  const totalPages = Math.max(1, Math.ceil((response?.total ?? 0) / pageSize));
  const duplicateTotalPages = Math.max(1, Math.ceil((duplicateData?.total ?? 0) / duplicatePageSize));
  const startRecord = response?.total ? (page - 1) * pageSize + 1 : 0;
  const endRecord = Math.min(page * pageSize, response?.total ?? 0);

  const openInvestigation = async (code: string) => {
    const match = response?.rows.find((row) => row.item_code === code);
    if (match) {
      setSelectedItem(match);
      return;
    }
    setInspectionLoading(true);
    try {
      const result = await getItemRationalisation({
        company_nos: companyNos,
        search: code,
        page: 1,
        page_size: 100,
        low_frequency_max: lowFrequencyMax,
        active_min_sales_12m: activeMinSales,
        dormant_months: dormantMonths,
        obsolete_months: obsoleteMonths,
      });
      const found = result.rows.find((row) => row.item_code === code);
      if (found) setSelectedItem(found);
      else setExportMessage(`Item ${code} is not available in the current division scope.`);
    } catch {
      setExportMessage(`Could not load item ${code} for investigation.`);
    } finally {
      setInspectionLoading(false);
    }
  };

  const handleExport = async () => {
    setExporting(true);
    setExportMessage("");
    try {
      const exportQuery: ItemRationalisationQuery & { confidence?: string } = {
        ...query,
        page: undefined,
        page_size: undefined,
        recommendation: exportType === "recommendation" ? exportRecommendation : query.recommendation,
        confidence: confidence || "all",
      };
      const blob = await downloadItemRationalisationExport(exportType, exportQuery);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `hansa-item-rationalisation-${exportType}-${new Date().toISOString().slice(0, 10)}.xlsx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setExportMessage("Export downloaded.");
    } catch (error) {
      setExportMessage(error instanceof Error ? error.message : "Export could not be completed.");
    } finally {
      setExporting(false);
    }
  };

  const activeFilters = [search, group, classification, recommendation, stockFilter, activityPeriod].filter(Boolean).length;
  const resetFilters = () => {
    setSearchInput(""); setSearch(""); setGroup(""); setClassification(""); setRecommendation(""); setStockFilter(""); setActivityPeriod(""); setPage(1);
  };

  return (
    <div className="ir-page h-full min-h-0 overflow-y-auto bg-background text-foreground">
      <div className="mx-auto max-w-[1640px] px-4 py-5 sm:px-6 lg:px-8">
        <header className="mb-5 flex flex-col gap-4 border-b border-slate-200 pb-5 xl:flex-row xl:items-end xl:justify-between">
          <div>
            <div className="mb-2 flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.18em] text-teal-800"><span className="h-1.5 w-1.5 rounded-full bg-teal-700" />Migration workspace <span className="text-slate-300">/</span> Inventory</div>
            <h1 data-testid="heading-item-rationalisation" className="text-[27px] font-semibold tracking-[-0.04em] text-slate-900 sm:text-[32px]">Item rationalisation</h1>
            <p className="mt-1 max-w-2xl text-sm text-slate-500">Review item records across divisions before migration. Classification and recommendations are guidance, not actions.</p>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
            <SelectField label="Export selection" value={exportType} onChange={setExportType} testId="select-export-type" className="w-full sm:w-52" options={EXPORT_OPTIONS} />
            {exportType === "recommendation" && <SelectField label="Recommendation" value={exportRecommendation} onChange={setExportRecommendation} testId="select-export-recommendation" className="w-full sm:w-44" options={[{ value: "", label: "Choose recommendation" }, ...RECOMMENDATIONS.map((value) => ({ value, label: value }))]} />}
            <button data-testid="button-export-items" onClick={() => void handleExport()} disabled={exporting} className="inline-flex h-9 items-center justify-center gap-2 rounded-md bg-[#164f49] px-3.5 text-xs font-semibold text-white transition hover:bg-[#103f3a] disabled:cursor-wait disabled:opacity-60">
              {exporting ? <span className="h-3.5 w-3.5 animate-pulse rounded-full border-2 border-white/40 border-t-white" /> : <Download size={14} />}
              {exporting ? "Preparing file" : "Export .xlsx"}
            </button>
          </div>
        </header>

        {exportMessage && <div role="status" data-testid="status-export" className={`mb-4 flex items-center gap-2 rounded-md border px-3 py-2 text-xs ${exportMessage.includes("downloaded") ? "border-teal-200 bg-teal-50 text-teal-900" : "border-amber-200 bg-amber-50 text-amber-900"}`}><FileSpreadsheet size={14} />{exportMessage}</div>}

        <section aria-label="Item filters" className="mb-4 rounded-lg border border-slate-200 bg-white p-4 shadow-[0_1px_2px_rgba(25,45,40,0.04)]">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2"><Filter size={14} className="text-teal-800" /><h2 className="text-xs font-semibold text-slate-800">Find and refine</h2>{activeFilters > 0 && <span data-testid="text-active-filter-count" className="rounded-full bg-teal-50 px-2 py-0.5 text-[10px] font-medium text-teal-900">{activeFilters} active</span>}{inspectionLoading && <span data-testid="status-investigation-loading" className="text-[10px] text-teal-800">Loading item investigation…</span>}</div>
            <div className="flex items-center gap-3">
              <span data-testid="text-company-scope" className="text-[11px] text-slate-500">Division scope: <strong className="font-semibold text-slate-700">{companyNos.includes("all") || !companyNos.length ? "All divisions" : companyNos.map((no) => COMPANY_OPTIONS.find((option) => option.value === no)?.label ?? no).join(", ")}</strong></span>
              <button data-testid="button-reset-filters" onClick={resetFilters} className="text-[11px] font-medium text-slate-500 underline decoration-slate-300 underline-offset-2 hover:text-teal-800">Reset filters</button>
            </div>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-[minmax(230px,1.7fr)_repeat(5,minmax(130px,1fr))]">
            <label className="flex min-w-0 flex-col gap-1">
              <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-500">Item code or description</span>
              <span className="relative"><Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" /><input data-testid="input-item-search" value={searchInput} onChange={(event) => { setSearchInput(event.target.value); setPage(1); }} placeholder="Search item records…" className="h-9 w-full rounded-md border border-slate-200 bg-[#fbfcfb] pl-8 pr-3 text-xs outline-none placeholder:text-slate-400 focus:border-teal-700 focus:ring-2 focus:ring-teal-700/10" /></span>
            </label>
            <SelectField label="Item group" value={group} onChange={selectFilter(setGroup)} testId="select-item-group" options={[{ value: "", label: "All groups" }, ...groups.map((itemGroup) => ({ value: itemGroup.code || UNGROUPED_ITEM_GROUP_FILTER, label: itemGroup.code ? `${itemGroup.code} · ${itemGroup.name}` : `Unassigned · ${itemGroup.name}` }))]} />
            <SelectField label="Classification" value={classification} onChange={selectFilter(setClassification)} testId="select-classification" options={[{ value: "", label: "All classifications" }, ...CLASSIFICATIONS.map((value) => ({ value, label: value }))]} />
            <SelectField label="Recommendation" value={recommendation} onChange={selectFilter(setRecommendation)} testId="select-recommendation" options={[{ value: "", label: "All recommendations" }, ...RECOMMENDATIONS.map((value) => ({ value, label: value }))]} />
            <SelectField label="Stock" value={stockFilter} onChange={selectFilter(setStockFilter)} testId="select-stock-filter" options={[{ value: "", label: "Any stock status" }, { value: "available", label: "Available" }, { value: "zero", label: "Zero stock" }, { value: "commitments", label: "Open commitments" }]} />
            <SelectField label="Activity" value={activityPeriod} onChange={selectFilter(setActivityPeriod)} testId="select-activity-period" options={[{ value: "", label: "Any activity" }, { value: "12m", label: "Within 12 months" }, { value: "24m", label: "Within 24 months" }, { value: "36m", label: "Within 36 months" }, { value: "over36m", label: "Over 36 months" }, { value: "no-sales", label: "No sales history" }]} />
          </div>
        </section>

        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-md border border-slate-200 bg-white p-1">
            <button data-testid="tab-items" onClick={() => setTab("items")} className={`rounded px-3 py-1.5 text-xs font-medium ${tab === "items" ? "bg-[#164f49] text-white" : "text-slate-500 hover:text-slate-800"}`}>Items</button>
            <button data-testid="tab-duplicates" onClick={() => setTab("duplicates")} className={`inline-flex items-center gap-1.5 rounded px-3 py-1.5 text-xs font-medium ${tab === "duplicates" ? "bg-[#164f49] text-white" : "text-slate-500 hover:text-slate-800"}`}>Potential duplicates{duplicateData && <span className={`rounded px-1 text-[10px] ${tab === "duplicates" ? "bg-white/15 text-white" : "bg-slate-100 text-slate-600"}`}>{numberFormat.format(duplicateData.total)}</span>}</button>
          </div>
          <div className="flex items-center gap-3">
            <button data-testid="button-toggle-thresholds" aria-expanded={showThresholds} onClick={() => setShowThresholds((shown) => !shown)} className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-teal-800"><Settings2 size={14} />Classification thresholds{showThresholds ? <ChevronUp size={13} /> : <ChevronDown size={13} />}</button>
            {response?.stock_as_of && tab === "items" && <span data-testid="text-stock-as-of" className="text-[10px] text-slate-400">Stock snapshot {date(response.stock_as_of)}</span>}
          </div>
        </div>

        {showThresholds && <section data-testid="panel-classification-thresholds" className="mb-4 grid gap-3 rounded-lg border border-slate-200 bg-[#edf3f1] p-4 sm:grid-cols-2 xl:grid-cols-4">
          {[
            { name: "Low-frequency max sales", value: lowFrequencyMax, set: setLowFrequencyMax, min: 1, max: 20, suffix: "sales" },
            { name: "Active minimum sales · 12m", value: activeMinSales, set: setActiveMinSales, min: 1, max: 20, suffix: "sales" },
            { name: "Dormant after", value: dormantMonths, set: setDormantMonths, min: 1, max: 120, suffix: "months" },
            { name: "Potentially obsolete after", value: obsoleteMonths, set: setObsoleteMonths, min: 1, max: 240, suffix: "months" },
          ].map((threshold) => <label key={threshold.name} className="flex items-center justify-between gap-3 rounded-md border border-white/80 bg-white/75 px-3 py-2.5"><span><span className="block text-[11px] font-medium text-slate-700">{threshold.name}</span><span className="text-[10px] text-slate-400">Classification only</span></span><span className="flex items-center gap-1"><input data-testid={`input-threshold-${threshold.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`} type="number" min={threshold.min} max={threshold.max} value={threshold.value} onChange={(event) => threshold.set(Math.max(threshold.min, Number(event.target.value)))} className="h-8 w-16 rounded border border-slate-200 bg-white px-2 text-right font-mono text-xs outline-none focus:border-teal-700" /><span className="w-10 text-[10px] text-slate-500">{threshold.suffix}</span></span></label>)}
        </section>}

        {tab === "items" ? (
          <>
            <section className="overflow-hidden rounded-lg border border-slate-200 bg-white shadow-[0_1px_2px_rgba(25,45,40,0.04)]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
                <div><h2 className="text-xs font-semibold text-slate-800">Item register</h2><p className="mt-0.5 text-[10px] text-slate-400">Select a record to review its division footprint and advisory rationale.</p></div>
                <label className="flex items-center gap-2 text-[10px] text-slate-500">Rows
                  <select data-testid="select-page-size" value={pageSize} onChange={(event) => { setPageSize(Number(event.target.value)); setPage(1); }} className="h-7 rounded border border-slate-200 bg-white px-2 text-xs text-slate-700 outline-none focus:border-teal-700">{PAGE_SIZES.map((size) => <option key={size} value={size}>{size}</option>)}</select>
                </label>
              </div>
              <div className="max-w-full overflow-x-auto">
                <table className="w-full min-w-[2500px] text-xs">
                  <thead className="border-b border-border bg-muted/70"><tr>
                    <SortHeader label="Item Code" field="item_code" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} />
                    <SortHeader label="Alternative Code" field="alternative_code" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} />
                    <SortHeader label="Item Description" field="item_description" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} />
                    <SortHeader label="Item Group" field="item_group_name" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} />
                    <SortHeader label="Current Stock" field="current_stock" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Last Sale Date" field="last_sale_date" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Lifetime Sales Count" field="lifetime_sales_count" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Lifetime Sales Quantity" field="lifetime_sales_quantity" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Sales Count (12M)" field="sales_count_12m" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Sales Quantity (12M)" field="sales_quantity_12m" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Sales Quantity (24M)" field="sales_quantity_24m" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Sales Value (12M)" field="sales_value_12m" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Last Movement Date" field="last_movement_date" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Last Purchase Date" field="last_purchase_date" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} align="right" />
                    <SortHeader label="Classification" field="classification" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} />
                    <SortHeader label="Flag Reason" field="flag_reason" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} />
                    <SortHeader label="Migration Recommendation" field="migration_recommendation" sortBy={sortBy} sortDir={sortDir} onSort={handleSort} />
                  </tr></thead>
                  <tbody>
                    {rowsLoading ? <LoadingTableRows /> : rowsError ? (
                      <tr><td colSpan={17} className="px-4 py-14 text-center"><p data-testid="status-items-error" className="text-sm font-medium text-foreground">Item records could not be loaded</p><p className="mt-1 text-xs text-muted-foreground">{rowsError}</p><button data-testid="button-retry-items" onClick={() => void fetchItems()} className="mt-3 rounded border border-border px-3 py-1.5 text-xs font-medium text-primary hover:bg-accent">Retry</button></td></tr>
                    ) : response?.rows.length ? response.rows.map((item) => (
                      <tr
                        key={item.item_code}
                        data-testid={`row-item-${item.item_code}`}
                        tabIndex={0}
                        aria-label={`Inspect ${item.item_code}: ${item.item_description}`}
                        onClick={() => setSelectedItem(item)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            setSelectedItem(item);
                          }
                        }}
                        className="group cursor-pointer border-b border-border/70 transition-colors last:border-0 hover:bg-accent/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                      >
                        <td data-testid={`text-item-code-${item.item_code}`} className="px-3 py-3 font-mono text-[11px] font-semibold text-foreground">{item.item_code}</td>
                        <td data-testid={`text-item-alternative-code-${item.item_code}`} className="px-3 py-3 font-mono text-[11px] text-muted-foreground">{item.alternative_code || "—"}</td>
                        <td data-testid={`text-item-description-${item.item_code}`} className="max-w-[260px] truncate px-3 py-3 text-foreground" title={item.item_description}>{item.item_description}</td>
                        <td data-testid={`text-item-group-${item.item_code}`} className="max-w-[170px] truncate px-3 py-3 text-muted-foreground">{item.item_group_name || item.item_group_code || "—"}</td>
                        <td data-testid={`text-item-stock-${item.item_code}`} className="px-3 py-3 text-right font-mono tabular-nums text-foreground">{compact(item.current_stock)}</td>
                        <td data-testid={`text-item-last-sale-${item.item_code}`} className="px-3 py-3 text-right font-mono text-[11px] text-muted-foreground">{date(item.last_sale_date)}</td>
                        <td data-testid={`text-item-lifetime-count-${item.item_code}`} className="px-3 py-3 text-right font-mono tabular-nums text-foreground">{compact(item.lifetime_sales_count)}</td>
                        <td data-testid={`text-item-lifetime-quantity-${item.item_code}`} className="px-3 py-3 text-right font-mono tabular-nums text-foreground">{compact(item.lifetime_sales_quantity)}</td>
                        <td data-testid={`text-item-sales-count-12m-${item.item_code}`} className="px-3 py-3 text-right font-mono tabular-nums text-foreground">{compact(item.sales_count_12m)}</td>
                        <td data-testid={`text-item-sales-quantity-12m-${item.item_code}`} className="px-3 py-3 text-right font-mono tabular-nums text-foreground">{compact(item.sales_quantity_12m)}</td>
                        <td data-testid={`text-item-sales-quantity-24m-${item.item_code}`} className="px-3 py-3 text-right font-mono tabular-nums text-foreground">{compact(item.sales_quantity_24m)}</td>
                        <td data-testid={`text-item-sales-value-12m-${item.item_code}`} title={item.sales_value_12m == null ? response?.data_notes.sales_value_12m : undefined} className="px-3 py-3 text-right font-mono tabular-nums text-muted-foreground">{compact(item.sales_value_12m)}</td>
                        <td data-testid={`text-item-last-movement-${item.item_code}`} title={response?.data_notes.last_movement_date} className="px-3 py-3 text-right font-mono text-[11px] text-muted-foreground">{date(item.last_movement_date)}</td>
                        <td data-testid={`text-item-last-purchase-${item.item_code}`} title={response?.data_notes.last_purchase_date} className="px-3 py-3 text-right font-mono text-[11px] text-muted-foreground">{date(item.last_purchase_date)}</td>
                        <td data-testid={`text-item-classification-${item.item_code}`} className="px-3 py-3"><ClassificationPill value={item.classification} /></td>
                        <td data-testid={`text-item-flag-reason-${item.item_code}`} className="max-w-[260px] px-3 py-3 text-muted-foreground"><span className="line-clamp-2" title={item.flag_reason}>{item.flag_reason || "—"}</span></td>
                        <td data-testid={`text-item-recommendation-${item.item_code}`} className="px-3 py-3"><div className="flex items-center gap-2"><RecommendationPill value={item.migration_recommendation} /><span className="line-clamp-1 max-w-[240px] text-[10px] text-muted-foreground" title={item.recommendation_reason}>{item.recommendation_reason}</span></div></td>
                      </tr>
                    )) : (
                      <tr><td colSpan={17} className="px-4 py-16 text-center"><div className="mx-auto mb-2 flex h-9 w-9 items-center justify-center rounded-full bg-muted text-muted-foreground"><Search size={15} /></div><p data-testid="status-items-empty" className="text-sm font-medium text-foreground">No items match this view</p><p className="mt-1 text-xs text-muted-foreground">Try broadening or clearing the selected filters.</p><button data-testid="button-empty-reset-filters" onClick={resetFilters} className="mt-3 text-xs font-medium text-primary underline underline-offset-2">Clear filters</button></td></tr>
                    )}
                  </tbody>
                </table>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-[#fbfcfb] px-4 py-3">
                <p data-testid="text-pagination-range" className="text-[11px] text-slate-500">{rowsLoading ? "Loading records…" : `Showing ${startRecord.toLocaleString()}–${endRecord.toLocaleString()} of ${(response?.total ?? 0).toLocaleString()} items`}</p>
                <div className="flex items-center gap-2">
                  <button data-testid="button-page-previous" aria-label="Previous page" disabled={page <= 1 || rowsLoading} onClick={() => setPage((current) => Math.max(1, current - 1))} className="inline-flex h-7 items-center gap-1 rounded border border-slate-200 px-2 text-[11px] text-slate-600 hover:bg-white disabled:opacity-40"><ArrowLeft size={12} />Previous</button>
                  <span data-testid="text-page-number" className="min-w-[72px] text-center font-mono text-[10px] text-slate-500">{page} / {totalPages}</span>
                  <button data-testid="button-page-next" aria-label="Next page" disabled={page >= totalPages || rowsLoading} onClick={() => setPage((current) => Math.min(totalPages, current + 1))} className="inline-flex h-7 items-center gap-1 rounded border border-slate-200 px-2 text-[11px] text-slate-600 hover:bg-white disabled:opacity-40">Next<ArrowRight size={12} /></button>
                </div>
              </div>
            </section>
            {response?.data_notes && <section data-testid="panel-data-notes" className="mt-3 rounded-md border border-border bg-muted/40 px-3 py-3">
              <div className="flex items-start gap-2"><span className="mt-0.5 text-primary"><Check size={13} /></span><div className="space-y-1.5 text-[10px] leading-relaxed text-muted-foreground">
                <p data-testid="text-sales-history-coverage" className="font-medium text-foreground"><span className="font-semibold">Loaded sales coverage:</span> {date(response.sales_history_start)} to {date(response.sales_history_end)}. Lifetime sales count and quantity reflect loaded history only, not necessarily the full life of an item.</p>
                <p><span className="font-semibold text-foreground">Sales value:</span> {response.data_notes.sales_value_12m} Null values are shown as unavailable, not zero.</p>
                <p><span className="font-semibold text-foreground">Purchase date:</span> {response.data_notes.last_purchase_date}</p>
                <p><span className="font-semibold text-foreground">Physical movement:</span> {response.data_notes.last_movement_date} The feed does not contain a complete physical movement history.</p>
                <p><span className="font-semibold text-foreground">Sales scope:</span> {response.data_notes.internal_transfers}</p>
                {response.data_notes.sales_history && <p data-testid="text-sales-history-note">{response.data_notes.sales_history}</p>}
              </div></div>
            </section>}
          </>
        ) : (
          <section className="overflow-hidden rounded-lg border border-slate-200 bg-white shadow-[0_1px_2px_rgba(25,45,40,0.04)]">
            <div className="flex flex-wrap items-end justify-between gap-3 border-b border-slate-200 px-4 py-3">
              <div><h2 className="text-xs font-semibold text-slate-800">Potential duplicate pairs</h2><p className="mt-0.5 text-[10px] text-slate-400">Similarity candidates for manual review only. Nothing is merged by this screen.</p></div>
              <div className="flex items-end gap-3">
                <SelectField label="Confidence" value={confidence} onChange={(value) => { setConfidence(value); setDuplicatePage(1); }} testId="select-duplicate-confidence" className="w-40" options={[{ value: "", label: "Any confidence" }, { value: "very-strong", label: "Very strong" }, { value: "high", label: "High probability" }, { value: "possible", label: "Possible duplicate" }, { value: "low", label: "Low confidence" }]} />
                <label className="flex flex-col gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">Rows
                  <select data-testid="select-duplicate-page-size" value={duplicatePageSize} onChange={(event) => { setDuplicatePageSize(Number(event.target.value)); setDuplicatePage(1); }} className="h-9 rounded-md border border-slate-200 bg-white px-2 text-xs font-normal text-slate-700">{[10, 25, 50, 100].map((size) => <option key={size} value={size}>{size}</option>)}</select>
                </label>
              </div>
            </div>
            {duplicatesLoading ? <div data-testid="status-duplicates-loading" className="space-y-4 p-5">{[1, 2, 3, 4].map((skeleton) => <div key={skeleton} className="h-16 animate-pulse rounded bg-slate-100" />)}</div>
              : duplicatesError ? <div className="px-4 py-14 text-center"><p data-testid="status-duplicates-error" className="text-sm font-medium text-slate-800">Duplicate candidates could not be loaded</p><p className="mt-1 text-xs text-slate-500">{duplicatesError}</p><button data-testid="button-retry-duplicates" onClick={() => void fetchDuplicates()} className="mt-3 rounded border border-slate-200 px-3 py-1.5 text-xs font-medium text-teal-900 hover:bg-teal-50">Retry</button></div>
                : duplicateData?.pairs.length ? duplicateData.pairs.map((pair) => <DuplicateCard key={`${pair.item_code_a}:${pair.item_code_b}`} pair={pair} onInspect={openInvestigation} />)
                  : <div className="px-4 py-16 text-center"><div className="mx-auto mb-2 flex h-9 w-9 items-center justify-center rounded-full bg-slate-100 text-slate-400"><Search size={15} /></div><p data-testid="status-duplicates-empty" className="text-sm font-medium text-slate-700">No duplicate pairs in this confidence range</p><p className="mt-1 text-xs text-slate-400">Choose another confidence level or review a different division scope.</p></div>}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-[#fbfcfb] px-4 py-3">
              <p data-testid="text-duplicate-pagination-range" className="text-[11px] text-slate-500">{duplicatesLoading ? "Loading candidates…" : `Showing ${duplicateData?.total ? (duplicatePage - 1) * duplicatePageSize + 1 : 0}–${Math.min(duplicatePage * duplicatePageSize, duplicateData?.total ?? 0)} of ${(duplicateData?.total ?? 0).toLocaleString()} pairs`}</p>
              <div className="flex items-center gap-2">
                <button data-testid="button-duplicate-page-previous" disabled={duplicatePage <= 1 || duplicatesLoading} onClick={() => setDuplicatePage((current) => Math.max(1, current - 1))} className="inline-flex h-7 items-center gap-1 rounded border border-slate-200 px-2 text-[11px] text-slate-600 hover:bg-white disabled:opacity-40"><ArrowLeft size={12} />Previous</button>
                <span data-testid="text-duplicate-page-number" className="min-w-[72px] text-center font-mono text-[10px] text-slate-500">{duplicatePage} / {duplicateTotalPages}</span>
                <button data-testid="button-duplicate-page-next" disabled={duplicatePage >= duplicateTotalPages || duplicatesLoading} onClick={() => setDuplicatePage((current) => Math.min(duplicateTotalPages, current + 1))} className="inline-flex h-7 items-center gap-1 rounded border border-slate-200 px-2 text-[11px] text-slate-600 hover:bg-white disabled:opacity-40">Next<ArrowRight size={12} /></button>
              </div>
            </div>
          </section>
        )}
      </div>

      {selectedItem && <ItemInvestigation item={selectedItem} onClose={() => setSelectedItem(null)} />}
    </div>
  );
}
