import type { DownloadTask } from "@/types";
import { cn } from "@/lib/utils";

const SEGMENT_PALETTE = [
  "#2563eb",
  "#0ea5e9",
  "#14b8a6",
  "#10b981",
  "#6366f1",
  "#f59e0b",
];

export function SegmentBar({ task, compact = false }: { task: DownloadTask; compact?: boolean }) {
  const total = Math.max(0, task.total_size);
  const segs = task.segments || [];
  const pct = Math.max(0, Math.min(100, task.progress || 0));

  return (
    <div className="space-y-2">
      {!compact && <div className="flex items-center justify-between text-[11.5px] tabular-nums">
        <span className="font-medium text-muted-foreground">
          多线程分片 {segs.length > 0 ? `(${segs.length})` : ""}
        </span>
        <span className="font-semibold text-foreground">{pct.toFixed(1)}%</span>
      </div>}
      <div className={cn("relative w-full overflow-hidden rounded-md bg-black/[0.07] dark:bg-white/[0.09]", compact ? "h-2" : "h-3")}>
        {total > 0 && segs.length > 0 ? (
          <svg className="h-full w-full" preserveAspectRatio="none" viewBox="0 0 1000 12">
            {segs.map((seg) => {
              const end = Math.min(total, seg.end >= 0 ? seg.end + 1 : total);
              if (end <= seg.start) return null;
              const x = (seg.start / total) * 1000;
              const w = ((end - seg.start) / total) * 1000;
              const filled = (Math.min(Math.max(0, seg.downloaded), end - seg.start) / total) * 1000;
              const color = SEGMENT_PALETTE[seg.index % SEGMENT_PALETTE.length];
              return (
                <g key={seg.index}>
                  <rect x={x} y={0} width={w} height={12} fill={color} opacity={0.18} />
                  <rect x={x} y={0} width={filled} height={12} fill={color} opacity={0.92} />
                  {seg.start > 0 && (
                    <line x1={x} y1={0} x2={x} y2={12} stroke="rgba(255,255,255,0.55)" strokeWidth={1.5} />
                  )}
                </g>
              );
            })}
          </svg>
        ) : (
          <div
            style={{ width: `${pct}%` }}
            className={cn(
              "h-full transition-[width] duration-300 ease-out",
              task.status === "completed"
                ? "bg-emerald-500"
                : task.status === "error"
                ? "bg-red-500"
                : "bg-blue-500"
            )}
          />
        )}
      </div>
    </div>
  );
}
