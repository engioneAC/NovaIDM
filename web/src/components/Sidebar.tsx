import React, { useState } from "react";
import {
  AlertCircle,
  AppWindow,
  ArrowDownToLine,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  FileArchive,
  FileText,
  Film,
  Folder,
  Gauge,
  Globe,
  Image,
  Layers,
  Music,
  PauseCircle,
  Puzzle,
  Settings,
  Tag,
  type LucideIcon,
} from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/primitives";
import type { CategoryRule, StatusFilter } from "@/types";
import { cn, formatSpeed } from "@/lib/utils";

interface SidebarProps {
  activeStatus: StatusFilter | null;
  activeCategory: string | null;
  onSelectStatus: (status: StatusFilter) => void;
  onSelectCategory: (category: string) => void;
  statusCounts: Record<StatusFilter, number>;
  categoryCounts: Record<string, number>;
  categories: CategoryRule[];
  totalSpeed: number;
  globalSpeedLimitKbps: number;
  onChangeSpeedLimit: (kbps: number) => void;
  bridgeOnline: boolean;
  bridgePort: number;
  gptConfigured: boolean;
  gptModel: string;
  onOpenBatch: () => void;
  onOpenExtension: () => void;
  onOpenSettings: () => void;
}

const STATUS_ITEMS: Array<{
  key: StatusFilter;
  label: string;
  icon: LucideIcon;
}> = [
  { key: "all", label: "全部任务", icon: Layers },
  { key: "downloading", label: "下载中", icon: ArrowDownToLine },
  { key: "paused", label: "已暂停", icon: PauseCircle },
  { key: "queue", label: "队列与计划", icon: Clock },
  { key: "completed", label: "已完成", icon: CheckCircle2 },
  { key: "error", label: "失败", icon: AlertCircle },
];

export function getCategoryIcon(key: string) {
  switch (key) {
    case "Video":
      return Film;
    case "Music":
      return Music;
    case "Documents":
      return FileText;
    case "Compressed":
      return FileArchive;
    case "Programs":
      return AppWindow;
    case "Images":
      return Image;
    case "General":
      return Folder;
    default:
      return Tag;
  }
}

const SPEED_PRESETS = [
  { label: "不限速", value: 0 },
  { label: "256 KB/s", value: 256 },
  { label: "512 KB/s", value: 512 },
  { label: "1 MB/s", value: 1024 },
  { label: "2 MB/s", value: 2048 },
  { label: "5 MB/s", value: 5120 },
  { label: "10 MB/s", value: 10240 },
];

export function Sidebar({
  activeStatus,
  activeCategory,
  onSelectStatus,
  onSelectCategory,
  statusCounts,
  categoryCounts,
  categories,
  totalSpeed,
  globalSpeedLimitKbps,
  onChangeSpeedLimit,
  bridgeOnline,
  bridgePort,
  gptConfigured,
  gptModel,
  onOpenBatch,
  onOpenExtension,
  onOpenSettings,
}: SidebarProps) {
  const [catsExpanded, setCatsExpanded] = useState(true);
  const [limitOpen, setLimitOpen] = useState(false);

  return (
    <aside className="flex w-[220px] shrink-0 select-none flex-col bg-transparent px-2.5 pb-2.5 pt-1">
      {/* Top: Primary Status Navigation */}
      <nav aria-label="任务视图" className="space-y-0.5">
        {STATUS_ITEMS.map(({ key, label, icon: Icon }) => {
          const active = activeStatus === key && !activeCategory;
          const count = statusCounts[key] ?? 0;
          return (
            <button
              key={key}
              type="button"
              onClick={() => onSelectStatus(key)}
              className={cn(
                "group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[7px] text-[13px] transition-colors",
                active
                  ? "bg-black/[0.065] font-medium text-foreground dark:bg-white/[0.09]"
                  : "text-zinc-600 hover:bg-black/[0.04] hover:text-foreground dark:text-zinc-400 dark:hover:bg-white/[0.055] dark:hover:text-zinc-100"
              )}
            >
              <Icon
                className={cn(
                  "h-4 w-4 shrink-0 transition-colors",
                  active
                    ? "text-foreground"
                    : "text-zinc-500 group-hover:text-zinc-700 dark:text-zinc-400 dark:group-hover:text-zinc-200"
                )}
                strokeWidth={1.6}
              />
              <span className="flex-1 truncate text-left">{label}</span>
              <span
                className={cn(
                  "tabular-nums text-[11.5px]",
                  active ? "text-foreground/75" : "text-muted-foreground/70"
                )}
              >
                {count}
              </span>
            </button>
          );
        })}
      </nav>

      {/* Middle: Collapsible File Categories */}
      <div className="mt-4 flex min-h-0 flex-1 flex-col">
        <button
          type="button"
          onClick={() => setCatsExpanded((v) => !v)}
          className="mb-1 flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold tracking-wider text-muted-foreground/80 transition-colors hover:text-foreground"
        >
          {catsExpanded ? (
            <ChevronDown className="h-3 w-3" strokeWidth={1.8} />
          ) : (
            <ChevronRight className="h-3 w-3" strokeWidth={1.8} />
          )}
          <span>文件分类</span>
        </button>

        {catsExpanded && (
          <div className="space-y-0.5 overflow-y-auto pr-0.5">
            {categories.map((rule) => {
              const Icon = getCategoryIcon(rule.key);
              const active = activeCategory === rule.key;
              const count = categoryCounts[rule.key] ?? 0;
              return (
                <button
                  key={rule.key}
                  type="button"
                  onClick={() => onSelectCategory(rule.key)}
                  className={cn(
                    "group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[6px] text-[12.5px] transition-colors",
                    active
                      ? "bg-black/[0.065] font-medium text-foreground dark:bg-white/[0.09]"
                      : "text-zinc-600 hover:bg-black/[0.04] hover:text-foreground dark:text-zinc-400 dark:hover:bg-white/[0.055] dark:hover:text-zinc-100"
                  )}
                >
                  <Icon
                    className={cn(
                      "h-3.5 w-3.5 shrink-0",
                      active ? "text-foreground" : "text-zinc-500 dark:text-zinc-400"
                    )}
                    strokeWidth={1.55}
                  />
                  <span className="flex-1 truncate text-left">{rule.name}</span>
                  {count > 0 && (
                    <span className="tabular-nums text-[11px] text-muted-foreground/75">{count}</span>
                  )}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Bottom: Utilities */}
      <div className="mt-2 space-y-0.5 border-t border-black/[0.06] pt-2 dark:border-white/[0.07]">
        <button
          type="button"
          onClick={onOpenBatch}
          className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[6px] text-[12.5px] text-zinc-600 transition-colors hover:bg-black/[0.04] hover:text-foreground dark:text-zinc-400 dark:hover:bg-white/[0.06] dark:hover:text-zinc-100"
        >
          <Globe className="h-3.5 w-3.5 shrink-0" strokeWidth={1.55} />
          <span>批量导入与抓取</span>
        </button>
        <button
          type="button"
          onClick={onOpenExtension}
          className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[6px] text-[12.5px] text-zinc-600 transition-colors hover:bg-black/[0.04] hover:text-foreground dark:text-zinc-400 dark:hover:bg-white/[0.06] dark:hover:text-zinc-100"
        >
          <Puzzle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.55} />
          <span>浏览器扩展</span>
        </button>
        <button
          type="button"
          onClick={onOpenSettings}
          className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[6px] text-[12.5px] text-zinc-600 transition-colors hover:bg-black/[0.04] hover:text-foreground dark:text-zinc-400 dark:hover:bg-white/[0.06] dark:hover:text-zinc-100"
        >
          <Settings className="h-3.5 w-3.5 shrink-0" strokeWidth={1.55} />
          <span>偏好设置</span>
        </button>
      </div>

      {/* Footer: Compact live speed + limit popover + bridge health dot */}
      <div className="mt-2 flex items-center justify-between rounded-lg bg-black/[0.035] px-2.5 py-2 dark:bg-white/[0.045]">
        <Popover open={limitOpen} onOpenChange={setLimitOpen}>
          <PopoverTrigger asChild>
            <button
              type="button"
              title="点击调整全局限速"
              className="flex items-center gap-1.5 text-left transition-opacity hover:opacity-80"
            >
              <Gauge
                className={cn(
                  "h-3.5 w-3.5 shrink-0",
                  globalSpeedLimitKbps > 0 ? "text-amber-500" : "text-muted-foreground"
                )}
                strokeWidth={1.6}
              />
              <div className="leading-tight">
                <div className="tabular-nums text-[12px] font-medium text-foreground">
                  {formatSpeed(totalSpeed)}
                </div>
                <div className="tabular-nums text-[10.5px] text-muted-foreground">
                  {globalSpeedLimitKbps > 0 ? `限速 ${globalSpeedLimitKbps} KB/s` : "不限速"}
                </div>
              </div>
            </button>
          </PopoverTrigger>
          <PopoverContent align="start" side="top" className="w-44 p-1.5">
            <div className="px-2 py-1 text-[11px] font-semibold text-muted-foreground">
              全局下载限速
            </div>
            <div className="space-y-0.5">
              {SPEED_PRESETS.map((preset) => (
                <button
                  key={preset.value}
                  type="button"
                  onClick={() => {
                    onChangeSpeedLimit(preset.value);
                    setLimitOpen(false);
                  }}
                  className={cn(
                    "flex w-full items-center justify-between rounded-md px-2 py-1.5 text-[12px] transition-colors",
                    globalSpeedLimitKbps === preset.value
                      ? "bg-black/[0.06] font-medium text-foreground dark:bg-white/[0.1]"
                      : "text-muted-foreground hover:bg-black/[0.04] hover:text-foreground dark:hover:bg-white/[0.06]"
                  )}
                >
                  <span>{preset.label}</span>
                  {globalSpeedLimitKbps === preset.value && (
                    <span className="h-1.5 w-1.5 rounded-full bg-blue-500" />
                  )}
                </button>
              ))}
            </div>
          </PopoverContent>
        </Popover>

        <button
          type="button"
          onClick={onOpenExtension}
          title={
            bridgeOnline
              ? `桥接在线 · 127.0.0.1:${bridgePort}${gptConfigured ? ` · ${gptModel}` : ""}`
              : "桥接连接中断"
          }
          className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-black/[0.05] dark:hover:bg-white/[0.07]"
        >
          <span
            className={cn(
              "h-2 w-2 rounded-full",
              bridgeOnline
                ? "bg-emerald-500 shadow-[0_0_8px_rgba(16,185,129,0.65)]"
                : "bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.65)]"
            )}
          />
          <span className="hidden xl:inline">{bridgeOnline ? "在线" : "离线"}</span>
        </button>
      </div>
    </aside>
  );
}
