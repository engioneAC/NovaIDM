import type {
  AIActionRecord,
  AIMessage,
  AppConfig,
  DownloadTask,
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

export const api = {
  ping: () =>
    request<{
      status: string;
      app: string;
      version: string;
      pid: number;
      active_downloads: number;
      total_speed: number;
      gpt_configured: boolean;
      gpt_model: string;
      port: number;
    }>("/api/ping"),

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
    ai_risk_note?: string;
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
  renameTask: (id: string, filename: string, category = "") =>
    request<{ status: string; task: DownloadTask }>(
      `/api/tasks/${encodeURIComponent(id)}/rename`,
      { body: { filename, category } }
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

  getConfig: () => request<AppConfig>("/api/config"),
  updateConfig: (patch: Partial<AppConfig>) =>
    request<AppConfig>("/api/config", { method: "PUT", body: patch }),

  batchExtract: (raw_text: string) =>
    request<{ items: Array<{ url: string; filename: string; category: string }> }>(
      "/api/batch/extract",
      { body: { raw_text } }
    ),
  grabWebpage: (url: string, extensions: string[]) =>
    request<{
      items: Array<{ url: string; filename: string; label?: string; category: string }>;
    }>("/api/batch/grab-webpage", { body: { url, extensions } }),

  aiRename: (payload: {
    url: string;
    page_title?: string;
    current_filename?: string;
    mime_type?: string;
    total_size?: number;
  }) =>
    request<{
      filename?: string;
      category?: string;
      risk_level?: string;
      risk_note?: string;
      reason?: string;
    }>("/api/ai/rename", { body: payload }),

  aiExtractUrls: (raw_text: string) =>
    request<{
      items: Array<{ url: string; filename?: string; category?: string; risk?: string; note?: string }>;
      summary?: string;
    }>("/api/ai/extract-urls", { body: { raw_text } }),

  aiSummarize: (taskId: string) =>
    request<{ ok: boolean; summary?: string; error?: string }>(
      `/api/ai/summarize/${encodeURIComponent(taskId)}`,
      { body: {} }
    ),

  aiTest: (draft?: Record<string, unknown>) =>
    request<{ ok: boolean; message?: string; model?: string; latency_ms?: number }>(
      "/api/ai/test",
      { body: draft ?? {} }
    ),

  aiModels: (draft?: Record<string, unknown>) =>
    request<{ models: string[] }>("/api/ai/models", { body: draft ?? {} }),

  aiHistory: () =>
    request<{ messages: Array<{ role: string; content: string; created_at: number }> }>(
      "/api/ai/history"
    ),

  aiClearHistory: () => request("/api/ai/history", { method: "DELETE" }),

  async streamAiChat(
    payload: {
      user_text: string;
      history: Array<{ role: string; content: string }>;
      selected_task_id?: string;
    },
    handlers: {
      onDelta: (chunk: string) => void;
      onDone: (reply: string, actions: AIActionRecord[]) => void;
      onError: (message: string) => void;
    },
    signal?: AbortSignal
  ): Promise<void> {
    const res = await fetch("/api/ai/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    });
    if (!res.ok || !res.body) {
      let detail = `AI 请求失败 (${res.status})`;
      try {
        const err = await res.json();
        if (typeof err?.detail === "string") detail = err.detail;
      } catch {
        // ignore
      }
      handlers.onError(detail);
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finished = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data: ")) continue;
        try {
          const evt = JSON.parse(trimmed.slice(6));
          if (evt.type === "delta" && typeof evt.content === "string") {
            handlers.onDelta(evt.content);
          } else if (evt.type === "done") {
            finished = true;
            handlers.onDone(evt.reply || "", evt.actions_executed || []);
          } else if (evt.type === "error") {
            finished = true;
            handlers.onError(evt.detail || "AI 处理出错");
          }
        } catch {
          // ignore partial JSON
        }
      }
    }
    if (!finished) {
      handlers.onDone("", []);
    }
  },
};

export function parseStoredAiMessages(
  rows: Array<{ role: string; content: string; created_at?: number }>
): AIMessage[] {
  const result: AIMessage[] = [];
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i];
    if (row.role === "action") {
      let parsed: AIActionRecord | null = null;
      try {
        parsed = JSON.parse(row.content);
      } catch {
        parsed = { name: "操作", result: { ok: true, message: row.content } };
      }
      const prev = result[result.length - 1];
      if (prev && prev.role === "assistant") {
        prev.actions = [...(prev.actions ?? []), parsed!];
      } else {
        result.push({
          id: `hist-${i}`,
          role: "action",
          content: row.content,
          actions: [parsed!],
          created_at: row.created_at,
        });
      }
    } else if (row.role === "user" || row.role === "assistant") {
      result.push({
        id: `hist-${i}`,
        role: row.role,
        content: row.content,
        created_at: row.created_at,
      });
    }
  }
  return result;
}
