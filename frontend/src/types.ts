export interface Folder {
  id: string;
  name: string;
  sort_order: number;
  created_at: string;
  updated_at: string;
  document_count?: number;
}

export interface ActiveTaskBrief {
  id: string;
  status: string;
  pause_reason: string | null;
  last_error?: string | null;
}

export interface DocumentItem {
  id: string;
  folder_id: string | null;
  folder_name?: string | null;
  title: string;
  original_filename: string;
  file_size: number;
  sha256: string;
  page_count: number;
  status: string;
  parse_status: string;
  error_message: string | null;
  notes: string;
  authors: string;
  doi: string;
  toc?: TocEntry[];
  title_manually_set?: number;
  total_sentences: number;
  translated_sentences: number;
  completed_pages: number;
  failed_pages: number;
  sentence_coverage?: number;
  completion_confirmed?: number;
  last_page: number;
  scroll_ratio: number;
  last_read_at: string | null;
  deleted_at: string | null;
  created_at: string;
  updated_at: string;
  progress: number;
  file_exists?: boolean | null;
  active_task?: ActiveTaskBrief | null;
}

export interface ReadingSession {
  id: string;
  document_id: string;
  client_session_id: string;
  page_number: number;
  started_at: string;
  last_active_at: string;
  duration_seconds: number;
}

export interface TaskRecord {
  id: string;
  status: string;
  pause_reason?: string | null;
  current_page?: number | null;
  completed_pages: number;
  failed_pages: number;
  total_pages: number;
  last_error?: string | null;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface DocumentDetails extends DocumentItem {
  file_path_display?: string;
  manual_edited_count?: number;
  reading_sessions?: ReadingSession[];
  recent_tasks?: TaskRecord[];
  upload_warning?: string;
}

export interface LibrarySummary {
  all: number;
  recent: number;
  uncategorized: number;
  trash: number;
  folders: Folder[];
}

export interface DocumentListResponse {
  items: DocumentItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface TocEntry {
  title: string;
  level: number;
  page_number: number;
}

export interface SourcePart {
  sentence_id: string;
  text: string;
  source_page: number;
  bbox?: number[] | null;
}

export interface AlignmentItem {
  id: string;
  sentence_ids: string[];
  page_number: number;
  paragraph_id: string | null;
  kind: string;
  source_text: string;
  source_parts: SourcePart[];
  translation: string;
  machine_translation: string | null;
  custom_translation: string | null;
  is_group: boolean;
  is_split: boolean;
  is_manually_edited: boolean;
  translation_status: string;
  revision: number;
  bbox?: number[] | null;
  end_page_number?: number;
  warning: string | null;
  updated_at: string;
}

export interface FigureLabelInfo {
  label_id: string;
  bbox: number[];
  origin: string;
  source_text: string;
  translation: string;
  is_manually_edited: boolean;
  manual_target?: string | null;
}

export interface PdfTextSpan {
  text: string;
  bbox: number[];
  size: number;
  baseline: number;
}

export interface PdfLinkBox {
  bbox: number[];
  uri: string | null;
  target_page: number | null;
}

export interface PageResponse {
  document_id: string;
  page_id: string;
  page_number: number;
  page_count: number;
  page: {
    page_id: string;
    page_number: number;
    status: string;
    sentence_count: number;
    completed_sentences: number;
    error_message: string | null;
    width: number | null;
    height: number | null;
  };
  items: AlignmentItem[];
  sentence_bboxes?: Record<string, number[][]>;
  translated_boxes?: Record<string, number[][]>;
  figure_labels?: FigureLabelInfo[];
  layout_flags?: { ocr_running?: boolean; ocr_done?: boolean; ocr_needed?: boolean };
  text_spans?: PdfTextSpan[];
  links?: PdfLinkBox[];
  continuations: Array<{
    sentence_id: string;
    start_page_number: number;
    segment_text: string;
    translation: string | null;
  }>;
  document: Partial<DocumentItem> & { id: string; title: string; toc?: TocEntry[] };
  task: TaskRecord | null;
}

export interface Sentence {
  sentence_id: string;
  document_id: string;
  page_number: number;
  source_text: string;
  machine_translation: string | null;
  edited_translation: string | null;
  final_translation: string | null;
  is_manually_edited: number;
  revision: number;
  translation_status: string;
  warning: string | null;
  updated_at: string;
}

export interface EditHistoryEntry {
  id: string;
  sentence_id: string;
  document_id: string;
  source: string;
  old_text: string | null;
  new_text: string | null;
  old_final_translation: string | null;
  new_final_translation: string | null;
  note?: string | null;
  created_at: string;
}

export interface SearchMatch {
  sentence_id: string;
  page_number: number;
  snippet: string;
  matched_in: "source" | "translation" | "both";
  translation_status: string;
}

export interface ModelCatalogItem {
  key: string;
  name: string;
  short_name: string;
  filename: string;
  size_bytes: number;
  min_ram_gb: number;
  recommended_ram_gb: number;
  recommended: boolean;
  description: string;
  context_size: number;
  installed: boolean;
  selected: boolean;
}

export interface ModelStatus {
  state: string;
  provider: string;
  provider_setting: string;
  supports_llama?: boolean;
  nmt_installed?: boolean;
  nmt?: { installed?: boolean; beam_size?: number; size_mb?: number } | null;
  model_key: string;
  model_name: string;
  model_description: string;
  min_ram_gb: number;
  model_installed: boolean;
  model_path: string;
  custom_model_active: boolean;
  binary_installed: boolean;
  binary_path: string;
  server_running: boolean;
  server_reachable: boolean;
  owns_process: boolean;
  external_api?: {
    base_url: string;
    model: string;
    key_configured: boolean;
    reachable: boolean;
    model_present: boolean;
    models: string[];
    detail: string;
  } | null;
  verified: boolean;
  verified_at: string;
  ready_for_translation: boolean;
  self_test: {
    ok: boolean;
    message: string;
    sample_source?: string;
    sample_zh?: string;
    latency_ms?: number;
    memory_mb?: number;
    tested_at?: string;
  } | null;
  last_error: string | null;
  download: {
    active: boolean;
    phase: string;
    percent: number;
    downloaded_bytes: number;
    total_bytes: number;
    speed_bps: number;
    filename: string;
    cancellable: boolean;
  };
  hardware: {
    arch: string;
    total_ram_gb: number;
    available_ram_mb: number;
    low_memory_device: boolean;
    process_rss_mb: number;
    disk_free_gb: number;
  };
  catalog: ModelCatalogItem[];
  ollama?: { reachable?: boolean; model_present?: boolean; models?: string[]; detail?: string } | null;
}

export interface ModelSettings {
  provider: string;
  model_key: string;
  custom_model_path: string;
  binary_path: string;
  context_size: number;
  threads: number;
  temperature: number;
  top_p: number;
  top_k: number;
  repetition_penalty: number;
  ollama_url: string;
  ollama_model: string;
  external_base_url: string;
  external_model: string;
  external_api_key: string;
  external_api_key_set?: boolean;
  external_api_key_clear?: boolean;
  auto_start: boolean;
  auto_resume_on_recovery: boolean;
  batch_sentences: number;
  batch_max_chars: number;
  min_free_memory_mb: number;
  max_concurrency: number;
  [key: string]: unknown;
}

export interface TranslationSettings {
  style: string;
  preserve_references: boolean;
  target_language: string;
  source_language: string;
  [key: string]: unknown;
}

export interface ReadingSettings {
  theme: "light" | "dark" | "system";
  font_size: number;
  line_height: number;
  font_family: "system" | "serif" | "sans";
  sync_scroll: boolean;
  highlight_active: boolean;
  show_page_markers: boolean;
  [key: string]: unknown;
}

export interface SettingsData {
  model: ModelSettings;
  translation: TranslationSettings;
  reading: ReadingSettings;
}

export interface SettingsPatch {
  model?: Partial<ModelSettings>;
  translation?: Partial<TranslationSettings>;
  reading?: Partial<ReadingSettings>;
}

export interface SettingsResponse {
  settings: SettingsData;
  app: {
    version: string;
    onboarding_completed: boolean;
    data_dir: string;
    platform: string;
    supports_llama?: boolean;
  };
}

export interface StorageInfo {
  data_dir: string;
  pdf_dir: string;
  backup_dir: string;
  size_bytes: { total: number; pdfs: number; models: number; backups: number; database: number };
  disk: { total_bytes: number; free_bytes: number; used_percent: number };
  counts: { documents: number; folders: number; sentences: number; edit_history: number };
  locked_by_env: boolean;
  maintenance_active: boolean;
  maintenance_reason: string | null;
  last_operation: Record<string, unknown> | null;
  health: { ok: boolean; errors: string[] };
}

export interface BackupItem {
  filename: string;
  size_bytes: number;
  modified_at: string;
  created_at?: string;
  document_count?: number | null;
  sentence_count?: number | null;
  has_manifest?: boolean;
  is_pre_restore: boolean;
}
