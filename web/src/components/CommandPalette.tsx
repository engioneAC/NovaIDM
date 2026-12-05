import React, { useEffect, useMemo, useState } from "react";
import {
  ArrowDownToLine,
  Globe,
  Pause,
  Play,
  Plus,
  Puzzle,
  Search,
  Settings,
  Sparkles,
} from "lucide-react";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/primitives";
import type { DownloadTask } from "@/types";
import { STATUS_LABELS, formatSizeOrUnknown, isHttpUrl } from "@/lib/utils";

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  tasks: DownloadTask[];
  searchQuery: string;
  onChangeSearch: (q: string) => void;
  onSelectTask: (id: string) => void;
  onOpenAddWithUrl: (url?: string) => void;
  onOpenBatch: () => void;
  onOpenSettings: () => void;
  onOpenExtension: () => void;
  onToggleAi: () => void;
  onPauseAll: () => void;
  onResumeAll: () => void;
}

export function CommandPalette({
  open,
  onOpenChange,
  tasks,
  searchQuery,
  onChangeSearch,
  onSelectTask,
  onOpenAddWithUrl,
  onOpenBatch,
  onOpenSettings,
  onOpenExtension,
  onToggleAi,
  onPauseAll,
  onResumeAll,
}: CommandPaletteProps) {
  const [query, setQuery] = useState(searchQuery);

  useEffect(() => {
    if (open) setQuery(searchQuery);
  }, [open, searchQuery]);

  const trimmed = query.trim();
  const urlDetected = isHttpUrl(trimmed);

  const matchedTasks = useMemo(() => {
    if (!trimmed) return tasks.slice(0, 6);
    const needle = trimmed.toLowerCase();
    return tasks
      .filter(
        (t) =>
          t.filename.toLowerCase().includes(needle) || t.url.toLowerCase().includes(needle)
      )
      .slice(0, 8);
  }, [tasks, trimmed]);

  const close = () => onOpenChange(false);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent hideClose className="top-[22%] max-w-[540px] translate-y-0 p-0 overflow-hidden">
        <DialogTitle className="sr-only">快捷搜索与命令</DialogTitle>
        <div className="flex items-center gap-2.5 border-b border-black/[0.07] px-3.5 py-2.5 dark:border-white/[0.08]">
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" strokeWidth={1.6} />
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              if (!isHttpUrl(e.target.value)) onChangeSearch(e.target.value);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && urlDetected) {
                e.preventDefault();
                close();
                onOpenAddWithUrl(trimmed);
              } else if (e.key === "Enter" && matchedTasks.length > 0 && trimmed) {
                e.preventDefault();
                close();
                onSelectTask(matchedTasks[0].id);
              }
            }}
            placeholder="搜索文件名、链接，或直接粘贴 URL 回车新建下载…"
            className="flex-1 bg-transparent text-[13.5px] text-foreground placeholder:text-muted-foreground/70 focus:outline-none"
          />
          <kbd className="rounded border border-black/[0.08] px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground dark:border-white/[0.1]">
            ESC
          </kbd>
        </div>

        <div className="max-h-[360px] overflow-y-auto p-2">
          {urlDetected && (
            <button
              type="button"
              onClick={() => {
                close();
                onOpenAddWithUrl(trimmed);
              }}
              className="mb-2 flex w-full items-center gap-2.5 rounded-lg bg-blue-500/10 px-3 py-2.5 text-left text-[13px] font-medium text-blue-700 transition-colors hover:bg-blue-500/15 dark:text-blue-300"
            >
              <ArrowDownToLine className="h-4 w-4 shrink-0" strokeWidth={1.7} />
              <span className="flex-1 truncate">立即下载：{trimmed}</span>
              <span className="text-[11px] opacity-75">Enter</span>
            </button>
          )}

          {/* Quick Actions */}
          <div className="px-2 py-1 text-[11px] font-semibold text-muted-foreground">快捷操作</div>
          <div className="grid grid-cols-2 gap-1">
            {[
              { label: "新建下载", icon: Plus, run: () => onOpenAddWithUrl() },
              { label: "批量导入与抓取", icon: Globe, run: onOpenBatch },
              { label: "打开 AI 助手", icon: Sparkles, run: onToggleAi },
              { label: "偏好设置", icon: Settings, run: onOpenSettings },
              { label: "全部暂停", icon: Pause, run: onPauseAll },
              { label: "恢复全部", icon: Play, run: onResumeAll },
              { label: "浏览器扩展指南", icon: Puzzle, run: onOpenExtension },
            ].map(({ label, icon: Icon, run }) => (
              <button
                key={label}
                type="button"
                onClick={() => {
                  close();
                  run();
                }}
                className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-[12.5px] text-foreground transition-colors hover:bg-black/[0.05] dark:hover:bg-white/[0.07]"
              >
                <Icon className="h-3.5 w-3.5 text-muted-foreground" strokeWidth={1.6} />
                <span>{label}</span>
              </button>
            ))}
          </div>

          {/* Matching Tasks */}
          {matchedTasks.length > 0 && (
            <div className="mt-2.5">
              <div className="px-2 py-1 text-[11px] font-semibold text-muted-foreground">
                {trimmed ? "匹配的任务" : "最近任务"}
              </div>
              <div className="space-y-0.5">
                {matchedTasks.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => {
                      close();
                      onSelectTask(t.id);
                    }}
                    className="flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] transition-colors hover:bg-black/[0.05] dark:hover:bg-white/[0.07]"
                  >
                    <span className="truncate font-medium text-foreground">{t.filename}</span>
                    <span className="shrink-0 text-[11px] text-muted-foreground tabular-nums">
                      {STATUS_LABELS[t.status]} · {formatSizeOrUnknown(t.total_size)}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
