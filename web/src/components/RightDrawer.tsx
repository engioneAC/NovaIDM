import React, { useEffect, useState } from "react";
import { motion } from "framer-motion";
import {
  Activity,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Copy,
  ExternalLink,
  FolderOpen,
  Hash,
  Loader2,
  Pause,
  Play,
  Trash2,
  X,
} from "lucide-react";
import { Button, Input } from "@/components/ui/primitives";
import { SegmentBar } from "@/components/SegmentBar";
import { api } from "@/lib/api";
import { copyToClipboard } from "@/lib/native";
import type { DownloadTask } from "@/types";
import {
  ACTIVE_STATUSES,
  STATUS_LABELS,
  formatBytes,
  formatEta,
  formatSizeOrUnknown,
  formatSpeed,
} from "@/lib/utils";

interface RightDrawerProps {
  open: boolean;
  onClose: () => void;
  task: DownloadTask | null;
  speedHistory: number[];
  onPause: (id: string) => void;
  onResume: (id: string) => void;
  onDelete: (id: string) => void;
  onOpenFile: (id: string) => void;
  onRevealFile: (id: string) => void;
  onTaskUpdated: () => void;
  onNotify: (msg: string) => void;
}

function SpeedAreaChart({ samples }: { samples: number[] }) {
  const peak = samples.length ? Math.max(...samples) : 0;
  const current = samples.length ? samples[samples.length - 1] : 0;
  const maxVal = Math.max(peak, 1) * 1.15;
  const width = 300;
  const height = 74;

  const points = samples.map((val, idx) => {
    const x = samples.length === 1 ? width : (idx / Math.max(1, samples.length - 1)) * width;
    const y = height - 4 - (val / maxVal) * (height - 10);
    return { x, y };
  });

  const linePath = points
    .map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
    .join(" ");
  const areaPath =
    points.length > 0
      ? `${linePath} L ${points[points.length - 1].x.toFixed(1)} ${height} L ${points[0].x.toFixed(
          1
        )} ${height} Z`
      : "";

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-[11.5px] tabular-nums">
        <span className="font-medium text-foreground">实时速率 {formatSpeed(current)}</span>
        <span className="text-muted-foreground">峰值 {formatSpeed(peak)}</span>
      </div>
      <div className="relative h-[78px] w-full overflow-hidden rounded-lg border border-black/[0.06] bg-black/[0.02] p-1 dark:border-white/[0.07] dark:bg-white/[0.025]">
        {samples.length < 2 ? (
          <div className="flex h-full items-center justify-center text-[11.5px] text-muted-foreground/70">
            暂无实时速率采样
          </div>
        ) : (
          <svg viewBox={`0 0 ${width} ${height}`} className="h-full w-full" preserveAspectRatio="none">
            <defs>
              <linearGradient id="novaSpeedGrad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#3b82f6" stopOpacity="0.28" />
                <stop offset="100%" stopColor="#3b82f6" stopOpacity="0.01" />
              </linearGradient>
            </defs>
            {[0.25, 0.5, 0.75].map((r) => (
              <line
                key={r}
                x1={0}
                y1={height * r}
                x2={width}
                y2={height * r}
                stroke="currentColor"
                strokeOpacity="0.08"
                strokeDasharray="3 3"
              />
            ))}
            <path d={areaPath} fill="url(#novaSpeedGrad)" />
            <path d={linePath} fill="none" stroke="#2563eb" strokeWidth="1.8" strokeLinejoin="round" />
          </svg>
        )}
      </div>
    </div>
  );
}

export function RightDrawer({
  open,
  onClose,
  task,
  speedHistory,
  onPause,
  onResume,
  onDelete,
  onOpenFile,
  onRevealFile,
  onTaskUpdated,
  onNotify,
}: RightDrawerProps) {
  const [width, setWidth] = useState(360);
  const [limitInput, setLimitInput] = useState("0");
  const [scheduleInput, setScheduleInput] = useState("");
  const [hashing, setHashing] = useState(false);
  const [showSegments, setShowSegments] = useState(false);

  useEffect(() => {
    if (task) {
      setLimitInput(String(task.speed_limit_kbps || 0));
      setScheduleInput(task.schedule_at ? task.schedule_at.slice(-5) : "");
    }
  }, [task?.id, task?.speed_limit_kbps, task?.schedule_at]);

  if (!open) return null;

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = width;
    const onMove = (ev: MouseEvent) => {
      const next = Math.max(320, Math.min(520, startW + (startX - ev.clientX)));
      setWidth(next);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const handleSaveLimit = async () => {
    if (!task) return;
    const val = Math.max(0, Number.parseInt(limitInput, 10) || 0);
    try {
      await api.setTaskSpeedLimit(task.id, val);
      onNotify(val > 0 ? `单任务限速已设为 ${val} KB/s` : "已取消单任务限速");
      onTaskUpdated();
    } catch (err) {
      onNotify((err as Error).message);
    }
  };

  const handleSaveSchedule = async () => {
    if (!task) return;
    const raw = scheduleInput.trim();
    if (raw && !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(raw)) {
      onNotify("请输入 24 小时格式时间（如 23:30）");
      return;
    }
    let iso = "";
    if (raw) {
      const [h, m] = raw.split(":").map(Number);
      const target = new Date();
      target.setHours(h, m, 0, 0);
      if (target <= new Date()) target.setDate(target.getDate() + 1);
      iso = `${target.getFullYear()}-${String(target.getMonth() + 1).padStart(2, "0")}-${String(
        target.getDate()
      ).padStart(2, "0")}T${raw}`;
    }
    try {
      await api.scheduleTask(task.id, iso);
      onNotify(iso ? `已计划于 ${raw} 启动` : "已清除计划时间");
      onTaskUpdated();
    } catch (err) {
      onNotify((err as Error).message);
    }
  };

  const handleComputeHash = async () => {
    if (!task) return;
    setHashing(true);
    try {
      await api.computeHashes(task.id);
      onNotify("MD5 / SHA256 校验和计算完成");
      onTaskUpdated();
    } catch (err) {
      onNotify((err as Error).message);
    } finally {
      setHashing(false);
    }
  };

  const isActive = task ? ACTIVE_STATUSES.has(task.status) : false;
  const isComplete = task?.status === "completed";
  const canPause = task
    ? isActive || task.status === "queued" || task.status === "scheduled"
    : false;

  return (
    <motion.aside
      initial={{ opacity: 0, x: 24 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: 24 }}
      transition={{ type: "spring", stiffness: 420, damping: 36 }}
      style={{ width }}
      className="relative flex h-full shrink-0 flex-col border-l border-black/[0.06] bg-white/50 dark:border-white/[0.07] dark:bg-zinc-900/45"
    >
      {/* Left drag resize handle */}
      <div
        onMouseDown={startResize}
        className="absolute inset-y-0 left-0 z-10 w-1 cursor-col-resize transition-colors hover:bg-blue-500/40"
      />

      {/* Drawer Header */}
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-black/[0.055] px-3.5 dark:border-white/[0.06]">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold">
          <Activity className="h-3.5 w-3.5" strokeWidth={1.6} />任务详情
        </h2>

        <Button variant="ghost" size="icon" onClick={onClose} aria-label="收起侧栏">
          <X className="h-4 w-4" strokeWidth={1.6} />
        </Button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {!task ? (
          <div className="flex h-full flex-col items-center justify-center text-center text-[12.5px] text-muted-foreground">
            <Activity className="mb-2 h-6 w-6 opacity-45" strokeWidth={1.5} />
            <p>点击左侧任意任务</p>
            <p className="mt-0.5 text-[11.5px] opacity-75">查看分片进度、实时速度与文件校验</p>
          </div>
        ) : (
          <div className="space-y-4">
            {/* Task Title + Quick Controls */}
            <div>
              <h2 className="break-all text-[14px] font-semibold leading-snug text-foreground">
                {task.filename}
              </h2>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted-foreground tabular-nums">
                <span className="rounded bg-black/[0.05] px-1.5 py-0.5 font-medium text-foreground dark:bg-white/[0.08]">
                  {STATUS_LABELS[task.status] || task.status}
                </span>
                <span>{formatSizeOrUnknown(task.total_size)}</span>
                <span>·</span>
                <span>{task.supports_range ? "支持断点续传" : "单流模式"}</span>
                {task.eta_seconds > 0 && (
                  <>
                    <span>·</span>
                    <span>剩余 {formatEta(task.eta_seconds)}</span>
                  </>
                )}
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-1.5">
                {!isComplete && (
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => (canPause ? onPause(task.id) : onResume(task.id))}
                  >
                    {canPause ? (
                      <>
                        <Pause className="h-3.5 w-3.5" strokeWidth={1.7} /> 暂停
                      </>
                    ) : (
                      <>
                        <Play className="h-3.5 w-3.5" strokeWidth={1.7} /> 继续
                      </>
                    )}
                  </Button>
                )}
                {isComplete && (
                  <Button variant="primary" size="sm" onClick={() => onOpenFile(task.id)}>
                    <ExternalLink className="h-3.5 w-3.5" strokeWidth={1.7} />
                    打开文件
                  </Button>
                )}
                <Button variant="secondary" size="sm" onClick={() => onRevealFile(task.id)}>
                  <FolderOpen className="h-3.5 w-3.5" strokeWidth={1.6} />
                  定位目录
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => onDelete(task.id)}
                  className="ml-auto text-muted-foreground hover:bg-red-500/10 hover:text-red-600"
                  aria-label="移除任务"
                >
                  <Trash2 className="h-3.5 w-3.5" strokeWidth={1.6} />
                </Button>
              </div>
            </div>

            {/* Segment Progress */}
            <div className="space-y-2 border-t border-black/[0.06] pt-3.5 dark:border-white/[0.07]">
              <SegmentBar task={task} />
              {task.segments && task.segments.length > 0 && (
                <div>
                  <button
                    type="button"
                    onClick={() => setShowSegments((v) => !v)}
                    className="inline-flex items-center gap-1 text-[11.5px] text-muted-foreground hover:text-foreground"
                  >
                    {showSegments ? (
                      <ChevronDown className="h-3 w-3" />
                    ) : (
                      <ChevronRight className="h-3 w-3" />
                    )}
                    <span>查看 {task.segments.length} 个分片明细</span>
                  </button>
                  {showSegments && (
                    <div className="mt-2 max-h-36 space-y-1 overflow-y-auto rounded-lg border border-black/[0.06] bg-black/[0.02] p-2 text-[11px] tabular-nums dark:border-white/[0.07] dark:bg-white/[0.03]">
                      {task.segments.map((seg) => (
                        <div key={seg.index} className="flex items-center justify-between gap-2">
                          <span className="text-muted-foreground">#{seg.index + 1}</span>
                          <span className="flex-1 truncate font-mono text-[10.5px] text-muted-foreground">
                            {seg.start.toLocaleString()}–{seg.end >= 0 ? seg.end.toLocaleString() : "∞"}
                          </span>
                          <span className="font-medium text-foreground">
                            {formatBytes(seg.downloaded)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Live Speed Curve */}
            <div className="border-t border-black/[0.06] pt-3.5 dark:border-white/[0.07]">
              <SpeedAreaChart samples={speedHistory} />
            </div>

            {/* Speed Limit & Schedule */}
            {!isComplete && (
              <div className="space-y-2.5 border-t border-black/[0.06] pt-3.5 dark:border-white/[0.07]">
                <div className="text-[11.5px] font-medium text-muted-foreground">限速与计划</div>
                <div className="flex items-center gap-1.5">
                  <Input
                    type="number"
                    min={0}
                    value={limitInput}
                    onChange={(e) => setLimitInput(e.target.value)}
                    placeholder="KB/s (0 不限)"
                    className="h-7 tabular-nums text-[12px]"
                  />
                  <Button variant="secondary" size="sm" onClick={handleSaveLimit}>
                    限速
                  </Button>
                </div>
                {!isActive && (
                  <div className="flex items-center gap-1.5">
                    <Input
                      value={scheduleInput}
                      onChange={(e) => setScheduleInput(e.target.value)}
                      placeholder="计划时间 HH:MM（留空取消）"
                      className="h-7 tabular-nums text-[12px]"
                    />
                    <Button variant="secondary" size="sm" onClick={handleSaveSchedule}>
                      计划
                    </Button>
                  </div>
                )}
              </div>
            )}

            {/* Properties: URL / Path / Hashes */}
            <div className="space-y-2.5 border-t border-black/[0.06] pt-3.5 text-[12px] dark:border-white/[0.07]">
              <div className="flex items-center justify-between">
                <span className="text-[11.5px] font-medium text-muted-foreground">来源链接</span>
                <button
                  type="button"
                  onClick={async () => {
                    await copyToClipboard(task.url);
                    onNotify("已复制下载链接");
                  }}
                  className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                >
                  <Copy className="h-3 w-3" /> 复制
                </button>
              </div>
              <p className="break-all rounded-lg bg-black/[0.03] px-2.5 py-1.5 font-mono text-[11px] text-muted-foreground dark:bg-white/[0.04]">
                {task.url}
              </p>

              <div className="flex items-center justify-between text-[11.5px] font-medium text-muted-foreground">
                保存位置
                <button type="button" className="inline-flex items-center gap-1 hover:text-foreground"
                  onClick={async () => {
                    if (await copyToClipboard(task.file_path || task.save_dir)) onNotify("已复制保存位置");
                  }}
                >
                  <Copy className="h-3 w-3" /> 复制
                </button>
              </div>
              <p className="break-all rounded-lg bg-black/[0.03] px-2.5 py-1.5 font-mono text-[11px] text-muted-foreground dark:bg-white/[0.04]">
                {task.file_path || task.save_dir}
              </p>

              <div className="flex flex-wrap gap-1.5 pt-1">
                {isComplete && (
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={hashing}
                    onClick={handleComputeHash}
                  >
                    {hashing ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Hash className="h-3 w-3" strokeWidth={1.6} />
                    )}
                    计算校验和
                  </Button>
                )}
              </div>

              {(task.md5 || task.sha256) && (
                <div className="space-y-1 rounded-lg border border-black/[0.06] bg-black/[0.025] p-2.5 font-mono text-[10.5px] dark:border-white/[0.07] dark:bg-white/[0.035]">
                  {task.md5 && (
                    <div className="flex items-start justify-between gap-2">
                      <span className="shrink-0 text-muted-foreground">MD5</span>
                      <span className="break-all text-right text-foreground">{task.md5}</span>
                    </div>
                  )}
                  {task.sha256 && (
                    <div className="flex items-start justify-between gap-2">
                      <span className="shrink-0 text-muted-foreground">SHA256</span>
                      <span className="break-all text-right text-foreground">{task.sha256}</span>
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={async () => {
                      await copyToClipboard(`MD5: ${task.md5}\nSHA256: ${task.sha256}`);
                      onNotify("已复制校验和");
                    }}
                    className="mt-1 inline-flex items-center gap-1 font-sans text-[11px] text-blue-600 hover:underline dark:text-blue-400"
                  >
                    <ClipboardCheck className="h-3 w-3" /> 复制全部校验和
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </motion.aside>
  );
}
