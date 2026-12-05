import React, { useEffect, useRef, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  FolderOpen,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { getNativeApi } from "@/lib/native";
import type { AppConfig, BrowserDownloadPrefill, ProbeInfo } from "@/types";
import { cn, formatSizeOrUnknown, isHttpUrl } from "@/lib/utils";

interface AddDownloadModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  config: AppConfig | null;
  prefill: BrowserDownloadPrefill | null;
  onCreated: () => void;
  onNotify: (msg: string) => void;
}

export function AddDownloadModal({
  open,
  onOpenChange,
  config,
  prefill,
  onCreated,
  onNotify,
}: AddDownloadModalProps) {
  const [url, setUrl] = useState("");
  const [filename, setFilename] = useState("");
  const [category, setCategory] = useState("General");
  const [saveDir, setSaveDir] = useState("");
  const [threads, setThreads] = useState(8);
  const [speedLimit, setSpeedLimit] = useState(0);
  const [scheduleTime, setScheduleTime] = useState("");
  const [referer, setReferer] = useState("");
  const [cookies, setCookies] = useState("");
  const [userAgent, setUserAgent] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [probing, setProbing] = useState(false);
  const [probeInfo, setProbeInfo] = useState<ProbeInfo | null>(null);
  const [probeError, setProbeError] = useState("");

  const [aiBusy, setAiBusy] = useState(false);
  const [riskLevel, setRiskLevel] = useState("");
  const [riskNote, setRiskNote] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const editedFilename = useRef(false);
  const editedDir = useRef(false);
  const editedCategory = useRef(false);

  useEffect(() => {
    if (!open) return;
    editedFilename.current = Boolean(prefill?.filename);
    editedDir.current = Boolean(prefill?.save_dir);
    editedCategory.current = Boolean(prefill?.category);
    setUrl(prefill?.url || "");
    setFilename(prefill?.filename || "");
    const initCat = prefill?.category || "General";
    setCategory(initCat);
    setSaveDir(
      prefill?.save_dir ||
        config?.category_dirs?.[initCat] ||
        config?.download_dir ||
        ""
    );
    setThreads(config?.default_threads || 8);
    setSpeedLimit(0);
    setScheduleTime("");
    setReferer(prefill?.referer || "");
    setCookies(prefill?.cookies || "");
    setUserAgent(prefill?.user_agent || "");
    setShowAdvanced(false);
    setProbeInfo(null);
    setProbeError("");
    setRiskLevel("");
    setRiskNote("");
  }, [open, prefill, config]);

  // Debounced auto-probe on valid URL
  useEffect(() => {
    if (!open) return;
    const trimmed = url.trim();
    if (!isHttpUrl(trimmed)) {
      setProbeInfo(null);
      setProbeError("");
      setProbing(false);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setProbing(true);
      setProbeError("");
      try {
        const info = await api.probeUrl({
          url: trimmed,
          referer,
          cookies,
          user_agent: userAgent,
          extra_headers: prefill?.extra_headers,
        });
        if (cancelled) return;
        setProbeInfo(info);
        if (!editedFilename.current && info.filename) {
          setFilename(info.filename);
        }
        if (!editedCategory.current && info.category) {
          setCategory(info.category);
          if (!editedDir.current && info.save_dir) {
            setSaveDir(info.save_dir);
          }
        }
      } catch (err) {
        if (!cancelled) setProbeError((err as Error).message);
      } finally {
        if (!cancelled) setProbing(false);
      }
    }, 450);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, url, referer, cookies, userAgent, prefill?.extra_headers]);

  const handleCategoryChange = (nextCat: string) => {
    editedCategory.current = true;
    setCategory(nextCat);
    if (!editedDir.current && config) {
      const rule = config.categories?.find((c) => c.key === nextCat);
      if (rule?.use_last_save_dir && rule.last_save_dir) {
        setSaveDir(rule.last_save_dir);
      } else if (config.auto_categorize_folders && rule?.save_dir) {
        setSaveDir(rule.save_dir);
      } else {
        setSaveDir(config.download_dir);
      }
    }
  };

  const handlePickDir = async () => {
    const native = getNativeApi();
    if (!native?.select_directory) {
      onNotify("浏览器模式下请直接输入本地路径");
      return;
    }
    const chosen = await native.select_directory(saveDir || config?.download_dir || "");
    if (chosen) {
      editedDir.current = true;
      setSaveDir(chosen);
    }
  };

  const handleAiSuggest = async () => {
    if (!isHttpUrl(url)) return;
    setAiBusy(true);
    try {
      const res = await api.aiRename({
        url: url.trim(),
        page_title: prefill?.page_title || "",
        current_filename: filename.trim(),
        mime_type: probeInfo?.mime_type || prefill?.mime_type || "",
        total_size: probeInfo?.total_size || 0,
      });
      if (res.filename) {
        setFilename(res.filename);
        editedFilename.current = true;
      }
      if (res.category && !editedCategory.current) {
        handleCategoryChange(res.category);
      }
      setRiskLevel((res.risk_level || "").toLowerCase());
      setRiskNote([res.risk_note, res.reason].filter(Boolean).join(" · ") || "AI 已完成评估");
    } catch (err) {
      setRiskNote(`评估失败：${(err as Error).message}`);
    } finally {
      setAiBusy(false);
    }
  };

  const handleSubmit = async (autoStart: boolean) => {
    const trimmed = url.trim();
    if (!isHttpUrl(trimmed)) return;
    let scheduleAt = "";
    const rawSched = scheduleTime.trim();
    if (rawSched) {
      if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(rawSched)) {
        onNotify("计划时间格式应为 HH:MM（24 小时制）");
        return;
      }
      const [h, m] = rawSched.split(":").map(Number);
      const target = new Date();
      target.setHours(h, m, 0, 0);
      if (target <= new Date()) target.setDate(target.getDate() + 1);
      scheduleAt = `${target.getFullYear()}-${String(target.getMonth() + 1).padStart(
        2,
        "0"
      )}-${String(target.getDate()).padStart(2, "0")}T${rawSched}`;
    }

    setSubmitting(true);
    try {
      const matchesPrefill = prefill && trimmed === (prefill.url || "").trim();
      await api.addDownload({
        url: trimmed,
        audio_url: matchesPrefill ? prefill.audio_url : undefined,
        quality_label: matchesPrefill ? prefill.quality_label : undefined,
        filename: filename.trim() || undefined,
        category,
        save_dir: saveDir.trim() || undefined,
        threads: Math.max(1, Math.min(32, threads || 8)),
        speed_limit_kbps: Math.max(0, speedLimit || 0),
        schedule_at: scheduleAt || undefined,
        referer: referer.trim() || undefined,
        cookies: cookies.trim() || undefined,
        user_agent: userAgent.trim() || undefined,
        page_title: matchesPrefill ? prefill.page_title : undefined,
        mime_type: probeInfo?.mime_type || (matchesPrefill ? prefill.mime_type : undefined),
        extra_headers: matchesPrefill ? prefill.extra_headers : undefined,
        ai_risk_note: riskNote || undefined,
        auto_start: autoStart,
        show_dialog: false,
      });
      onCreated();
      onOpenChange(false);
      onNotify(autoStart ? "已开始下载任务" : "已加入下载队列");
    } catch (err) {
      onNotify((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  const validUrl = isHttpUrl(url);
  const hasDash = Boolean(prefill?.audio_url && url.trim() === (prefill.url || "").trim());

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[560px] p-0 overflow-hidden">
        <div className="border-b border-black/[0.06] px-5 py-4 dark:border-white/[0.07]">
          <DialogTitle className="text-[15px] font-semibold tracking-tight">新建下载</DialogTitle>
          <DialogDescription className="mt-0.5 text-[12px] text-muted-foreground">
            支持 HTTP/HTTPS 多线程断点续传、HLS/DASH 流媒体合并与 AI 命名评估
          </DialogDescription>
        </div>

        <div className="max-h-[70vh] space-y-3.5 overflow-y-auto px-5 py-4">
          {hasDash && (
            <div className="rounded-lg border border-blue-500/20 bg-blue-500/[0.07] px-3 py-2 text-[12px] text-blue-700 dark:text-blue-300">
              检测到音视频分离流（DASH{prefill?.quality_label ? ` · ${prefill.quality_label}` : ""}），下载完成后将自动通过 FFmpeg 无损合并。
            </div>
          )}

          <div className="space-y-1.5">
            <label className="text-[12px] font-medium text-muted-foreground">下载链接</label>
            <Input
              autoFocus
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://example.com/file.zip"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-[12px] font-medium text-muted-foreground">文件名</label>
              {config?.gpt_configured && (
                <button
                  type="button"
                  disabled={!validUrl || aiBusy}
                  onClick={handleAiSuggest}
                  className="inline-flex items-center gap-1 text-[11.5px] font-medium text-blue-600 transition-opacity hover:underline disabled:opacity-40 dark:text-blue-400"
                >
                  {aiBusy ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Sparkles className="h-3 w-3" strokeWidth={1.7} />
                  )}
                  AI 智能命名 & 风险评估
                </button>
              )}
            </div>
            <Input
              value={filename}
              onChange={(e) => {
                editedFilename.current = true;
                setFilename(e.target.value);
              }}
              placeholder="留空自动识别文件名"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <label className="text-[12px] font-medium text-muted-foreground">文件分类</label>
              <select
                value={category}
                onChange={(e) => handleCategoryChange(e.target.value)}
                className="flex h-8 w-full rounded-lg border border-black/[0.09] bg-white/80 px-2.5 text-[12.5px] text-foreground focus:border-blue-500/70 focus:outline-none dark:border-white/[0.1] dark:bg-zinc-900/70"
              >
                {(config?.categories || []).map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-1.5">
              <label className="text-[12px] font-medium text-muted-foreground">并发线程数 (1–32)</label>
              <Input
                type="number"
                min={1}
                max={32}
                value={threads}
                onChange={(e) => setThreads(Number(e.target.value) || 8)}
                className="tabular-nums"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-[12px] font-medium text-muted-foreground">保存目录</label>
            <div className="flex gap-1.5">
              <Input
                value={saveDir}
                onChange={(e) => {
                  editedDir.current = true;
                  setSaveDir(e.target.value);
                }}
                placeholder="默认下载目录"
                className="font-mono text-[12px]"
              />
              <Button type="button" variant="secondary" onClick={handlePickDir}>
                <FolderOpen className="h-3.5 w-3.5" strokeWidth={1.6} />
                浏览
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <label className="text-[12px] font-medium text-muted-foreground">单任务限速 (KB/s)</label>
              <Input
                type="number"
                min={0}
                value={speedLimit}
                onChange={(e) => setSpeedLimit(Number(e.target.value) || 0)}
                placeholder="0 表示不限速"
                className="tabular-nums"
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-[12px] font-medium text-muted-foreground">计划开始时间</label>
              <Input
                value={scheduleTime}
                onChange={(e) => setScheduleTime(e.target.value)}
                placeholder="HH:MM（留空立即）"
                className="tabular-nums"
              />
            </div>
          </div>

          {/* Live Probe Status Strip */}
          <div className="flex items-center justify-between rounded-lg bg-black/[0.03] px-3 py-2 text-[12px] text-muted-foreground tabular-nums dark:bg-white/[0.04]">
            {probing ? (
              <span className="inline-flex items-center gap-1.5">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                正在探测远程文件元信息…
              </span>
            ) : probeError ? (
              <span className="text-amber-600 dark:text-amber-400">探测提示：{probeError}</span>
            ) : probeInfo ? (
              <span>
                大小 <strong className="text-foreground">{formatSizeOrUnknown(probeInfo.total_size)}</strong>
                {" · "}
                {probeInfo.supports_range ? "支持多线程断点续传" : "服务器未声明 Range"}
              </span>
            ) : (
              <span>{validUrl ? "准备就绪" : "请输入有效的 HTTP / HTTPS 链接"}</span>
            )}
          </div>

          {riskNote && (
            <div
              className={cn(
                "flex items-start gap-2 rounded-lg border px-3 py-2 text-[12px]",
                riskLevel === "high"
                  ? "border-red-500/25 bg-red-500/10 text-red-700 dark:text-red-300"
                  : riskLevel === "caution"
                  ? "border-amber-500/25 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                  : "border-emerald-500/20 bg-emerald-500/[0.08] text-emerald-700 dark:text-emerald-300"
              )}
            >
              {riskLevel === "high" || riskLevel === "caution" ? (
                <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              ) : (
                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              )}
              <span>{riskNote}</span>
            </div>
          )}

          {/* Collapsible Advanced Request Headers */}
          <div>
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="inline-flex items-center gap-1 text-[12px] text-muted-foreground hover:text-foreground"
            >
              {showAdvanced ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              高级请求选项（Referer / Cookies / User-Agent）
            </button>
            {showAdvanced && (
              <div className="mt-2.5 space-y-2.5 rounded-lg border border-black/[0.06] bg-black/[0.02] p-3 dark:border-white/[0.07] dark:bg-white/[0.025]">
                <div className="space-y-1">
                  <label className="text-[11.5px] text-muted-foreground">Referer</label>
                  <Input value={referer} onChange={(e) => setReferer(e.target.value)} />
                </div>
                <div className="space-y-1">
                  <label className="text-[11.5px] text-muted-foreground">Cookies</label>
                  <Input
                    type="password"
                    value={cookies}
                    onChange={(e) => setCookies(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11.5px] text-muted-foreground">User-Agent</label>
                  <Input
                    value={userAgent}
                    onChange={(e) => setUserAgent(e.target.value)}
                    placeholder={config?.user_agent || ""}
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-black/[0.06] bg-black/[0.02] px-5 py-3 dark:border-white/[0.07] dark:bg-white/[0.025]">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="secondary"
            disabled={!validUrl || submitting}
            onClick={() => handleSubmit(false)}
          >
            稍后下载（加入队列）
          </Button>
          <Button
            variant="primary"
            disabled={!validUrl || submitting}
            onClick={() => handleSubmit(true)}
          >
            {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            立即下载
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
