// Typed client for the FastAPI backend (web/backend/main.py).

export type SnapshotStatus = "ready" | "queued" | "rendering" | "failed" | "missing";

/** A model file in data/generated. */
export type ModelFile = {
  file: string;
  name: string;
  description: string; // the model's title line (line 2 of an .mpd)
  model_url: string | null; // null if the file is gone
  image_url: string | null; // the sibling .png, once it exists
  bom_url: string | null; // the sibling .csv bill of materials, once it exists
  parts: number | null; // total parts, from the BOM
  info_url: string | null; // the sibling .md: notes about the model (its prompt, say), if any
  info_heading: string | null; // the first H2 in the sibling .md, without the heading markers
  size: number;
  mtime: number;
  status: SnapshotStatus; // of the snapshot
  error: string | null;
  bom_status: SnapshotStatus;
  bom_error: string | null;
  origin?: string | null; // "editor": saved from the 3D editor
  build?: string; // the build this file is a version of (My Builds page)
};

export type EnvironmentVariable = { id: string; name: string; value: null; has_value: boolean; fixed: boolean };
export type SandboxIsolation = { state: "on" | "off" | "n/a"; detail: string };
export type DatabaseStatus = { state: "ok" | "unavailable" | "off"; detail: string };
export type EnvironmentState = { variables: EnvironmentVariable[]; jev_source?: "typesafe" | "jev_openrouter" | "openrouter" | "none"; sandbox_isolation?: SandboxIsolation; database?: DatabaseStatus };
export type EnvironmentUpdate = { id?: string; name: string; value: string | null };
export type ModelProfile = {
  model: string; name: string; context_window: number | null; efforts: string[]; default_effort: string | null; context_budgets: number[];
  max_output_tokens?: number | null; tools?: boolean | null; vision?: boolean | null; reasoning?: boolean | null;
  pricing?: { input: number | null; output: number | null; currency: string; note?: string; tiers?: { over_prompt_tokens: number; input: number; output: number }[] } | null;
  source_url?: string | null; source_label?: string | null; verified_at?: string | null;
  lookup_status?: "live" | "published" | "unavailable"; recommendation?: string | null;
};
export type LlmEntry = { id: string; model_name: string; litellm_params: Record<string, unknown> };

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json", ...init.headers } : init?.headers,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      const d = body.detail;
      detail = typeof d === "string" ? d : typeof d?.detail === "string" ? d.detail : JSON.stringify(d);
    } catch {
      /* not JSON */
    }
    throw Object.assign(new Error(detail || `HTTP ${res.status}`), { status: res.status });
  }
  const type = res.headers.get("content-type") || "";
  return (type.includes("json") ? res.json() : res.text()) as Promise<T>;
}

const json = (body: unknown) => JSON.stringify(body);

export const api = {
  environment: () => request<EnvironmentState>("/api/environment"),
  checkEnvironment: (name: string, id?: string) => request<{ preconfigured: boolean; saved: boolean }>(`/api/environment/check?name=${encodeURIComponent(name)}&exclude_id=${encodeURIComponent(id ?? "")}`),
  saveEnvironment: (variables: EnvironmentUpdate[]) => request<{ variables: EnvironmentVariable[] }>("/api/environment", { method: "PUT", body: json({ variables }) }),
  catalog: () => request<{ models: ModelProfile[] }>("/api/model-catalog"),
  models: () => request<{ models: ModelFile[]; pending: number }>("/api/models"),
  deleteModel: (filename: string) => request<{ deleted: string[] }>(`/api/models/${encodeURIComponent(filename)}`, { method: "DELETE" }),

  llmModels: () => request<{ models: LlmEntry[]; default_id: string | null; understanding_id?: string | null }>("/api/llm-models"),
  setQuickModel: (id: string) => request<{ understanding_id: string | null }>("/api/llm-understanding/default", { method: "PUT", body: json({ id }) }),
  createLlm: (entry: { model_name: string; litellm_params: Record<string, unknown> }) => request<LlmEntry>("/api/llm-models", { method: "POST", body: json(entry) }),
  providerKeys: () => request<{ keys: Record<string, boolean>; rejected: string[] }>("/api/llm-providers/keys"),
  testProvider: (p: string) => request<{ ok: boolean; status?: string; message?: string; error?: string }>(`/api/llm-providers/${encodeURIComponent(p)}/test`, { method: "POST" }),
};

export const downloadUrl = (url: string) => url + (url.includes("?") ? "&" : "?") + "download=1";

/** Download the sibling GLB, or convert and cache one when none exists. */
export async function downloadGlb(modelUrl: string, fileName: string): Promise<void> {
  const res = await fetch(`/api/glb?url=${encodeURIComponent(modelUrl)}`);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : res.statusText);
  }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await res.blob());
  link.download = fileName.replace(/\.[^.]+$/, "") + ".glb";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

/** The 3D viewer (three.js), or the 3D player that animates the build (Rust/WebAssembly). */
export type ViewerMode = "viewer" | "player";

export const viewerUrl = (modelUrl: string, parts?: number | null, mode: ViewerMode = "viewer") =>
  `/viewer/${mode}.html?model=${encodeURIComponent(modelUrl)}` + (parts != null ? `&parts=${parts}` : "");


export function timeAgo(seconds: number): string {
  const diff = Date.now() / 1000 - seconds;
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  if (diff < 86400 * 7) return `${Math.floor(diff / 86400)} d ago`;
  return new Date(seconds * 1000).toLocaleDateString();
}

// --- My Parts: the user's own inventories (Rebrickable CSV) and the agent steering built on them ---

export type PartsMode = "off" | "prefer" | "only";

export type Inventory = {
  id: string; name: string; place: string; created_at: number; source_filename: string | null;
  distinct_parts: number; distinct_colours: number; total_pieces: number; spare_pieces: number;
  unmapped_parts: number; unmapped_colours: number;
  review_items?: number; review_pieces?: number; // colour-family pieces waiting for a colour; not in total_pieces
  kind?: "import" | "set" | "loose"; schema?: number; virtual?: boolean;
  set?: { set_num: string; brand?: string; manual?: boolean; name: string; year: number; theme: string; num_parts: number; copies: number; state: "parts" | "built"; dropped_pieces: number };
  origin?: { format?: string; file?: string; scans?: number };
};
type BuildableLine = { part: string; colour: number; colour_name: string; description: string; needed: number; owned: number; missing: number };
export type BuildableModel = {
  file: string; id: string; set_id: string | null; description: string; pieces: number; matched: number; completeness: number;
  missing: number; missing_lines: number; custom_pieces: number; top_missing: BuildableLine[];
  maybe_matched?: number; maybe_completeness?: number; // colour-family pieces that could fill gaps; never mixed into matched/completeness
  substituted_matched?: number; substituted_completeness?: number; // only with substitute=true; never mixed into completeness
};
export type BuildableStatus = { state: "idle" | "building" | "ready"; done: number; total: number; error?: string };
export type BuildableReport = {
  inventories: string[]; inventory_pieces: number; maybe_pieces?: number; unmapped_pieces: number; unmapped_share: number; substitute_colours: boolean;
  counts: { models: number; parsed: number; skipped: number; too_small: number; subvariants: number; ranked: number };
  warnings: string[]; results: BuildableModel[]; status: BuildableStatus;
};
export type BuildableQuery = { ids: string[]; limit?: number; min_parts?: number; max_missing_share?: number | null; query?: string; substitute?: boolean };
/** A Brickit Pileometer import: pile photos with colour families, mapped to default LDraw colours. */
export type PileometerSummary = {
  scans: number; rows: number; pieces: number; matched_rows: number;
  assigned_pieces: number; review_pieces: number;
  families: { family: string; colour: number | null; colour_name: string; candidates: { colour: number; name: string }[]; rows: number; pieces: number }[];
};
export type ImportReport = {
  dialect: string; format?: string; total_rows: number; total_pieces: number; spare_pieces: number;
  unmapped_parts: { rb_part: string; colour: number | string; qty: number; name?: string; family?: string; reason?: string }[];
  unmapped_colours: { rb_colour: number | string; part: string; qty: number; family?: string; reason?: string }[];
  warnings: string[];
  pileometer?: PileometerSummary;
};
type InventoryRow = { part: string; colour: number; colour_name: string; qty: number; description: string };
export type InventoryDetail = {
  inventory: Inventory; rows: InventoryRow[]; total: number;
  top_colours: { colour: number; colour_name: string; qty: number }[];
};
/** What the backend found missing from the inventories once a model was published. */
export type PartsCheck = {
  mode: PartsMode; complete: boolean; needed_total: number; owned_total: number; summary: string;
  short: { part: string; colour: number; colour_name: string; needed: number; owned: number; missing: number }[];
  sources?: { name: string; kind: string; pieces: number }[];   // where the covered pieces come from, in list order
};

export const inventoryApi = {
  list: () => request<{ inventories: Inventory[] }>("/api/inventories"),
  detail: (id: string, q: { query?: string; colour?: number | null; limit?: number; offset?: number } = {}) => {
    const params = new URLSearchParams();
    if (q.query) params.set("query", q.query);
    if (q.colour != null) params.set("colour", String(q.colour));
    if (q.limit != null) params.set("limit", String(q.limit));
    if (q.offset) params.set("offset", String(q.offset));
    return request<InventoryDetail>(`/api/inventories/${encodeURIComponent(id)}?${params}`);
  },
  rename: (id: string, name: string) =>
    request<{ inventory: Inventory }>(`/api/inventories/${encodeURIComponent(id)}`, { method: "PATCH", body: json({ name }) }),
  setPlace: (id: string, place: string) =>
    request<{ inventory: Inventory }>(`/api/inventories/${encodeURIComponent(id)}`, { method: "PATCH", body: json({ place }) }),
  remove: (id: string) => request<{ ok: true }>(`/api/inventories/${encodeURIComponent(id)}`, { method: "DELETE" }),
  /** The ranked list, or the cache build's progress (HTTP 202) while the bundled models' parts lists are still being scanned. */
  buildable: (q: BuildableQuery) => {
    const params = new URLSearchParams({ ids: q.ids.join(",") });
    if (q.limit != null) params.set("limit", String(q.limit));
    if (q.min_parts != null) params.set("min_parts", String(q.min_parts));
    if (q.max_missing_share != null) params.set("max_missing_share", String(q.max_missing_share));
    if (q.query) params.set("query", q.query);
    if (q.substitute) params.set("substitute", "true");
    return request<BuildableReport | BuildableStatus>(`/api/inventories/buildable?${params}`);
  },
  buildableStatus: () => request<BuildableStatus>("/api/inventories/buildable/status"),
  buildableWarm: () => request<BuildableStatus>("/api/inventories/buildable/warm", { method: "POST" }),
};

// --- the collection: sources added together, with history, imports with preview, sets, quick add ---

export type CollectionColour = { colour: number; name: string; qty: number };
export type CollectionPart = {
  part: string; description: string; category: string; size: string; total: number; note: string; maybe: number;
  colours: CollectionColour[]; sources: { id: string; name: string; qty: number }[];
};
export type CollectionBrowse = {
  parts: CollectionPart[]; total: number;
  totals: { pieces: number; parts: number; review_items: number; review_pieces: number };
  collection: { pieces: number; parts: number; colours: number; sources: number };
  facets: {
    colours: CollectionColour[]; categories: { category: string; parts: number }[]; sizes: { size: string; parts: number }[];
    sources: { id: string; name: string; kind: string; pieces: number }[];
  };
};
export type CollectionQuery = { q?: string; colour?: number | null; category?: string; size?: string; source?: string; sort?: string; maybe?: boolean; limit?: number; offset?: number };
export type PartDetail = {
  part: string; description: string; category: string; size: string; note: string; total: number;
  rows: { source: string; source_name: string; kind: string; colour: number; colour_name: string; qty: number }[];
  maybe: { source: string; source_name: string; id: string; family: string; qty: number }[];
};
export type CollectionOp =
  | { op: "add" | "set"; part: string; colour: number; qty: number }
  | { op: "remove"; part: string; colour: number }
  | { op: "review_resolve"; id: string; colour: number; qty?: number }
  | { op: "review_discard"; id: string }
  | { op: "move"; part: string; colour: number; to_colour?: number; to_part?: string; qty?: number };
export type PartMatch = { part: string; description: string; category: string; size: string };
export type OpsResult = { batch: number | null; changes: number; source: Inventory; pieces?: number };
export type HistoryBatch = { batch: number; ts: number; note: string; summary: string; changes: number; kind: "edit" | "replace" | "undo" | "create"; undone: boolean; undoable: boolean };
export type ReviewItem = { id: string; part: string; description: string; qty: number; note: string; brickit_part: string; candidates: { colour: number; name: string; owned: boolean }[] };
export type ReviewGroup = { source: string; source_name: string; family: string; pieces: number; candidates: ReviewItem["candidates"]; items: ReviewItem[] };
export type ColourSystem = "bricklink" | "rebrickable" | "ldraw" | "name";
/** The owner's column choice for a generic CSV: header names, and how the colour column is written. */
export type ColumnMapping = { part: string; colour: string; qty: string; system: ColourSystem };
export type NeedsMapping = {
  needs_mapping: { headers: string[]; sample: string[][]; guess: Partial<ColumnMapping>; saved: ColumnMapping | null; signature: string; systems: ColourSystem[] };
};
export type PageLine = { part: string; colour: string; qty: number; confidence: number; flags: string[]; text: string; page: number; needs_review: boolean };
export type PageRead = { method: "pdf-text" | "ocr"; csv: string; lines: PageLine[]; warnings: string[]; review_below: number };
export type ImportPreview = {
  preview_id: string; name: string; format: string; report: ImportReport; same_name: string | null;
  mapping?: ColumnMapping; mapping_remembered?: boolean;
  totals: { lines: number; pieces: number; parts: number; colours: number; review_items: number; review_pieces: number; unmapped_pieces: number };
};
export type DiffLine = { part: string; colour: number; colour_name: string; description: string; before: number; after: number };
export type ImportDiff = {
  added: number; removed: number; changed: number; unchanged: number; pieces_before: number; pieces_after: number;
  lines: { added: DiffLine[]; removed: DiffLine[]; changed: DiffLine[] };
  review: { before_items: number; after_items: number; before_pieces: number; after_pieces: number };
  target: { id: string; name: string };
};
export type ExportFormat = "bricklink-xml" | "rebrickable-csv" | "csv";
export type ExportSummary = {
  format: ExportFormat; title: string; filename: string; lines: number; pieces: number; omitted_lines: number; omitted_pieces: number;
  omitted: { part: string; colour: number; colour_name: string; qty: number; reason: string }[]; notes: string[];
};
/** The download address of an export; the browser saves the file. */
export const exportUrl = (format: ExportFormat, scope: string) => `/api/collection/export?${qs({ format, scope })}`;
export type CatalogSet = { set_num: string; number: string; brand: string; name: string; year: number; theme: string; num_parts: number; mapped_pieces: number; dropped_pieces: number };
export type QuickItem = {
  line: string; qty: number | null; qty_assumed: boolean; colour: number | null; colour_name: string;
  colour_candidates: { colour: number; name: string }[]; part: string | null; description: string; category: string;
  candidates: { part: string; description: string; category: string }[]; status: "ok" | "needs_part" | "needs_colour"; message: string; notes: string[];
};

const qs = (params: Record<string, string | number | boolean | null | undefined>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "" && v !== false) p.set(k, String(v));
  return p.toString();
};
const sid = (id: string) => encodeURIComponent(id);

export const collectionApi = {
  overview: () => request<{ sources: Inventory[]; collection: CollectionBrowse["collection"]; facets: CollectionBrowse["facets"] }>("/api/collection"),
  browse: (q: CollectionQuery) => request<CollectionBrowse>(`/api/collection/parts?${qs({ ...q })}`),
  part: (part: string) => request<PartDetail>(`/api/collection/parts/${encodeURIComponent(part)}`),
  setNote: (part: string, note: string) => request<{ part: string; note: string }>(`/api/collection/parts/${encodeURIComponent(part)}/note`, { method: "PUT", body: json({ note }) }),
  colours: () => request<{ colours: { code: number; name: string }[] }>("/api/collection/colours"),
  partSearch: (q: string, near = "") => request<{ parts: PartMatch[]; total: number }>(`/api/collection/part-search?${qs({ q, near })}`),
  ops: (source: string, ops: CollectionOp[], note = "") => request<OpsResult>(`/api/collection/sources/${sid(source)}/ops`, { method: "POST", body: json({ ops, note }) }),
  history: (source: string) => request<{ batches: HistoryBatch[]; undo_batch: number | null }>(`/api/collection/sources/${sid(source)}/history`),
  undo: (source: string) => request<{ undone: number; summary: string; source: Inventory }>(`/api/collection/sources/${sid(source)}/undo`, { method: "POST" }),
  review: () => request<{ groups: ReviewGroup[]; items: number; pieces: number }>("/api/collection/review"),
  resolveReview: (body: { source: string; id?: string; family?: string; colour?: number; qty?: number; discard?: boolean }) =>
    request<OpsResult>("/api/collection/review", { method: "POST", body: json(body) }),
  readPage: (data: string) => request<PageRead>("/api/collection/imports/read-page", { method: "POST", body: json({ data }) }),
  previewImport: (name: string, csv: string, include_spares: boolean, filename: string, family_colours?: Record<string, number>,
                  how?: { format?: string; mapping?: ColumnMapping }) =>
    request<ImportPreview | NeedsMapping>("/api/collection/imports/preview", { method: "POST", body: json({ name, csv, include_spares, filename, family_colours, ...how }) }),
  importDiff: (previewId: string, replace: string) => request<ImportDiff>(`/api/collection/imports/${sid(previewId)}/diff`, { method: "POST", body: json({ replace }) }),
  commitImport: (previewId: string, body: { name?: string; replace?: string }) =>
    request<{ inventory: Inventory; report: ImportReport; diff?: Omit<ImportDiff, "lines">; batch?: number }>(`/api/collection/imports/${sid(previewId)}/commit`, { method: "POST", body: json(body) }),
  sets: (query: string) => request<{ sets: CatalogSet[] }>(`/api/catalog/sets?${qs({ query, limit: 20 })}`),
  addSet: (set_num: string, copies: number, state: "parts" | "built", brand?: string) =>
    request<{ inventory: Inventory }>("/api/collection/sets", { method: "POST", body: json({ set_num, copies, state, brand }) }),
  addManualSet: (set: { brand: string; name: string; code: string; year: number | null; copies: number; state: "parts" | "built" }) =>
    request<{ inventory: Inventory }>("/api/collection/sets/manual", { method: "POST", body: json(set) }),
  quickParse: (text: string) => request<{ items: QuickItem[]; ok: number; total: number }>("/api/collection/quick-add/parse", { method: "POST", body: json({ text }) }),
  exportPreview: (format: string, scope: string) => request<ExportSummary>(`/api/collection/export/preview?${qs({ format, scope })}`),
  quickAdd: (items: { part: string; colour: number; qty: number }[]) =>
    request<OpsResult & { pieces: number }>("/api/collection/quick-add", { method: "POST", body: json({ items }) }),
};

// --- reservations and shortage lists: parts held by models and sets the owner built ---

export type ShortageLine = {
  part: string; colour: number; colour_name: string; description: string; needed: number; owned: number; reserved: number;
  available: number; missing: number; maybe: number; substitutes: { colour: number; colour_name: string; available: number }[];
  missing_with_substitutes?: number;
};
export type Shortage = { mode: "exact" | "substitute"; needed: number; covered: number; missing: number; lines: ShortageLine[]; missing_with_substitutes?: number };
export type Reservation = {
  id: string; model: string; build: string; chat: string | null; state: string; created_at: number; pieces: number; distinct_parts: number;
  short_pieces: number; short: { part: string; colour: number; colour_name: string; reserved: number; owned: number; short: number }[];
};
/** An owned set as GET /api/sets returns it: brand, picture, copies and piece counts (on_hand + missing = pieces). */
export type OwnedSet = {
  id: string; source_name: string; place: string; set_num: string; name: string; year: number; theme: string; num_parts: number;
  brand: string; image: string; copies: number; state: "parts" | "built"; pieces: number; distinct_parts: number;
  reserved: number; missing: number; on_hand: number;
};
export type SetImageSettings = { remote_fetch: boolean; source: string };

export const setsApi = {
  list: () => request<{ sets: OwnedSet[] }>("/api/sets"),
  imageSettings: () => request<SetImageSettings>("/api/set-images/settings"),
  setRemoteFetch: (remote_fetch: boolean) =>
    request<SetImageSettings>("/api/set-images/settings", { method: "PUT", body: json({ remote_fetch }) }),
  uploadImage: (source: string, file: File) =>
    request<{ set_num: string; image: string }>(`/api/sets/${sid(source)}/image`, { method: "POST", body: file, headers: { "Content-Type": file.type } }),
  removeImage: (source: string) => request<{ removed: boolean }>(`/api/sets/${sid(source)}/image`, { method: "DELETE" }),
};

export type BuiltSet = { source: string; name: string; pieces: number };

export const reservationsApi = {
  list: () => request<{ reservations: Reservation[]; built_sets: BuiltSet[] }>("/api/collection/reservations"),
  reserve: (model: string, chat?: string) =>
    request<{ reservation: Omit<Reservation, "short" | "short_pieces" | "pieces" | "distinct_parts">; shortage: Shortage }>("/api/collection/reservations", { method: "POST", body: json({ model, chat }) }),
  release: (id: string) => request<{ released: string; model: string | null }>(`/api/collection/reservations/${sid(id)}`, { method: "DELETE" }),
  setSetState: (source: string, state: "parts" | "built") =>
    request<{ inventory: Inventory }>(`/api/collection/sources/${sid(source)}/set-state`, { method: "PUT", body: json({ state }) }),
  shortage: (model: string, mode: "exact" | "substitute" = "exact") =>
    request<Shortage & { model: string }>(`/api/collection/shortage?${qs({ model, mode })}`),
  exportUrl: (model: string, format: "csv" | "text", mode: "exact" | "substitute" = "exact") =>
    `/api/collection/shortage/export?${qs({ model, format, mode })}`,
  exportText: (model: string, mode: "exact" | "substitute" = "exact") =>
    fetch(`/api/collection/shortage/export?${qs({ model, format: "text", mode })}`).then(r => r.text()),
};

/** A bundled set model (data/models-annotated) as the 3D viewer can load it. */
export const referenceModelUrl = (file: string) => `/reference-models/${encodeURIComponent(file)}`;

// ---- Manual editor palette (task 04) -------------------------------------------------------------
export type EditorColour = { code: number; name: string; hex: string };
export type PaletteColourRow = { colour: number; name: string; owned: number; used: number; available: number };
export type PaletteItem = {
  part: string; ref: string; description: string; colours: PaletteColourRow[]; in_inventory: boolean;
  owned_total: number | null; available_total: number | null; used_up: boolean;
};
export type PaletteResult = { mode: PartsMode; items: PaletteItem[]; more: boolean };
export const paletteApi = {
  colours: () => request<{ colours: EditorColour[] }>("/api/editor/colours"),
  search: (build: string, q: { query?: string; colour?: number | null; inventoryOnly?: boolean; limit?: number }) => {
    const params = new URLSearchParams();
    if (q.query) params.set("query", q.query);
    if (q.colour != null) params.set("colour", String(q.colour));
    if (q.inventoryOnly) params.set("inventory_only", "true");
    if (q.limit != null) params.set("limit", String(q.limit));
    return request<PaletteResult>(`${buildBase(build)}/editor/palette?${params}`);
  },
};

// ---- Builds: a model project with versions; coding agents, the 3D editor and generators are ways to work on it ----------
export type BuildOrigin = "generator" | "ai" | "editor" | "import";
export type BuildSource = { kind: BuildOrigin | "empty"; generator?: string; params?: Record<string, unknown>; filename?: string };
export type BuildVersion = ModelFile & {
  version: number; origin: BuildOrigin; title: string; created_at: number;
};
export type BuildSummary = {
  id: string; key: string; title: string; created_at: number; updated_at: number; source: BuildSource;
  versions: number; latest: (ModelFile & { version: number }) | null; latest_origin?: BuildOrigin | null; pending: boolean;
};
export type BuildDetail = {
  build: BuildSummary; versions: BuildVersion[]; source: BuildSource; pending: boolean;
  settings_open: boolean; latest_from_generator: boolean;
};

/** One parameter of a generator, as JSON schema (ldraw_tools/generators/base.py). */
export type ParamSpec = {
  type?: string | string[]; enum?: (string | number)[]; minimum?: number; maximum?: number; default?: unknown;
  description?: string; "x-colour"?: boolean; "x-even"?: boolean; "x-component"?: string; "x-parent"?: string; "x-label"?: string; uniqueItems?: boolean; items?: { enum?: string[] };
  properties?: Record<string, ParamSpec>; // a group of the building grammar (footprint, roof...)
};
export type GeneratorEntry = {
  id: string; title: string; kind?: "template"; families: string[]; kinds: string[]; description: string; roles: string[];
  params: { properties: Record<string, ParamSpec> }; defaults: Record<string, unknown>;
  presets?: Record<string, { title: string; description: string; config: Record<string, unknown> }>; // the building grammar
};
export type GeneratorList = { generators: GeneratorEntry[]; colours: { name: string; code: number }[] };

/** What /api/describe (the fast path's decision engine, docs/plans/done/phase2/fast-path.md) answers. A 404 means the
 *  engine is not installed: the Describe box then offers only the AI. */
export type DescribeEstimate = { eur_low?: number; eur_high?: number; minutes_low?: number; minutes_high?: number; basis?: string };
export type Describe = {
  route: "generator" | "edit" | "needs_ai" | "clarify" | "agent";
  generator?: string; title?: string; params?: Record<string, unknown>; notes?: string[];
  changes?: { param: string; label: string; from: unknown; to: unknown }[]; history?: "undo" | "revert";
  question?: string; reason?: string; estimate?: DescribeEstimate; understanding_cost_eur?: number | null;
};

const buildBase = (id: string) => `/api/builds/${encodeURIComponent(id)}`;
export const buildsApi = {
  list: () => request<{ builds: BuildSummary[]; pending: number }>("/api/builds"),
  create: (title: string, source?: BuildSource) => request<BuildDetail & { id: string }>("/api/builds", { method: "POST", body: json({ title, source }) }),
  get: (id: string) => request<BuildDetail>(buildBase(id)),
  rename: (id: string, title: string) => request<BuildDetail>(buildBase(id), { method: "PATCH", body: json({ title }) }),
  generators: () => request<GeneratorList>("/api/generators"),
  importFile: (id: string, filename: string, content: string) =>
    request<{ version: number; file: string }>(`${buildBase(id)}/import`, { method: "POST", body: json({ filename, content }) }),
  remove: (id: string) => request<{ deleted: string[] }>(buildBase(id), { method: "DELETE" }),
};

export const ORIGIN_LABEL: Record<BuildOrigin, string> = { generator: "Generator", ai: "AI", editor: "Edited by you", import: "Imported" };
