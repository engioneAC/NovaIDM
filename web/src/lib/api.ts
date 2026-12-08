import type {
  AppConfig,
  BrowserDownloadPrefill,
  DownloadTask,
  NativeMessagingStatus,
  ProbeInfo,
} from "@/types";

async function request<T>(
  path: string,
  options?: { method?: string; body?: unknown }
): Promise<T> {
  const init: RequestInit = {
    method: options?.method ?? (options?.body !== undefined ? "POST" : "GET"),
    headers: options?.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
  };
  const res = await fetch(path, init);
  const text = await res.text();
  let data: unknown = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!res.ok) {
    const detail =
      typeof (data as { detail?: unknown })?.detail === "string"
        ? (data as { detail: string }).detail
        : `请求失败 (${res.status})`;
    throw new Error(detail);
  }
  return data as T;
}

async function requestConfig(method = "GET", body?: Partial<AppConfig>): Promise<AppConfig> {
  const { gpt: _gpt, gpt_configured: _configured, ...config } =
    await request<AppConfig & { gpt?: unknown; gpt_configured?: boolean }>("/api/config", { method, body });
  return config;
}

export const api = {
  registerNativeMessaging: () =>
    request<NativeMessagingStatus>("/api/system/native-messaging/register", { body: {} }),
  getPopup: (id: string) => request<BrowserDownloadPrefill>(`/api/popups/${encodeURIComponent(id)}`),

  getTasks: () =>
    request<{ tasks: DownloadTask[]; total_speed: number }>("/api/tasks"),

  getTaskDetail: (taskId: string) =>
    request<{
      task: DownloadTask;
      speed_history: number[];
      global_speed_history: Array<{ ts: number; speed: number }>;
    }>(`/api/tasks/${encodeURIComponent(taskId)}`),

  probeUrl: (payload: {
    url: string;
    referer?: string;
    cookies?: string;
    user_agent?: string;
    extra_headers?: Record<string, string>;
  }) => request<ProbeInfo>("/api/tasks/probe", { body: payload }),

  addDownload: (payload: {
    url: string;
    audio_url?: string;
    quality_label?: string;
    filename?: string;
    save_dir?: string;
    category?: string;
    threads?: number;
    speed_limit_kbps?: number;
    schedule_at?: string;
    referer?: string;
    cookies?: string;
    user_agent?: string;
    page_title?: string;
    mime_type?: string;
    extra_headers?: Record<string, string>;
    auto_start?: boolean;
    show_dialog?: boolean;
  }) => request<{ status: string; task?: DownloadTask }>("/api/downloads", { body: { ...payload, show_dialog: false } }),

  addBatch: (items: Array<{ url: string; filename?: string }>, auto_start = true) =>
    request<{ status: string; count: number; tasks: DownloadTask[] }>("/api/downloads/batch", {
      body: { items, auto_start },
    }),

  pauseTask: (id: string) => request(`/api/tasks/${encodeURIComponent(id)}/pause`, { body: {} }),
  resumeTask: (id: string) => request(`/api/tasks/${encodeURIComponent(id)}/resume`, { body: {} }),
  restartTask: (id: string) => request(`/api/tasks/${encodeURIComponent(id)}/restart`, { body: {} }),
  deleteTask: (id: string, deleteFile = false) =>
    request(`/api/tasks/${encodeURIComponent(id)}/delete?delete_file=${deleteFile ? "true" : "false"}`, {
      body: {},
    }),
  pauseAll: () => request<{ status: string; count: number }>("/api/tasks/pause-all", { body: {} }),
  resumeAll: () => request<{ status: string; count: number }>("/api/tasks/resume-all", { body: {} }),
  setTaskSpeedLimit: (id: string, speed_limit_kbps: number) =>
    request<{ status: string; task: DownloadTask }>(
      `/api/tasks/${encodeURIComponent(id)}/speed-limit`,
      { body: { speed_limit_kbps } }
    ),
  scheduleTask: (id: string, schedule_at: string) =>
    request<{ status: string; task: DownloadTask }>(
      `/api/tasks/${encodeURIComponent(id)}/schedule`,
      { body: { schedule_at } }
    ),
  computeHashes: (id: string) =>
    request<{ status: string; md5: string; sha256: string }>(
      `/api/tasks/${encodeURIComponent(id)}/hash`,
      { body: {} }
    ),
  openTaskFile: (id: string) => request(`/api/tasks/${encodeURIComponent(id)}/open`, { body: {} }),
  revealTaskFile: (id: string) => request(`/api/tasks/${encodeURIComponent(id)}/reveal`, { body: {} }),

  startQueue: () => request<{ status: string; count: number }>("/api/queue/start", { body: {} }),
  stopQueue: () => request<{ status: string; count: number }>("/api/queue/stop", { body: {} }),

  getConfig: () => requestConfig(),
  updateConfig: (patch: Partial<AppConfig>) => requestConfig("PUT", patch),

  batchExtract: (raw_text: string) =>
    request<{ items: Array<{ url: string; filename: string; category: string }> }>(
      "/api/batch/extract",
      { body: { raw_text } }
    ),
  grabWebpage: (url: string, extensions: string[]) =>
    request<{
      items: Array<{ url: string; filename: string; label?: string; category: string }>;
    }>("/api/batch/grab-webpage", { body: { url, extensions } }),
};
