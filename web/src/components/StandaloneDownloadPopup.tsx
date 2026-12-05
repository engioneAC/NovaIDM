import { useEffect, useState } from "react";
import { Download, Minus, X } from "lucide-react";
import { DownloadForm } from "@/components/AddDownloadModal";
import { SegmentBar } from "@/components/SegmentBar";
import { Button } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { getNativeApi, syncNativeTheme } from "@/lib/native";
import { ACTIVE_STATUSES, STATUS_LABELS, formatBytes, formatEta, formatSizeOrUnknown, formatSpeed } from "@/lib/utils";
import type { AppConfig, BrowserDownloadPrefill, DownloadTask } from "@/types";

export function StandaloneDownloadPopup({ popupId }: { popupId: string }) {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [theme, setTheme] = useState<AppConfig["theme"]>("light");
  const [prefill, setPrefill] = useState<BrowserDownloadPrefill | null>(null);
  const [task, setTask] = useState<DownloadTask | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [missing, setMissing] = useState(false);
  const taskId = task?.id;

  useEffect(() => {
    let alive = true;
    Promise.all([api.getConfig(), api.getPopup(popupId)]).then(([cfg, payload]) => {
      if (alive) {
        setConfig(cfg);
        setTheme(cfg.theme);
        setPrefill(payload);
      }
    }).catch((err: Error) => {
      if (alive) setError(err.message);
    });
    return () => { alive = false; };
  }, [popupId]);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const dark = theme === "dark" || (theme === "system" && media.matches);
      document.documentElement.classList.toggle("dark", dark);
      document.documentElement.classList.toggle("is-desktop", Boolean(getNativeApi()));
      void syncNativeTheme(dark ? "dark" : "light");
    };
    apply();
    media.addEventListener("change", apply);
    window.addEventListener("pywebviewready", apply);
    return () => {
      media.removeEventListener("change", apply);
      window.removeEventListener("pywebviewready", apply);
    };
  }, [theme]);

  useEffect(() => {
    let disposed = false;
    let socket: WebSocket | undefined;
    let reconnect: number | undefined;
    let pending = false;
    let revision = 0;

    const refresh = async () => {
      if (!taskId || pending) return;
      pending = true;
      const startedAt = revision;
      try {
        const result = await api.getTaskDetail(taskId);
        if (!disposed && revision === startedAt) setTask(result.task);
      } catch {
        // Keep the most recent task state while the bridge reconnects.
      } finally {
        pending = false;
      }
    };

    const connect = () => {
      const protocol = location.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(`${protocol}//${location.host}/ws/events`);
      socket.onopen = () => void refresh();
      socket.onmessage = (event) => {
        try {
          const message = JSON.parse(event.data);
          if (message.event === "config_updated") {
            void api.getConfig().then((cfg) => {
              if (!disposed) setTheme(cfg.theme);
            }).catch(() => {});
          } else if (taskId && message.data?.id === taskId && message.event.startsWith("task_")) {
            revision++;
            if (message.event === "task_deleted") setMissing(true);
            else if (typeof message.data.progress === "number") setTask(message.data);
          }
        } catch {
          // Ignore malformed events.
        }
      };
      socket.onclose = () => {
        if (!disposed) reconnect = window.setTimeout(connect, 1800);
      };
    };

    connect();
    const poll = taskId ? window.setInterval(() => void refresh(), 1200) : undefined;
    return () => {
      disposed = true;
      window.clearInterval(poll);
      window.clearTimeout(reconnect);
      socket?.close();
    };
  }, [taskId]);

  const run = async (action: () => Promise<unknown>) => {
    setError("");
    try {
      await action();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const close = () => void run(async () => {
    const native = getNativeApi();
    if (native) await native.close();
    else window.close();
  });

  const complete = task?.status === "completed";
  const isActive = Boolean(task && ACTIVE_STATUSES.has(task.status));
  const canPause = Boolean(task && (ACTIVE_STATUSES.has(task.status) || ["queued", "scheduled"].includes(task.status)));
  const progress = complete ? 100 : Math.max(0, Math.min(100, task?.progress || 0));

  return (
    <main className="flex h-screen flex-col overflow-hidden bg-background/80 text-foreground">
      <header className="flex h-10 shrink-0 select-none items-center border-b border-black/[0.06] pr-1 dark:border-white/[0.07]">
        <div className="pywebview-drag-region flex h-full min-w-0 flex-1 cursor-move items-center gap-2 px-3.5">
          <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-foreground text-background">
            <Download size={12} strokeWidth={2} />
          </span>
          <h1 className="truncate text-[13px] font-semibold tracking-tight" title={task?.filename}>
            {task?.filename || "新建下载"}
          </h1>
        </div>
        {task && (
          <Button
            size="sm"
            variant="ghost"
            title="打开主界面"
            onClick={() => void run(async () => { await getNativeApi()?.show_main_window?.(); })}
          >
            主界面
          </Button>
        )}
        <Button
          size="icon"
          variant="ghost"
          aria-label="最小化"
          onClick={() => void run(async () => { await getNativeApi()?.minimize(); })}
        >
          <Minus size={14} strokeWidth={1.6} />
        </Button>
        <Button
          size="icon"
          variant="ghost"
          aria-label="关闭"
          className="hover:bg-red-500 hover:text-white dark:hover:bg-red-500 dark:hover:text-white"
          onClick={close}
        >
          <X size={14} strokeWidth={1.6} />
        </Button>
      </header>
      {error && (
        <p
          role="alert"
          className="shrink-0 truncate border-b border-red-500/15 bg-red-500/[0.06] px-4 py-1.5 text-xs text-red-600 dark:text-red-400"
          title={error}
        >
          {error}
        </p>
      )}
      {task ? (
        <section aria-label="下载进度" className="flex min-h-0 flex-1 flex-col">
          <div className="flex min-h-0 flex-1 flex-col justify-center gap-2.5 overflow-y-auto px-4 py-3">
            <div className="flex items-baseline justify-between gap-2 text-xs tabular-nums">
              <span className="truncate text-muted-foreground">
                {missing ? "任务已删除" : STATUS_LABELS[task.status]}
                {task.speed > 0 && ` · ${formatSpeed(task.speed)}`}
              </span>
              <strong className="text-[14px] font-semibold text-foreground">{progress.toFixed(1)}%</strong>
            </div>
            <div
              role="progressbar"
              aria-label="下载进度"
              aria-valuenow={progress}
              className="relative h-1.5 shrink-0 overflow-hidden rounded-full bg-foreground/10"
            >
              <div
                className={`relative h-full rounded-full transition-[width] duration-200 ${
                  complete
                    ? "bg-emerald-500"
                    : task.status === "error"
                      ? "bg-red-500"
                      : "bg-blue-500"
                } ${isActive ? "progress-shimmer" : ""}`}
                style={{ width: `${progress}%` }}
              />
            </div>
            <div className="flex justify-between gap-2 text-[11.5px] tabular-nums text-muted-foreground">
              <span>{formatBytes(task.downloaded_size)} / {formatSizeOrUnknown(task.total_size)}</span>
              <span>{complete ? "已完成" : `剩余 ${formatEta(task.eta_seconds)}`}</span>
            </div>
            <SegmentBar task={task} compact />
            {task.status === "error" && task.error_message && (
              <p className="truncate text-xs text-red-600 dark:text-red-400" title={task.error_message}>
                {task.error_message}
              </p>
            )}
          </div>
          <div className="flex shrink-0 items-center justify-end gap-2 border-t border-black/[0.06] bg-black/[0.02] px-4 py-2.5 dark:border-white/[0.07] dark:bg-white/[0.025]">
            {missing ? (
              <Button size="sm" variant="secondary" onClick={close}>关闭</Button>
            ) : complete ? (
              <>
                <Button size="sm" variant="primary" onClick={() => void run(() => api.openTaskFile(task.id))}>打开文件</Button>
                <Button size="sm" variant="secondary" onClick={() => void run(() => api.revealTaskFile(task.id))}>打开目录</Button>
                <Button size="sm" variant="ghost" onClick={close}>关闭</Button>
              </>
            ) : (
              <>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => void run(async () => {
                    setBusy(true);
                    try {
                      await (canPause ? api.pauseTask(task.id) : api.resumeTask(task.id));
                    } finally {
                      setBusy(false);
                    }
                  })}
                >
                  {canPause ? "暂停" : "继续"}
                </Button>
                <Button size="sm" variant="ghost" onClick={close}>后台运行</Button>
              </>
            )}
          </div>
        </section>
      ) : prefill && config ? (
        <DownloadForm
          open
          standalone
          config={config}
          prefill={prefill}
          onCancel={close}
          onNotify={setError}
          onCreated={(created, autoStart) => {
            if (!autoStart) {
              close();
            } else {
              setError("");
              setTask(created);
              void run(async () => { await getNativeApi()?.resize_popup?.(460, 236); });
            }
          }}
        />
      ) : !error && (
        <p role="status" className="px-5 py-4 text-[13px] text-muted-foreground">正在读取下载信息…</p>
      )}
    </main>
  );
}
