import React from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowDownUp,
  Check,
  Copy,
  ExternalLink,
  FileSearch,
  FolderOpen,
  Hash,
  Info,
  Pause,
  Play,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import {
  Button,
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/primitives";
import { getCategoryIcon } from "@/components/Sidebar";
import type { CategoryRule, DownloadTask, SortKey } from "@/types";
import {
  ACTIVE_STATUSES,
  CATEGORY_FALLBACK_LABELS,
  STATUS_LABELS,
  cn,
  elideMiddle,
  formatBytes,
  formatEta,
  formatRelativeTime,
  formatSizeOrUnknown,
  formatSpeed,
} from "@/lib/utils";

interface TaskListProps {
  title: string;
  tasks: DownloadTask[];
  categories: CategoryRule[];
  selectedIds: Set<string>;
  inspectedId: string | null;
  searchQuery: string;
  onClearSearch: () => void;
  sortKey: SortKey;
  onChangeSort: (key: SortKey) => void;
  isQueueView: boolean;
  gptConfigured: boolean;
  onSelectRow: (taskId: string, multi: boolean) => void;
  onClearSelection: () => void;
  onOpenInspector: (taskId: string) => void;
  onPause: (ids: string[]) => void;
  onResume: (ids: string[]) => void;
  onRestart: (id: string) => void;
  onDelete: (ids: string[], deleteFile: boolean) => void;
  onOpenFile: (id: string) => void;
  onRevealFile: (id: string) => void;
  onCopyUrl: (url: string) => void;
  onComputeHash: (id: string) => void;
  onAiRename: (id: string) => void;
  onAiSummarize: (id: string) => void;
  onStartQueue: () => void;
  onStopQueue: () => void;
  onOpenAdd: () => void;
}

const SORT_OPTIONS: Array<{ key: SortKey; label: string }> = [
  { key: "newest", label: "最新添加" },
  { key: "name", label: "按文件名" },
  { key: "size", label: "按文件大小" },
  { key: "progress", label: "按进度" },
  { key: "speed", label: "按速度" },
];

function statusDotClass(status: DownloadTask["status"]): string {
  switch (status) {
    case "downloading":
    case "probing":
      return "bg-blue-500";
    case "merging":
      return "bg-violet-500";
    case "completed":
      return "bg-emerald-500";
    case "error":
      return "bg-red-500";
    case "scheduled":
      return "bg-amber-500";
    case "queued":
      return "bg-sky-500";
    default:
      return "bg-zinc-400";
  }
}

export function TaskList({
  title,
  tasks,
  categories,
  selectedIds,
  inspectedId,
  searchQuery,
  onClearSearch,
  sortKey,
  onChangeSort,
  isQueueView,
  gptConfigured,
  onSelectRow,
  onClearSelection,
  onOpenInspector,
  onPause,
  onResume,
  onRestart,
  onDelete,
  onOpenFile,
  onRevealFile,
  onCopyUrl,
  onComputeHash,
  onAiRename,
  onAiSummarize,
  onStartQueue,
  onStopQueue,
  onOpenAdd,
}: TaskListProps) {
  const categoryNameMap = React.useMemo(() => {
    const map: Record<string, string> = { ...CATEGORY_FALLBACK_LABELS };
    for (const rule of categories) map[rule.key] = rule.name;
    return map;
  }, [categories]);

  const selectedArray = React.useMemo(() => Array.from(selectedIds), [selectedIds]);
  const selectedTasks = React.useMemo(
    () => tasks.filter((t) => selectedIds.has(t.id)),
    [tasks, selectedIds]
  );
  const canResumeSelected = selectedTasks.some((t) =>
    ["paused", "error", "scheduled", "queued"].includes(t.status)
  );
  const canPauseSelected = selectedTasks.some(
    (t) => ACTIVE_STATUSES.has(t.status) || t.status === "queued" || t.status === "scheduled"
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Minimal View Header */}
      <div className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-black/[0.055] px-5 dark:border-white/[0.06]">
        <div className="flex min-w-0 items-center gap-2.5">
          <h1 className="truncate text-[15px] font-semibold tracking-tight text-foreground">
            {title}
          </h1>
          <span className="tabular-nums rounded-md bg-black/[0.045] px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground dark:bg-white/[0.07]">
            {tasks.length}
          </span>
          {searchQuery && (
            <button
              type="button"
              onClick={onClearSearch}
              className="inline-flex items-center gap-1 rounded-md bg-blue-500/10 px-2 py-0.5 text-[11.5px] font-medium text-blue-600 hover:bg-blue-500/15 dark:text-blue-400"
            >
              <span>“{searchQuery}”</span>
              <X className="h-3 w-3" strokeWidth={1.8} />
            </button>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {/* Contextual multi-select batch toolbar */}
          <AnimatePresence>
            {selectedIds.size > 0 && (
              <motion.div
                initial={{ opacity: 0, x: 8 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: 8 }}
                transition={{ duration: 0.15 }}
                className="mr-1 flex items-center gap-1 rounded-lg border border-black/[0.07] bg-black/[0.03] px-1.5 py-1 dark:border-white/[0.09] dark:bg-white/[0.05]"
              >
                <span className="tabular-nums px-1.5 text-[11.5px] font-medium text-muted-foreground">
                  已选 {selectedIds.size}
                </span>
                {canResumeSelected && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[11.5px]"
                    onClick={() => onResume(selectedArray)}
                  >
                    <Play className="h-3 w-3" strokeWidth={1.7} />
                    继续
                  </Button>
                )}
                {canPauseSelected && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[11.5px]"
                    onClick={() => onPause(selectedArray)}
                  >
                    <Pause className="h-3 w-3" strokeWidth={1.7} />
                    暂停
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-[11.5px] text-red-600 hover:bg-red-500/10 hover:text-red-600 dark:text-red-400"
                  onClick={() => onDelete(selectedArray, false)}
                >
                  <Trash2 className="h-3 w-3" strokeWidth={1.7} />
                  移除
                </Button>
                <button
                  type="button"
                  onClick={onClearSelection}
                  className="inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground hover:bg-black/[0.06] dark:hover:bg-white/[0.08]"
                  aria-label="取消选择"
                >
                  <X className="h-3 w-3" strokeWidth={1.7} />
                </button>
              </motion.div>
            )}
          </AnimatePresence>

          {isQueueView && (
            <>
              <Button variant="secondary" size="sm" onClick={onStartQueue}>
                <Play className="h-3 w-3" strokeWidth={1.7} />
                启动队列
              </Button>
              <Button variant="ghost" size="sm" onClick={onStopQueue}>
                <Pause className="h-3 w-3" strokeWidth={1.7} />
                停止队列
              </Button>
            </>
          )}

          {/* Sort dropdown */}
          <Popover>
            <PopoverTrigger asChild>
              <Button variant="ghost" size="sm" className="h-7 gap-1.5 text-[12px] text-muted-foreground">
                <ArrowDownUp className="h-3.5 w-3.5" strokeWidth={1.5} />
                <span>{SORT_OPTIONS.find((o) => o.key === sortKey)?.label}</span>
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-36 p-1">
              {SORT_OPTIONS.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => onChangeSort(opt.key)}
                  className={cn(
                    "flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-[12px] transition-colors",
                    sortKey === opt.key
                      ? "bg-black/[0.06] font-medium text-foreground dark:bg-white/[0.1]"
                      : "text-muted-foreground hover:bg-black/[0.04] hover:text-foreground dark:hover:bg-white/[0.06]"
                  )}
                >
                  <span>{opt.label}</span>
                  {sortKey === opt.key && <Check className="h-3 w-3" strokeWidth={2} />}
                </button>
              ))}
            </PopoverContent>
          </Popover>
        </div>
      </div>

      {/* Task Rows / Empty State */}
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 py-2">
        {tasks.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center px-6 text-center">
            <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl border border-black/[0.06] bg-black/[0.03] text-muted-foreground dark:border-white/[0.08] dark:bg-white/[0.04]">
              <FileSearch className="h-5 w-5" strokeWidth={1.5} />
            </div>
            <p className="text-[14px] font-medium text-foreground">
              {searchQuery ? "没有匹配的任务" : "暂无下载任务"}
            </p>
            <p className="mt-1 max-w-xs text-[12.5px] text-muted-foreground">
              {searchQuery
                ? "尝试更换搜索关键词，或清除当前筛选条件。"
                : "粘贴链接、按下 Ctrl+K 或通过浏览器扩展自动接管高速分片下载。"}
            </p>
            <div className="mt-4 flex items-center gap-2">
              {searchQuery ? (
                <Button variant="secondary" size="sm" onClick={onClearSearch}>
                  清除筛选
                </Button>
              ) : (
                <Button variant="primary" size="sm" onClick={onOpenAdd}>
                  <Plus className="h-3.5 w-3.5" strokeWidth={2} />
                  新建下载
                </Button>
              )}
            </div>
          </div>
        ) : (
          <div className="space-y-0.5">
            <AnimatePresence initial={false}>
              {tasks.map((task) => {
                const Icon = getCategoryIcon(task.category);
                const isSelected = selectedIds.has(task.id);
                const isInspected = inspectedId === task.id;
                const isActive = ACTIVE_STATUSES.has(task.status);
                const isComplete = task.status === "completed";
                const canPause = isActive || task.status === "queued" || task.status === "scheduled";
                const pct = Math.max(0, Math.min(100, Number(task.progress) || 0));

                return (
                  <ContextMenu key={task.id}>
                    <ContextMenuTrigger asChild>
                      <motion.div
                        layout="position"
                        initial={{ opacity: 0, y: 4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, height: 0, marginBottom: 0 }}
                        transition={{ duration: 0.18, ease: "easeOut" }}
                        onClick={(e) => {
                          if (e.ctrlKey || e.metaKey || e.shiftKey) {
                            onSelectRow(task.id, true);
                          } else {
                            onSelectRow(task.id, false);
                            onOpenInspector(task.id);
                          }
                        }}
                        onDoubleClick={() => {
                          if (isComplete) onOpenFile(task.id);
                          else onOpenInspector(task.id);
                        }}
                        className={cn(
                          "group relative flex h-[62px] cursor-pointer items-center gap-3 rounded-lg px-3 transition-colors duration-150",
                          isSelected || isInspected
                            ? "bg-blue-500/[0.075] ring-1 ring-inset ring-blue-500/20 dark:bg-blue-400/[0.1] dark:ring-blue-400/25"
                            : "hover:bg-black/[0.035] dark:hover:bg-white/[0.045]"
                        )}
                      >
                        {/* File type icon (36x36) */}
                        <div className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-black/[0.055] bg-black/[0.03] text-zinc-600 dark:border-white/[0.07] dark:bg-white/[0.05] dark:text-zinc-300">
                          <Icon className="h-[18px] w-[18px]" strokeWidth={1.5} />
                          {isActive && (
                            <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-blue-500 dark:border-zinc-900" />
                          )}
                        </div>

                        {/* Two-line title & metadata */}
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span
                              title={`${task.filename}\n${task.url}`}
                              className="truncate text-[13.5px] font-medium text-foreground"
                            >
                              {elideMiddle(task.filename, 64)}
                            </span>
                            {task.audio_url && (
                              <span className="shrink-0 rounded bg-black/[0.05] px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground dark:bg-white/[0.08]">
                                {task.quality_label || "DASH"}
                              </span>
                            )}
                            {task.is_hls && (
                              <span className="shrink-0 rounded bg-black/[0.05] px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground dark:bg-white/[0.08]">
                                HLS
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 flex items-center gap-1.5 truncate text-[12px] text-muted-foreground tabular-nums">
                            {task.status === "error" && task.error_message ? (
                              <span className="truncate text-red-600 dark:text-red-400">
                                {task.error_message}
                              </span>
                            ) : (
                              <>
                                <span>
                                  {isComplete
                                    ? formatSizeOrUnknown(task.total_size || task.downloaded_size)
                                    : `${formatBytes(task.downloaded_size)} / ${formatSizeOrUnknown(
                                        task.total_size
                                      )}`}
                                </span>
                                <span className="opacity-45">·</span>
                                <span>{categoryNameMap[task.category] || task.category}</span>
                                <span className="opacity-45">·</span>
                                <span>{task.threads} 线程</span>
                                {task.created_at > 0 && (
                                  <>
                                    <span className="opacity-45">·</span>
                                    <span>{formatRelativeTime(task.created_at)}</span>
                                  </>
                                )}
                              </>
                            )}
                          </div>
                        </div>

                        {/* Progress + tabular telemetry */}
                        <div className="flex w-[200px] shrink-0 flex-col gap-1.5 sm:w-[220px]">
                          <div className="flex items-center justify-between gap-2 text-[11.5px] tabular-nums">
                            {task.status === "downloading" ? (
                              <span className="truncate font-medium text-blue-600 dark:text-blue-400">
                                {formatSpeed(task.speed)}
                                {task.eta_seconds > 0 && (
                                  <span className="ml-1.5 font-normal text-muted-foreground">
                                    剩余 {formatEta(task.eta_seconds)}
                                  </span>
                                )}
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                                <span className={cn("h-1.5 w-1.5 rounded-full", statusDotClass(task.status))} />
                                <span>
                                  {STATUS_LABELS[task.status] || task.status}
                                  {task.status === "scheduled" && task.schedule_at
                                    ? ` · ${task.schedule_at.slice(-5)}`
                                    : ""}
                                </span>
                              </span>
                            )}
                            <span className="shrink-0 font-medium text-muted-foreground">
                              {pct >= 100 || pct === 0 ? `${pct.toFixed(0)}%` : `${pct.toFixed(1)}%`}
                            </span>
                          </div>

                          <div className="relative h-1 w-full overflow-hidden rounded-full bg-black/[0.075] dark:bg-white/[0.09]">
                            <div
                              style={{ width: `${pct}%` }}
                              className={cn(
                                "relative h-full rounded-full transition-[width] duration-300 ease-out",
                                task.status === "error"
                                  ? "bg-red-500"
                                  : isComplete
                                  ? "bg-emerald-500"
                                  : task.status === "paused"
                                  ? "bg-zinc-400 dark:bg-zinc-500"
                                  : "progress-shimmer bg-blue-500"
                              )}
                            />
                          </div>
                        </div>

                        {/* Hover Quick Actions */}
                        <div
                          onClick={(e) => e.stopPropagation()}
                          className="flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity duration-150 group-hover:opacity-100 focus-within:opacity-100"
                        >
                          {!isComplete && (
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  onClick={() => (canPause ? onPause([task.id]) : onResume([task.id]))}
                                  aria-label={canPause ? "暂停" : "继续"}
                                >
                                  {canPause ? (
                                    <Pause className="h-3.5 w-3.5" strokeWidth={1.6} />
                                  ) : (
                                    <Play className="h-3.5 w-3.5" strokeWidth={1.6} />
                                  )}
                                </Button>
                              </TooltipTrigger>
                              <TooltipContent>{canPause ? "暂停" : "继续"}</TooltipContent>
                            </Tooltip>
                          )}

                          {isComplete ? (
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  onClick={() => onOpenFile(task.id)}
                                  aria-label="打开文件"
                                >
                                  <ExternalLink className="h-3.5 w-3.5" strokeWidth={1.6} />
                                </Button>
                              </TooltipTrigger>
                              <TooltipContent>打开文件</TooltipContent>
                            </Tooltip>
                          ) : null}

                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon"
                                onClick={() => onRevealFile(task.id)}
                                aria-label="打开所在文件夹"
                              >
                                <FolderOpen className="h-3.5 w-3.5" strokeWidth={1.6} />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>打开所在目录</TooltipContent>
                          </Tooltip>

                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon"
                                onClick={() => onOpenInspector(task.id)}
                                aria-label="传输详情"
                              >
                                <Info className="h-3.5 w-3.5" strokeWidth={1.6} />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>传输详情</TooltipContent>
                          </Tooltip>

                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon"
                                onClick={() => onDelete([task.id], false)}
                                aria-label="删除任务"
                                className="hover:bg-red-500/10 hover:text-red-600 dark:hover:text-red-400"
                              >
                                <Trash2 className="h-3.5 w-3.5" strokeWidth={1.6} />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>移除任务</TooltipContent>
                          </Tooltip>
                        </div>
                      </motion.div>
                    </ContextMenuTrigger>

                    <ContextMenuContent>
                      {!isComplete && !isActive && (
                        <ContextMenuItem onSelect={() => onResume([task.id])}>
                          <Play className="h-3.5 w-3.5" strokeWidth={1.5} />
                          继续下载
                        </ContextMenuItem>
                      )}
                      {canPause && (
                        <ContextMenuItem onSelect={() => onPause([task.id])}>
                          <Pause className="h-3.5 w-3.5" strokeWidth={1.5} />
                          暂停下载
                        </ContextMenuItem>
                      )}
                      <ContextMenuItem onSelect={() => onOpenInspector(task.id)}>
                        <Info className="h-3.5 w-3.5" strokeWidth={1.5} />
                        查看分片与速度详情
                      </ContextMenuItem>
                      {!isActive && (
                        <ContextMenuItem onSelect={() => onRestart(task.id)}>
                          <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.5} />
                          重新下载
                        </ContextMenuItem>
                      )}
                      <ContextMenuSeparator />
                      {isComplete && (
                        <ContextMenuItem onSelect={() => onOpenFile(task.id)}>
                          <ExternalLink className="h-3.5 w-3.5" strokeWidth={1.5} />
                          打开文件
                        </ContextMenuItem>
                      )}
                      <ContextMenuItem onSelect={() => onRevealFile(task.id)}>
                        <FolderOpen className="h-3.5 w-3.5" strokeWidth={1.5} />
                        在资源管理器中定位
                      </ContextMenuItem>
                      <ContextMenuItem onSelect={() => onCopyUrl(task.url)}>
                        <Copy className="h-3.5 w-3.5" strokeWidth={1.5} />
                        复制下载链接
                      </ContextMenuItem>
                      {isComplete && (
                        <ContextMenuItem onSelect={() => onComputeHash(task.id)}>
                          <Hash className="h-3.5 w-3.5" strokeWidth={1.5} />
                          计算 MD5 / SHA256
                        </ContextMenuItem>
                      )}
                      <ContextMenuSeparator />
                      <ContextMenuItem
                        disabled={!gptConfigured || isActive || task.status === "queued"}
                        onSelect={() => onAiRename(task.id)}
                      >
                        <Sparkles className="h-3.5 w-3.5" strokeWidth={1.5} />
                        AI 智能重命名
                      </ContextMenuItem>
                      <ContextMenuItem
                        disabled={!gptConfigured || !isComplete}
                        onSelect={() => onAiSummarize(task.id)}
                      >
                        <Sparkles className="h-3.5 w-3.5" strokeWidth={1.5} />
                        AI 总结文件内容
                      </ContextMenuItem>
                      <ContextMenuSeparator />
                      <ContextMenuItem onSelect={() => onDelete([task.id], false)}>
                        <Trash2 className="h-3.5 w-3.5" strokeWidth={1.5} />
                        移除任务（保留文件）
                      </ContextMenuItem>
                      <ContextMenuItem danger onSelect={() => onDelete([task.id], true)}>
                        <Trash2 className="h-3.5 w-3.5" strokeWidth={1.5} />
                        删除任务及本地文件
                      </ContextMenuItem>
                    </ContextMenuContent>
                  </ContextMenu>
                );
              })}
            </AnimatePresence>
          </div>
        )}
      </div>
    </div>
  );
}
