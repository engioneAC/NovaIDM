import React, { useEffect, useState } from "react";
import {
  Copy,
  Minus,
  Monitor,
  Moon,
  Plus,
  Search,
  Sparkles,
  Square,
  Sun,
  X,
} from "lucide-react";
import { Button, Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/primitives";
import { getNativeApi, isDesktopShell } from "@/lib/native";
import { cn } from "@/lib/utils";

interface TitleBarProps {
  searchQuery: string;
  onOpenCommand: () => void;
  onOpenAdd: () => void;
  aiOpen: boolean;
  onToggleAi: () => void;
  themePref: "light" | "dark" | "system";
  onCycleTheme: () => void;
}

export function TitleBar({
  searchQuery,
  onOpenCommand,
  onOpenAdd,
  aiOpen,
  onToggleAi,
  themePref,
  onCycleTheme,
}: TitleBarProps) {
  const desktop = isDesktopShell();
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    const api = getNativeApi();
    if (!api?.is_maximized) return;
    api.is_maximized().then(setMaximized).catch(() => {});
  }, []);

  const handleToggleMaximize = async () => {
    const api = getNativeApi();
    if (!api?.toggle_maximize) return;
    try {
      const next = await api.toggle_maximize();
      setMaximized(Boolean(next));
    } catch {
      // ignore
    }
  };

  const ThemeIcon = themePref === "dark" ? Moon : themePref === "light" ? Sun : Monitor;
  const themeLabel =
    themePref === "dark" ? "主题：深色" : themePref === "light" ? "主题：浅色" : "主题：跟随系统";

  return (
    <header
      className="flex h-10 shrink-0 select-none items-center justify-between bg-transparent px-3"
      onDoubleClick={(e) => {
        if (desktop && (e.target as HTMLElement).closest(".pywebview-drag-region")) {
          void handleToggleMaximize();
        }
      }}
    >
      {/* Left: Geometric Logo + Brand (drag region) */}
      <div className="pywebview-drag-region flex h-full w-[208px] shrink-0 items-center gap-2 pl-1">
        <div className="flex h-5 w-5 items-center justify-center rounded-md bg-zinc-900 text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-900">
          <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
            <path d="M8 2.5v8.2" />
            <path d="M4.6 7.6 8 11l3.4-3.4" />
            <path d="M3 13.3h10" />
          </svg>
        </div>
        <span className="text-[13px] font-semibold tracking-tight text-foreground">NovaIDM</span>
      </div>

      {/* Center: Global Search / Ctrl+K Command Trigger */}
      <div className="pywebview-drag-region flex flex-1 items-center justify-center px-3">
        <button
          type="button"
          onClick={onOpenCommand}
          className="group flex h-7 w-full max-w-[360px] items-center gap-2 rounded-lg border border-black/[0.07] bg-black/[0.035] px-2.5 text-left text-[12px] text-muted-foreground transition-colors hover:border-black/[0.12] hover:bg-black/[0.055] dark:border-white/[0.08] dark:bg-white/[0.05] dark:hover:border-white/[0.14] dark:hover:bg-white/[0.08]"
        >
          <Search className="h-3.5 w-3.5 shrink-0 opacity-65" strokeWidth={1.5} />
          <span className="flex-1 truncate">
            {searchQuery ? `筛选：${searchQuery}` : "搜索任务，或粘贴链接直达下载…"}
          </span>
          <kbd className="rounded border border-black/[0.08] bg-white/60 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground dark:border-white/[0.1] dark:bg-zinc-800/70">
            Ctrl K
          </kbd>
        </button>
      </div>

      {/* Right: AI toggle, Theme switch, Primary Add CTA, Native Win11 controls */}
      <div className="flex h-full shrink-0 items-center gap-1">
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              onClick={onToggleAi}
              aria-label="AI 助手"
              className={cn(
                aiOpen &&
                  "bg-blue-500/12 text-blue-600 hover:bg-blue-500/18 dark:bg-blue-400/15 dark:text-blue-400"
              )}
            >
              <Sparkles className="h-3.5 w-3.5" strokeWidth={1.6} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>AI 助手 (Ctrl+I)</TooltipContent>
        </Tooltip>

        <Tooltip>
          <TooltipTrigger asChild>
            <Button variant="ghost" size="icon" onClick={onCycleTheme} aria-label={themeLabel}>
              <ThemeIcon className="h-3.5 w-3.5" strokeWidth={1.6} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{themeLabel}</TooltipContent>
        </Tooltip>

        <Button
          variant="primary"
          size="sm"
          onClick={onOpenAdd}
          className="ml-1 mr-1 h-7 px-2.5 text-[12px]"
        >
          <Plus className="h-3.5 w-3.5" strokeWidth={2} />
          <span>新建下载</span>
        </Button>

        {desktop && (
          <div className="ml-1 flex h-full items-center border-l border-black/[0.07] pl-1 dark:border-white/[0.08]">
            <button
              type="button"
              onClick={() => void getNativeApi()?.minimize()}
              aria-label="最小化"
              className="inline-flex h-7 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-black/[0.06] hover:text-foreground dark:hover:bg-white/[0.08]"
            >
              <Minus className="h-3.5 w-3.5" strokeWidth={1.5} />
            </button>
            <button
              type="button"
              onClick={() => void handleToggleMaximize()}
              aria-label={maximized ? "还原" : "最大化"}
              className="inline-flex h-7 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-black/[0.06] hover:text-foreground dark:hover:bg-white/[0.08]"
            >
              {maximized ? (
                <Copy className="h-3 w-3" strokeWidth={1.5} />
              ) : (
                <Square className="h-3 w-3" strokeWidth={1.5} />
              )}
            </button>
            <button
              type="button"
              onClick={() => void getNativeApi()?.close()}
              aria-label="关闭"
              className="inline-flex h-7 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-[#e81123] hover:text-white"
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.6} />
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
