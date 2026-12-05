import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { TooltipProvider } from "@/components/ui/primitives";
import { TitleBar } from "@/components/TitleBar";
import { Sidebar } from "@/components/Sidebar";
import { TaskList } from "@/components/TaskList";
import { RightDrawer } from "@/components/RightDrawer";
import { AddDownloadModal } from "@/components/AddDownloadModal";
import { BatchModal } from "@/components/BatchModal";
import { SettingsModal } from "@/components/SettingsModal";
import { ExtensionModal } from "@/components/ExtensionModal";
import { CommandPalette } from "@/components/CommandPalette";
import { ClipboardToast } from "@/components/ClipboardToast";
import { api, parseStoredAiMessages } from "@/lib/api";
import { copyToClipboard, getNativeApi, isDesktopShell, syncNativeTheme } from "@/lib/native";
import type {
  AIMessage,
  AppConfig,
  BrowserDownloadPrefill,
  DownloadTask,
  SortKey,
  StatusFilter,
} from "@/types";
import { ACTIVE_STATUSES, CATEGORY_FALLBACK_LABELS } from "@/lib/utils";

const STATUS_TITLES: Record<StatusFilter, string> = {
  all: "全部任务",
  downloading: "下载中",
  paused: "已暂停",
  queue: "队列与计划",
  completed: "已完成",
  error: "失败",
};

function matchesStatus(task: DownloadTask, filter: StatusFilter): boolean {
  switch (filter) {
    case "all":
      return true;
    case "downloading":
      return ACTIVE_STATUSES.has(task.status);
    case "paused":
      return task.status === "paused";
    case "queue":
      return task.status === "queued" || task.status === "scheduled" || task.status === "paused";
    case "completed":
      return task.status === "completed";
    case "error":
      return task.status === "error";
  }
}

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [tasks, setTasks] = useState<DownloadTask[]>([]);
  const [totalSpeed, setTotalSpeed] = useState(0);
  const [bridgeOnline, setBridgeOnline] = useState(true);
  const [speedHistories, setSpeedHistories] = useState<Record<string, number[]>>({});

  // Navigation & filtering
  const [activeStatus, setActiveStatus] = useState<StatusFilter | null>("all");
  const [activeCategory, setActiveCategory] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortKey, setSortKey] = useState<SortKey>("newest");
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());

  // Right drawer (Inspector / AI)
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<"inspector" | "ai">("inspector");
  const [inspectedId, setInspectedId] = useState<string | null>(null);

  // AI chat state
  const [aiMessages, setAiMessages] = useState<AIMessage[]>([]);
  const [aiStreaming, setAiStreaming] = useState(false);
  const [aiStreamText, setAiStreamText] = useState("");

  // Modals & Toasts
  const [addOpen, setAddOpen] = useState(false);
  const [addPrefill, setAddPrefill] = useState<BrowserDownloadPrefill | null>(null);
  const [batchOpen, setBatchOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [extensionOpen, setExtensionOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [clipboardUrl, setClipboardUrl] = useState<string | null>(null);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  const notify = useCallback((msg: string) => {
    setToastMsg(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToastMsg(null), 3200);
  }, []);

  // Desktop class marker for transparent Mica shell
  useEffect(() => {
    const applyDesktopMarker = () => {
      if (isDesktopShell()) {
        document.documentElement.classList.add("is-desktop");
      }
    };
    applyDesktopMarker();
    window.addEventListener("pywebviewready", applyDesktopMarker);
    return () => window.removeEventListener("pywebviewready", applyDesktopMarker);
  }, []);

  // Theme application & DWM Mica dark-mode sync
  const themePref: "light" | "dark" | "system" = config?.theme || "light";
  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const resolved: "light" | "dark" =
        themePref === "system" ? (media.matches ? "dark" : "light") : themePref;
      document.documentElement.classList.toggle("dark", resolved === "dark");
      void syncNativeTheme(resolved);
    };
    apply();
    window.addEventListener("pywebviewready", apply);
    media.addEventListener("change", apply);
    return () => {
      window.removeEventListener("pywebviewready", apply);
      media.removeEventListener("change", apply);
    };
  }, [themePref]);

  const refreshTasks = useCallback(async () => {
    try {
      const res = await api.getTasks();
      setTasks(res.tasks);
      setTotalSpeed(res.total_speed);
      setBridgeOnline(true);
      setSpeedHistories((prev) => {
        const next = { ...prev };
        for (const t of res.tasks) {
          if (ACTIVE_STATUSES.has(t.status)) {
            const arr = next[t.id] ? [...next[t.id], t.speed] : [t.speed];
            next[t.id] = arr.slice(-60);
          } else if (next[t.id] && next[t.id][next[t.id].length - 1] !== 0) {
            next[t.id] = [...next[t.id], 0].slice(-60);
          }
        }
        return next;
      });
    } catch {
      setBridgeOnline(false);
    }
  }, []);

  const refreshConfig = useCallback(async () => {
    try {
      const cfg = await api.getConfig();
      setConfig(cfg);
    } catch {
      // ignore
    }
  }, []);

  const refreshAiHistory = useCallback(async () => {
    try {
      const res = await api.aiHistory();
      setAiMessages(parseStoredAiMessages(res.messages || []));
    } catch {
      // ignore
    }
  }, []);

  // Initial load
  useEffect(() => {
    void refreshConfig();
    void refreshTasks();
    void refreshAiHistory();
  }, [refreshConfig, refreshTasks, refreshAiHistory]);

  // WebSocket live event connection + gentle fallback polling
  useEffect(() => {
    let ws: WebSocket | null = null;
    let retryTimer: number | null = null;
    let refreshTimer: number | null = null;
    let disposed = false;

    const scheduleRefresh = () => {
      if (refreshTimer !== null) return;
      refreshTimer = window.setTimeout(() => {
        refreshTimer = null;
        void refreshTasks();
      }, 220);
    };

    const connect = () => {
      if (disposed) return;
      const proto = location.protocol === "https:" ? "wss://" : "ws://";
      ws = new WebSocket(`${proto}${location.host}/ws/events`);
      ws.onopen = () => {
        setBridgeOnline(true);
        scheduleRefresh();
      };
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          const eventName: string = msg.event || "";
          if (eventName === "stats_tick") {
            if (typeof msg.data?.total_speed === "number") setTotalSpeed(msg.data.total_speed);
            scheduleRefresh();
          } else if (eventName.startsWith("task_")) {
            scheduleRefresh();
          } else if (eventName === "config_updated") {
            void refreshConfig();
          } else if (eventName === "browser_download_requested" && msg.data?.url) {
            setAddPrefill(msg.data as BrowserDownloadPrefill);
            setAddOpen(true);
          } else if (eventName === "clipboard_url_detected" && msg.data?.url) {
            setClipboardUrl(String(msg.data.url));
          } else if (eventName === "open_add_dialog") {
            setAddPrefill(null);
            setAddOpen(true);
          }
        } catch {
          // ignore
        }
      };
      ws.onclose = () => {
        setBridgeOnline(false);
        if (!disposed) {
          retryTimer = window.setTimeout(connect, 1800);
        }
      };
    };

    connect();
    const poll = window.setInterval(() => void refreshTasks(), 2000);
    return () => {
      disposed = true;
      window.clearInterval(poll);
      if (retryTimer) window.clearTimeout(retryTimer);
      if (refreshTimer) window.clearTimeout(refreshTimer);
      ws?.close();
    };
  }, [refreshTasks, refreshConfig]);

  // Global keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
        e.preventDefault();
        setAddPrefill(null);
        setAddOpen(true);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "i") {
        e.preventDefault();
        setDrawerOpen((open) => {
          if (open && drawerTab === "ai") return false;
          setDrawerTab("ai");
          return true;
        });
      } else if (e.key === "Delete" && !typing && selectedIds.size > 0) {
        e.preventDefault();
        void handleDelete(Array.from(selectedIds), false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [drawerTab, selectedIds]);

  // Derived counts & filtered list
  const statusCounts = useMemo<Record<StatusFilter, number>>(
    () => ({
      all: tasks.length,
      downloading: tasks.filter((t) => ACTIVE_STATUSES.has(t.status)).length,
      paused: tasks.filter((t) => t.status === "paused").length,
      queue: tasks.filter((t) => ["queued", "scheduled", "paused"].includes(t.status)).length,
      completed: tasks.filter((t) => t.status === "completed").length,
      error: tasks.filter((t) => t.status === "error").length,
    }),
    [tasks]
  );

  const categoryCounts = useMemo<Record<string, number>>(() => {
    const counts: Record<string, number> = {};
    for (const t of tasks) counts[t.category] = (counts[t.category] || 0) + 1;
    return counts;
  }, [tasks]);

  const visibleTasks = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = tasks.filter((t) => {
      if (activeCategory && t.category !== activeCategory) return false;
      if (!activeCategory && activeStatus && !matchesStatus(t, activeStatus)) return false;
      if (q && !t.filename.toLowerCase().includes(q) && !t.url.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
    const sorted = [...filtered];
    sorted.sort((a, b) => {
      if (sortKey === "name") return a.filename.localeCompare(b.filename);
      if (sortKey === "size") return b.total_size - a.total_size;
      if (sortKey === "progress") return b.progress - a.progress;
      if (sortKey === "speed") return b.speed - a.speed;
      return b.created_at - a.created_at;
    });
    return sorted;
  }, [tasks, activeStatus, activeCategory, searchQuery, sortKey]);

  const viewTitle = useMemo(() => {
    if (activeCategory) {
      const rule = config?.categories?.find((c) => c.key === activeCategory);
      return rule?.name || CATEGORY_FALLBACK_LABELS[activeCategory] || activeCategory;
    }
    return STATUS_TITLES[activeStatus || "all"];
  }, [activeCategory, activeStatus, config]);

  const inspectedTask = useMemo(
    () => tasks.find((t) => t.id === inspectedId) || null,
    [tasks, inspectedId]
  );

  // Task operations
  const handlePause = async (ids: string[]) => {
    await Promise.allSettled(ids.map((id) => api.pauseTask(id)));
    void refreshTasks();
  };

  const handleResume = async (ids: string[]) => {
    await Promise.allSettled(ids.map((id) => api.resumeTask(id)));
    void refreshTasks();
  };

  const handleRestart = async (id: string) => {
    try {
      await api.restartTask(id);
      notify("已重新开始下载");
      void refreshTasks();
    } catch (err) {
      notify((err as Error).message);
    }
  };

  const handleDelete = async (ids: string[], deleteFile: boolean) => {
    if (!ids.length) return;
    if (deleteFile && !window.confirm(`确定删除选中的 ${ids.length} 个任务及其本地文件？此操作不可撤销。`)) {
      return;
    }
    await Promise.allSettled(ids.map((id) => api.deleteTask(id, deleteFile)));
    setSelectedIds((prev) => {
      const next = new Set(prev);
      ids.forEach((id) => next.delete(id));
      return next;
    });
    if (inspectedId && ids.includes(inspectedId)) setInspectedId(null);
    notify(deleteFile ? `已删除 ${ids.length} 个任务及本地文件` : `已移除 ${ids.length} 个任务`);
    void refreshTasks();
  };

  const handleOpenFile = async (id: string) => {
    const task = tasks.find((t) => t.id === id);
    const native = getNativeApi();
    if (task?.file_path && native?.open_path) {
      const ok = await native.open_path(task.file_path);
      if (!ok) notify("无法打开文件（文件可能已被移动或删除）");
      return;
    }
    try {
      await api.openTaskFile(id);
    } catch (err) {
      notify((err as Error).message);
    }
  };

  const handleRevealFile = async (id: string) => {
    const task = tasks.find((t) => t.id === id);
    const native = getNativeApi();
    if (task && native?.reveal_path) {
      const ok = await native.reveal_path(task.file_path, task.save_dir);
      if (!ok) notify("无法定位目录");
      return;
    }
    try {
      await api.revealTaskFile(id);
    } catch (err) {
      notify((err as Error).message);
    }
  };

  const handleComputeHash = async (id: string) => {
    setInspectedId(id);
    setDrawerTab("inspector");
    setDrawerOpen(true);
    try {
      await api.computeHashes(id);
      notify("MD5 / SHA256 计算完成");
      void refreshTasks();
    } catch (err) {
      notify((err as Error).message);
    }
  };

  const handleAiRename = async (id: string) => {
    const task = tasks.find((t) => t.id === id);
    if (!task) return;
    notify("GPT 正在生成规范文件名…");
    try {
      const res = await api.aiRename({
        url: task.url,
        page_title: task.page_title,
        current_filename: task.filename,
        mime_type: task.mime_type,
        total_size: task.total_size,
      });
      const suggested = res.filename || task.filename;
      const confirmed = window.prompt("确认 AI 建议的文件名：", suggested);
      if (!confirmed || !confirmed.trim()) return;
      await api.renameTask(id, confirmed.trim(), res.category || "");
      notify(`已重命名为 ${confirmed.trim()}`);
      void refreshTasks();
    } catch (err) {
      notify((err as Error).message);
    }
  };

  const handleAiSummarize = async (id: string) => {
    const task = tasks.find((t) => t.id === id);
    if (!task) return;
    setDrawerTab("ai");
    setDrawerOpen(true);
    setAiStreaming(true);
    setAiStreamText("");
    setAiMessages((prev) => [
      ...prev,
      { id: `u-${Date.now()}`, role: "user", content: `总结已下载文件：${task.filename}` },
    ]);
    try {
      const res = await api.aiSummarize(id);
      const reply = res.ok ? res.summary || "未返回摘要" : `总结失败：${res.error || "未知错误"}`;
      setAiMessages((prev) => [
        ...prev,
        { id: `a-${Date.now()}`, role: "assistant", content: reply },
      ]);
    } catch (err) {
      setAiMessages((prev) => [
        ...prev,
        { id: `a-${Date.now()}`, role: "assistant", content: `总结失败：${(err as Error).message}` },
      ]);
    } finally {
      setAiStreaming(false);
    }
  };

  const handleSendAi = async (text: string) => {
    const history = aiMessages
      .filter((m) => m.role === "user" || m.role === "assistant")
      .slice(-24)
      .map((m) => ({ role: m.role, content: m.content }));

    setAiMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", content: text }]);
    setAiStreaming(true);
    setAiStreamText("");

    let acc = "";
    await api.streamAiChat(
      { user_text: text, history, selected_task_id: inspectedId || undefined },
      {
        onDelta: (chunk) => {
          acc += chunk;
          setAiStreamText(acc);
        },
        onDone: (reply, actions) => {
          setAiStreaming(false);
          setAiStreamText("");
          setAiMessages((prev) => [
            ...prev,
            {
              id: `a-${Date.now()}`,
              role: "assistant",
              content: reply || acc,
              actions,
            },
          ]);
          void refreshTasks();
        },
        onError: (errMsg) => {
          setAiStreaming(false);
          setAiStreamText("");
          setAiMessages((prev) => [
            ...prev,
            { id: `e-${Date.now()}`, role: "assistant", content: `操作失败：${errMsg}` },
          ]);
        },
      }
    );
  };

  const handleClearAi = async () => {
    try {
      await api.aiClearHistory();
      setAiMessages([]);
    } catch (err) {
      notify((err as Error).message);
    }
  };

  const handleCycleTheme = async () => {
    const order: Array<"light" | "dark" | "system"> = ["light", "dark", "system"];
    const next = order[(order.indexOf(themePref) + 1) % order.length];
    try {
      const updated = await api.updateConfig({ theme: next });
      setConfig(updated);
    } catch {
      setConfig((prev) => (prev ? { ...prev, theme: next } : prev));
    }
  };

  const handleChangeSpeedLimit = async (kbps: number) => {
    try {
      const updated = await api.updateConfig({ global_speed_limit_kbps: kbps });
      setConfig(updated);
      notify(kbps > 0 ? `全局限速已设为 ${kbps} KB/s` : "已取消全局限速");
    } catch (err) {
      notify((err as Error).message);
    }
  };

  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex h-screen w-screen flex-col overflow-hidden bg-transparent text-foreground">
        {/* 40px Frameless Mica TitleBar */}
        <TitleBar
          searchQuery={searchQuery}
          onOpenCommand={() => setCommandOpen(true)}
          onOpenAdd={() => {
            setAddPrefill(null);
            setAddOpen(true);
          }}
          aiOpen={drawerOpen && drawerTab === "ai"}
          onToggleAi={() => {
            if (drawerOpen && drawerTab === "ai") {
              setDrawerOpen(false);
            } else {
              setDrawerTab("ai");
              setDrawerOpen(true);
            }
          }}
          themePref={themePref}
          onCycleTheme={() => void handleCycleTheme()}
        />

        {/* Workspace: Transparent 220px Mica Sidebar + Floating Rounded Main Canvas */}
        <div className="flex min-h-0 flex-1 overflow-hidden pb-2 pr-2">
          <Sidebar
            activeStatus={activeStatus}
            activeCategory={activeCategory}
            onSelectStatus={(s) => {
              setActiveStatus(s);
              setActiveCategory(null);
            }}
            onSelectCategory={(c) => {
              setActiveCategory(c);
              setActiveStatus(null);
            }}
            statusCounts={statusCounts}
            categoryCounts={categoryCounts}
            categories={config?.categories || []}
            totalSpeed={totalSpeed}
            globalSpeedLimitKbps={config?.global_speed_limit_kbps || 0}
            onChangeSpeedLimit={(kbps) => void handleChangeSpeedLimit(kbps)}
            bridgeOnline={bridgeOnline}
            bridgePort={config?.bridge_port || 17890}
            gptConfigured={Boolean(config?.gpt_configured)}
            gptModel={config?.gpt?.model || ""}
            onOpenBatch={() => setBatchOpen(true)}
            onOpenExtension={() => setExtensionOpen(true)}
            onOpenSettings={() => setSettingsOpen(true)}
          />

          {/* Floating Elevated Main Canvas */}
          <main className="mica-canvas relative flex min-w-0 flex-1 overflow-hidden rounded-xl">
            <TaskList
              title={viewTitle}
              tasks={visibleTasks}
              categories={config?.categories || []}
              selectedIds={selectedIds}
              inspectedId={drawerOpen && drawerTab === "inspector" ? inspectedId : null}
              searchQuery={searchQuery}
              onClearSearch={() => setSearchQuery("")}
              sortKey={sortKey}
              onChangeSort={setSortKey}
              isQueueView={activeStatus === "queue" && !activeCategory}
              gptConfigured={Boolean(config?.gpt_configured)}
              onSelectRow={(id, multi) => {
                setSelectedIds((prev) => {
                  const next = multi ? new Set(prev) : new Set<string>();
                  if (multi && prev.has(id)) next.delete(id);
                  else next.add(id);
                  return next;
                });
              }}
              onClearSelection={() => setSelectedIds(new Set())}
              onOpenInspector={(id) => {
                setInspectedId(id);
                setDrawerTab("inspector");
                setDrawerOpen(true);
              }}
              onPause={(ids) => void handlePause(ids)}
              onResume={(ids) => void handleResume(ids)}
              onRestart={(id) => void handleRestart(id)}
              onDelete={(ids, delFile) => void handleDelete(ids, delFile)}
              onOpenFile={(id) => void handleOpenFile(id)}
              onRevealFile={(id) => void handleRevealFile(id)}
              onCopyUrl={async (url) => {
                await copyToClipboard(url);
                notify("已复制下载链接");
              }}
              onComputeHash={(id) => void handleComputeHash(id)}
              onAiRename={(id) => void handleAiRename(id)}
              onAiSummarize={(id) => void handleAiSummarize(id)}
              onStartQueue={async () => {
                const res = await api.startQueue();
                notify(`已启动队列，恢复 ${res.count} 个任务`);
                void refreshTasks();
              }}
              onStopQueue={async () => {
                const res = await api.stopQueue();
                notify(`已暂停 ${res.count} 个任务`);
                void refreshTasks();
              }}
              onOpenAdd={() => {
                setAddPrefill(null);
                setAddOpen(true);
              }}
            />

            <AnimatePresence>
              {drawerOpen && (
                <RightDrawer
                  open={drawerOpen}
                  tab={drawerTab}
                  onChangeTab={setDrawerTab}
                  onClose={() => setDrawerOpen(false)}
                  task={inspectedTask}
                  speedHistory={inspectedId ? speedHistories[inspectedId] || [] : []}
                  gptConfigured={Boolean(config?.gpt_configured)}
                  aiMessages={aiMessages}
                  aiStreaming={aiStreaming}
                  aiStreamText={aiStreamText}
                  onSendAi={(t) => void handleSendAi(t)}
                  onClearAi={() => void handleClearAi()}
                  onSummarizeTask={(id) => void handleAiSummarize(id)}
                  onAiRenameTask={(id) => void handleAiRename(id)}
                  onPause={(id) => void handlePause([id])}
                  onResume={(id) => void handleResume([id])}
                  onDelete={(id, delFile) => void handleDelete([id], delFile)}
                  onOpenFile={(id) => void handleOpenFile(id)}
                  onRevealFile={(id) => void handleRevealFile(id)}
                  onTaskUpdated={() => void refreshTasks()}
                  onNotify={notify}
                />
              )}
            </AnimatePresence>
          </main>
        </div>

        {/* Modals */}
        <AddDownloadModal
          open={addOpen}
          onOpenChange={setAddOpen}
          config={config}
          prefill={addPrefill}
          onCreated={() => void refreshTasks()}
          onNotify={notify}
        />
        <BatchModal
          open={batchOpen}
          onOpenChange={setBatchOpen}
          gptConfigured={Boolean(config?.gpt_configured)}
          onAdded={() => void refreshTasks()}
          onNotify={notify}
        />
        <SettingsModal
          open={settingsOpen}
          onOpenChange={setSettingsOpen}
          config={config}
          onSaved={(cfg) => {
            setConfig(cfg);
            void refreshTasks();
          }}
          onNotify={notify}
        />
        <ExtensionModal
          open={extensionOpen}
          onOpenChange={setExtensionOpen}
          config={config}
          bridgeOnline={bridgeOnline}
          onNotify={notify}
        />
        <CommandPalette
          open={commandOpen}
          onOpenChange={setCommandOpen}
          tasks={tasks}
          searchQuery={searchQuery}
          onChangeSearch={setSearchQuery}
          onSelectTask={(id) => {
            setInspectedId(id);
            setDrawerTab("inspector");
            setDrawerOpen(true);
          }}
          onOpenAddWithUrl={(url) => {
            setAddPrefill(url ? { url } : null);
            setAddOpen(true);
          }}
          onOpenBatch={() => setBatchOpen(true)}
          onOpenSettings={() => setSettingsOpen(true)}
          onOpenExtension={() => setExtensionOpen(true)}
          onToggleAi={() => {
            setDrawerTab("ai");
            setDrawerOpen(true);
          }}
          onPauseAll={async () => {
            const res = await api.pauseAll();
            notify(`已暂停 ${res.count} 个任务`);
            void refreshTasks();
          }}
          onResumeAll={async () => {
            const res = await api.resumeAll();
            notify(`已恢复 ${res.count} 个任务`);
            void refreshTasks();
          }}
        />

        {/* Restrained Floating Clipboard Toast */}
        <ClipboardToast
          url={clipboardUrl}
          onDownload={(u) => {
            setClipboardUrl(null);
            setAddPrefill({ url: u });
            setAddOpen(true);
          }}
          onDismiss={() => setClipboardUrl(null)}
        />

        {/* Subtle Status Toast */}
        <AnimatePresence>
          {toastMsg && (
            <motion.div
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: 6 }}
              transition={{ duration: 0.16 }}
              className="pointer-events-none fixed bottom-5 left-1/2 z-50 -translate-x-1/2 rounded-lg bg-zinc-900/92 px-3.5 py-1.5 text-[12px] font-medium text-zinc-50 shadow-lg backdrop-blur-md dark:bg-zinc-100/95 dark:text-zinc-900"
            >
              {toastMsg}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </TooltipProvider>
  );
}
