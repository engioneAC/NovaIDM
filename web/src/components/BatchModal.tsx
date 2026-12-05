import React, { useState } from "react";
import { Globe, Loader2, Sparkles, Wand2 } from "lucide-react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import type { BatchCandidate } from "@/types";
import { CATEGORY_FALLBACK_LABELS, isHttpUrl } from "@/lib/utils";

interface BatchModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  gptConfigured: boolean;
  onAdded: () => void;
  onNotify: (msg: string) => void;
}

export function BatchModal({
  open,
  onOpenChange,
  gptConfigured,
  onAdded,
  onNotify,
}: BatchModalProps) {
  const [tab, setTab] = useState("manual");
  const [rawText, setRawText] = useState("");
  const [pageUrl, setPageUrl] = useState("");
  const [extFilter, setExtFilter] = useState("");
  const [items, setItems] = useState<BatchCandidate[]>([]);
  const [statusMsg, setStatusMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [autoStart, setAutoStart] = useState(true);

  const handleExtract = async () => {
    if (!rawText.trim()) return;
    setBusy(true);
    setStatusMsg("正在解析链接…");
    try {
      const res = await api.batchExtract(rawText);
      const list: BatchCandidate[] = res.items.map((it) => ({
        ...it,
        selected: true,
      }));
      setItems(list);
      setStatusMsg(`已提取 ${list.length} 条有效链接`);
    } catch (err) {
      setStatusMsg((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleAiAudit = async () => {
    if (!rawText.trim()) return;
    setBusy(true);
    setStatusMsg("GPT 正在智能提取并审查链接安全性…");
    try {
      const res = await api.aiExtractUrls(rawText);
      const list: BatchCandidate[] = (res.items || []).map((it) => ({
        url: it.url,
        filename: it.filename || it.url.split("/").pop() || "file",
        category: it.category || "General",
        risk: it.risk,
        note: it.note,
        selected: (it.risk || "").toLowerCase() !== "high",
      }));
      setItems(list);
      setStatusMsg(res.summary || `GPT 提取了 ${list.length} 条链接`);
    } catch (err) {
      setStatusMsg((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleGrab = async () => {
    if (!isHttpUrl(pageUrl)) {
      setStatusMsg("请输入有效的 HTTP / HTTPS 网页地址");
      return;
    }
    setBusy(true);
    setStatusMsg("正在抓取网页中的全部资源链接…");
    try {
      const exts = extFilter
        .split(/[,，\s]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await api.grabWebpage(pageUrl.trim(), exts);
      const list: BatchCandidate[] = res.items.map((it) => ({
        ...it,
        selected: true,
      }));
      setItems(list);
      setStatusMsg(`从网页抓取到 ${list.length} 条资源`);
    } catch (err) {
      setStatusMsg((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const toggleAll = (checked: boolean) => {
    setItems((prev) => prev.map((it) => ({ ...it, selected: checked })));
  };

  const selectedCount = items.filter((i) => i.selected).length;

  const handleCommit = async () => {
    const chosen = items.filter((i) => i.selected);
    if (!chosen.length) return;
    setBusy(true);
    try {
      const res = await api.addBatch(
        chosen.map((c) => ({ url: c.url, filename: c.filename })),
        autoStart
      );
      onAdded();
      onOpenChange(false);
      onNotify(`已批量添加 ${res.count} 个下载任务`);
    } catch (err) {
      onNotify((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[740px] p-0 overflow-hidden">
        <div className="border-b border-black/[0.06] px-5 py-4 dark:border-white/[0.07]">
          <DialogTitle className="text-[15px] font-semibold tracking-tight">
            批量导入与站点抓取
          </DialogTitle>
          <DialogDescription className="mt-0.5 text-[12px] text-muted-foreground">
            支持通配符范围（如 file_[01-20].zip）、GPT 杂乱文本提取以及网页全量链接抓取
          </DialogDescription>
        </div>

        <div className="space-y-3.5 px-5 py-4">
          <Tabs
            value={tab}
            onValueChange={(v) => {
              setTab(v);
              setItems([]);
              setStatusMsg("");
            }}
          >
            <TabsList>
              <TabsTrigger value="manual">
                <Wand2 className="h-3.5 w-3.5" strokeWidth={1.6} />
                通配符 / 文本链接
              </TabsTrigger>
              <TabsTrigger value="site">
                <Globe className="h-3.5 w-3.5" strokeWidth={1.6} />
                网页站点抓取
              </TabsTrigger>
            </TabsList>

            <TabsContent value="manual" className="mt-3 space-y-2.5">
              <Textarea
                rows={4}
                value={rawText}
                onChange={(e) => setRawText(e.target.value)}
                placeholder="粘贴含下载链接的文本，或输入通配符 https://example.com/part_[01-12].zip"
              />
              <div className="flex items-center gap-2">
                <Button variant="secondary" size="sm" disabled={busy} onClick={handleExtract}>
                  解析链接
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={busy || !gptConfigured}
                  onClick={handleAiAudit}
                >
                  <Sparkles className="h-3.5 w-3.5 text-blue-500" strokeWidth={1.6} />
                  GPT 智能提取 & 审查
                </Button>
                {statusMsg && <span className="ml-auto text-[12px] text-muted-foreground">{statusMsg}</span>}
              </div>
            </TabsContent>

            <TabsContent value="site" className="mt-3 space-y-2.5">
              <div className="grid grid-cols-3 gap-2.5">
                <Input
                  className="col-span-2"
                  value={pageUrl}
                  onChange={(e) => setPageUrl(e.target.value)}
                  placeholder="https://example.com/downloads"
                />
                <Input
                  value={extFilter}
                  onChange={(e) => setExtFilter(e.target.value)}
                  placeholder="后缀筛选: zip,mp4,pdf"
                />
              </div>
              <div className="flex items-center gap-2">
                <Button variant="secondary" size="sm" disabled={busy} onClick={handleGrab}>
                  {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  抓取网页资源
                </Button>
                {statusMsg && <span className="ml-auto text-[12px] text-muted-foreground">{statusMsg}</span>}
              </div>
            </TabsContent>
          </Tabs>

          {/* Candidate Results Table */}
          <div className="h-[240px] overflow-y-auto rounded-xl border border-black/[0.07] bg-black/[0.015] dark:border-white/[0.08] dark:bg-white/[0.02]">
            {items.length === 0 ? (
              <div className="flex h-full items-center justify-center text-[12.5px] text-muted-foreground">
                解析或抓取的链接将显示在此处
              </div>
            ) : (
              <div className="divide-y divide-black/[0.05] dark:divide-white/[0.06]">
                {items.map((item, idx) => (
                  <label
                    key={`${item.url}-${idx}`}
                    className="flex cursor-pointer items-center gap-3 px-3 py-2 text-[12.5px] hover:bg-black/[0.03] dark:hover:bg-white/[0.04]"
                  >
                    <input
                      type="checkbox"
                      checked={item.selected}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setItems((prev) =>
                          prev.map((row, i) => (i === idx ? { ...row, selected: checked } : row))
                        );
                      }}
                      className="h-3.5 w-3.5 accent-zinc-900 dark:accent-zinc-100"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-foreground">{item.filename}</div>
                      <div className="truncate font-mono text-[11px] text-muted-foreground">
                        {item.url}
                      </div>
                    </div>
                    <span className="shrink-0 rounded bg-black/[0.05] px-1.5 py-0.5 text-[11px] text-muted-foreground dark:bg-white/[0.08]">
                      {CATEGORY_FALLBACK_LABELS[item.category] || item.category}
                    </span>
                    {(item.risk || item.note) && (
                      <span className="max-w-[140px] truncate text-[11px] text-amber-600 dark:text-amber-400">
                        {[item.risk, item.note].filter(Boolean).join(" · ")}
                      </span>
                    )}
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="flex items-center justify-between border-t border-black/[0.06] bg-black/[0.02] px-5 py-3 dark:border-white/[0.07] dark:bg-white/[0.025]">
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" onClick={() => toggleAll(true)} disabled={!items.length}>
              全选
            </Button>
            <Button variant="ghost" size="sm" onClick={() => toggleAll(false)} disabled={!items.length}>
              全不选
            </Button>
          </div>
          <div className="flex items-center gap-3">
            <label className="inline-flex cursor-pointer items-center gap-2 text-[12px] text-muted-foreground">
              <Switch checked={autoStart} onCheckedChange={setAutoStart} />
              立即开始下载
            </label>
            <Button variant="primary" disabled={busy || selectedCount === 0} onClick={handleCommit}>
              添加选中 ({selectedCount})
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
