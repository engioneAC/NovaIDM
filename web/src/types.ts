export type TaskStatus =
  | "queued"
  | "probing"
  | "downloading"
  | "merging"
  | "paused"
  | "completed"
  | "error"
  | "scheduled";

export interface SegmentState {
  index: number;
  start: number;
  end: number;
  downloaded: number;
  done: boolean;
  status: "pending" | "active" | "done" | "error" | string;
}

export interface DownloadTask {
  id: string;
  url: string;
  final_url: string;
  filename: string;
  save_dir: string;
  file_path: string;
  category: string;
  status: TaskStatus;
  total_size: number;
  downloaded_size: number;
  progress: number;
  speed: number;
  eta_seconds: number;
  threads: number;
  supports_range: boolean;
  is_hls: boolean;
  speed_limit_kbps: number;
  referer: string;
  page_title: string;
  mime_type: string;
  error_message: string;
  schedule_at: string;
  sha256: string;
  md5: string;
  ai_summary: string;
  ai_risk_note: string;
  created_at: number;
  completed_at: number;
  segments: SegmentState[];
  audio_url?: string;
  quality_label?: string;
}

export interface CategoryRule {
  key: string;
  name: string;
  extensions: string;
  save_dir: string;
  use_last_save_dir: boolean;
  last_save_dir: string;
  builtin: boolean;
}

export interface GPTConfig {
  enabled: boolean;
  provider: string;
  base_url: string;
  api_key: string;
  model: string;
  temperature: number;
  timeout: number;
  auto_ai_rename: boolean;
  system_prompt: string;
}

export interface AppConfig {
  download_dir: string;
  default_threads: number;
  max_concurrent_downloads: number;
  global_speed_limit_kbps: number;
  retry_count: number;
  retry_delay_sec: number;
  connect_timeout_sec: number;
  user_agent: string;
  proxy_url: string;
  clipboard_monitor: boolean;
  minimize_to_tray: boolean;
  show_notifications: boolean;
  auto_categorize_folders: boolean;
  theme: "light" | "dark" | "system";
  bridge_host: string;
  bridge_port: number;
  bridge_token: string;
  show_dialog_on_browser_capture: boolean;
  ffmpeg_path: string;
  category_dirs: Record<string, string>;
  gpt: GPTConfig;
  categories: CategoryRule[];
  temp_dir: string;
  use_server_timestamp: boolean;
  duplicate_file_action: "rename" | "overwrite" | "skip";
  play_sound_on_complete: boolean;
  complete_sound_path: string;
  intercept_extensions: string[];
  excluded_domains: string[];
  min_intercept_size_mb: number;
  // Server-provided read-only helpers
  ffmpeg_detected?: string;
  extension_dir?: string;
  gpt_configured?: boolean;
  default_intercept_extensions?: string[];
}

export interface ProbeInfo {
  url: string;
  final_url: string;
  filename: string;
  total_size: number;
  supports_range: boolean;
  mime_type: string;
  category: string;
  save_dir?: string;
  is_hls?: boolean;
}

export interface BrowserDownloadPrefill {
  url: string;
  audio_url?: string;
  quality_label?: string;
  filename?: string;
  save_dir?: string;
  category?: string;
  referer?: string;
  cookies?: string;
  user_agent?: string;
  page_title?: string;
  mime_type?: string;
  ext?: string;
  extra_headers?: Record<string, string>;
}

export interface AIActionRecord {
  name?: string;
  tool?: string;
  args?: Record<string, unknown>;
  result?: Record<string, unknown>;
}

export interface AIMessage {
  id: string;
  role: "user" | "assistant" | "action";
  content: string;
  actions?: AIActionRecord[];
  created_at?: number;
}

export interface BatchCandidate {
  url: string;
  filename: string;
  category: string;
  label?: string;
  risk?: string;
  note?: string;
  selected: boolean;
}

export type StatusFilter =
  | "all"
  | "downloading"
  | "paused"
  | "queue"
  | "completed"
  | "error";

export type SortKey = "newest" | "name" | "size" | "progress" | "speed";
