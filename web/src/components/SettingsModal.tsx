import React, { useEffect, useState } from "react";
import {
  Bell,
  Copy,
  FolderCog,
  FolderOpen,
  Globe,
  Loader2,
  Plus,
  Puzzle,
  RefreshCw,
  Shield,
  Sliders,
  Sparkles,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogTitle,
  Input,
  Switch,
  Textarea,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { copyToClipboard, getNativeApi } from "@/lib/native";
import type { AppConfig, CategoryRule } from "@/types";
import { cn } from "@/lib/utils";

interface SettingsModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  config: AppConfig | null;
  onSaved: (cfg: AppConfig) => void;
  onNotify: (msg: string) => void;
}

type SectionKey = "general" | "categories" | "intercept" | "network" | "sound" | "gpt" | "extension";

const SECTIONS: Array<{
  key: SectionKey;
  label: string;
  icon: LucideIcon;
}> = [
  { key: "general", label: "常规与下载", icon: Sliders },
  { key: "categories", label: "保存与分类", icon: FolderCog },
  { key: "intercept", label: "文件类型拦截", icon: Shield },
  { key: "network", label: "网络与代理", icon: Globe },
  { key: "sound", label: "声音与通知", icon: Bell },
  { key: "gpt", label: "GPT 智能模型", icon: Sparkles },
  { key: "extension", label: "浏览器扩展", icon: Puzzle },
];

const GPT_PRESETS = [
  { key: "openai", label: "OpenAI", base: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  { key: "deepseek", label: "DeepSeek", base: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  { key: "ollama", label: "Ollama 本地", base: "http://localhost:11434/v1", model: "qwen2.5" },
  { key: "custom", label: "自定义 OpenAI 兼容", base: "", model: "" },
];

export function SettingsModal({
  open,
  onOpenChange,
  config,
  onSaved,
  onNotify,
}: SettingsModalProps) {
  const [section, setSection] = useState<SectionKey>("general");
  const [draft, setDraft] = useState<AppConfig | null>(null);
  const [selectedCatKey, setSelectedCatKey] = useState("General");
  const [extText, setExtText] = useState("");
  const [domainsText, setDomainsText] = useState("");
  const [newCatName, setNewCatName] = useState("");
  const [saving, setSaving] = useState(false);

  const [gptBusy, setGptBusy] = useState(false);
  const [gptStatus, setGptStatus] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [showKey, setShowKey] = useState(false);

  useEffect(() => {
    if (!open || !config) return;
    const clone: AppConfig = JSON.parse(JSON.stringify(config));
    setDraft(clone);
    setSelectedCatKey("General");
    setExtText((clone.intercept_extensions || []).join(" "));
    setDomainsText((clone.excluded_domains || []).join("\n"));
    setGptStatus("");
    setNewCatName("");
  }, [open, config]);

  if (!draft) return null;

  const update = <K extends keyof AppConfig>(key: K, value: AppConfig[K]) => {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev));
  };

  const updateGpt = <K extends keyof AppConfig["gpt"]>(key: K, value: AppConfig["gpt"][K]) => {
    setDraft((prev) => (prev ? { ...prev, gpt: { ...prev.gpt, [key]: value } } : prev));
  };

  const pickDirectory = async (current: string, onPicked: (path: string) => void) => {
    const native = getNativeApi();
    if (!native?.select_directory) {
      onNotify("浏览器模式下请直接输入目录路径");
      return;
    }
    const chosen = await native.select_directory(current);
    if (chosen) onPicked(chosen);
  };

  const activeCategory = draft.categories.find((c) => c.key === selectedCatKey) || draft.categories[0];

  const updateActiveCategory = (patch: Partial<CategoryRule>) => {
    if (!activeCategory) return;
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        categories: prev.categories.map((c) =>
          c.key === activeCategory.key ? { ...c, ...patch } : c
        ),
      };
    });
  };

  const handleAddCategory = () => {
    const name = newCatName.trim();
    if (!name) return;
    if (draft.categories.some((c) => c.name.toLowerCase() === name.toLowerCase())) {
      onNotify("该分类名称已存在");
      return;
    }
    let idx = 1;
    while (draft.categories.some((c) => c.key === `Custom_${idx}`)) idx += 1;
    const key = `Custom_${idx}`;
    const rule: CategoryRule = {
      key,
      name,
      extensions: "",
      save_dir: draft.download_dir,
      use_last_save_dir: false,
      last_save_dir: "",
      builtin: false,
    };
    setDraft((prev) => (prev ? { ...prev, categories: [...prev.categories, rule] } : prev));
    setSelectedCatKey(key);
    setNewCatName("");
  };

  const handleDeleteCategory = (key: string) => {
    setDraft((prev) =>
      prev ? { ...prev, categories: prev.categories.filter((c) => c.key !== key) } : prev
    );
    setSelectedCatKey("General");
  };

  const handleTestGpt = async () => {
    setGptBusy(true);
    setGptStatus("正在测试连接…");
    try {
      const res = await api.aiTest({ ...draft.gpt, enabled: true });
      setGptStatus(
        `${res.ok ? "连接成功" : "连接失败"} · ${res.model || draft.gpt.model}${
          res.latency_ms !== undefined ? ` · ${res.latency_ms}ms` : ""
        }${res.message ? ` · ${res.message}` : ""}`
      );
    } catch (err) {
      setGptStatus(`测试失败：${(err as Error).message}`);
    } finally {
      setGptBusy(false);
    }
  };

  const handleFetchModels = async () => {
    setGptBusy(true);
    setGptStatus("正在拉取模型列表…");
    try {
      const res = await api.aiModels({ ...draft.gpt, enabled: true });
      setModels(res.models || []);
      setGptStatus(`共找到 ${(res.models || []).length} 个可用模型`);
    } catch (err) {
      setGptStatus(`拉取失败：${(err as Error).message}`);
    } finally {
      setGptBusy(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const payload: Partial<AppConfig> = {
        ...draft,
        intercept_extensions: extText
          .split(/[,，\s]+/)
          .map((s) => s.trim().toLowerCase().replace(/^\./, ""))
          .filter(Boolean),
        excluded_domains: domainsText
          .split(/\r?\n/)
          .map((s) => s.trim().toLowerCase())
          .filter(Boolean),
      };
      const saved = await api.updateConfig(payload);
      onSaved(saved);
      onOpenChange(false);
      onNotify("设置已保存并立即生效");
    } catch (err) {
      onNotify((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[820px] p-0 overflow-hidden">
        <DialogTitle className="sr-only">偏好设置</DialogTitle>
        <div className="flex h-[560px]">
          {/* Left Navigation Rail */}
          <div className="flex w-[196px] shrink-0 flex-col border-r border-black/[0.06] bg-black/[0.02] p-3 dark:border-white/[0.07] dark:bg-white/[0.02]">
            <div className="px-2 pb-3 pt-1">
              <div className="text-[14px] font-semibold text-foreground">偏好设置</div>
              <div className="text-[11.5px] text-muted-foreground">NovaIDM 本地配置</div>
            </div>
            <nav className="space-y-0.5">
              {SECTIONS.map(({ key, label, icon: Icon }) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSection(key)}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-[12.5px] transition-colors",
                    section === key
                      ? "bg-black/[0.07] font-medium text-foreground dark:bg-white/[0.1]"
                      : "text-muted-foreground hover:bg-black/[0.04] hover:text-foreground dark:hover:bg-white/[0.06]"
                  )}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" strokeWidth={1.6} />
                  <span>{label}</span>
                </button>
              ))}
            </nav>
          </div>

          {/* Right Scrollable Settings Page */}
          <div className="flex min-w-0 flex-1 flex-col">
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5 text-[12.5px]">
              {section === "general" && (
                <div className="space-y-4">
                  <h3 className="text-[15px] font-semibold">常规与下载性能</h3>
                  <div className="grid grid-cols-3 gap-3">
                    <div className="space-y-1">
                      <label className="text-muted-foreground">默认线程数 (1–32)</label>
                      <Input
                        type="number"
                        min={1}
                        max={32}
                        value={draft.default_threads}
                        onChange={(e) => update("default_threads", Number(e.target.value) || 8)}
                        className="tabular-nums"
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-muted-foreground">最大并发任务数</label>
                      <Input
                        type="number"
                        min={1}
                        max={64}
                        value={draft.max_concurrent_downloads}
                        onChange={(e) =>
                          update("max_concurrent_downloads", Number(e.target.value) || 3)
                        }
                        className="tabular-nums"
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-muted-foreground">全局限速 (KB/s)</label>
                      <Input
                        type="number"
                        min={0}
                        value={draft.global_speed_limit_kbps}
                        onChange={(e) =>
                          update("global_speed_limit_kbps", Math.max(0, Number(e.target.value) || 0))
                        }
                        className="tabular-nums"
                      />
                    </div>
                  </div>

                  <div className="space-y-1">
                    <label className="text-muted-foreground">默认保存根目录</label>
                    <div className="flex gap-1.5">
                      <Input
                        value={draft.download_dir}
                        onChange={(e) => update("download_dir", e.target.value)}
                        className="font-mono text-[12px]"
                      />
                      <Button
                        variant="secondary"
                        onClick={() =>
                          pickDirectory(draft.download_dir, (p) => update("download_dir", p))
                        }
                      >
                        <FolderOpen className="h-3.5 w-3.5" />
                        浏览
                      </Button>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1">
                      <label className="text-muted-foreground">同名文件处理</label>
                      <select
                        value={draft.duplicate_file_action}
                        onChange={(e) =>
                          update(
                            "duplicate_file_action",
                            e.target.value as AppConfig["duplicate_file_action"]
                          )
                        }
                        className="flex h-8 w-full rounded-lg border border-black/[0.09] bg-white/80 px-2.5 text-[12.5px] dark:border-white/[0.1] dark:bg-zinc-900/70"
                      >
                        <option value="rename">自动重命名并编号</option>
                        <option value="overwrite">覆盖已有文件</option>
                        <option value="skip">跳过</option>
                      </select>
                    </div>
                    <div className="space-y-1">
                      <label className="text-muted-foreground">界面主题</label>
                      <select
                        value={draft.theme}
                        onChange={(e) => update("theme", e.target.value as AppConfig["theme"])}
                        className="flex h-8 w-full rounded-lg border border-black/[0.09] bg-white/80 px-2.5 text-[12.5px] dark:border-white/[0.1] dark:bg-zinc-900/70"
                      >
                        <option value="light">浅色（Mica 亮色）</option>
                        <option value="dark">深色（Mica 暗色）</option>
                        <option value="system">跟随系统</option>
                      </select>
                    </div>
                  </div>

                  <div className="space-y-2.5 border-t border-black/[0.06] pt-3 dark:border-white/[0.07]">
                    <label className="flex cursor-pointer items-center justify-between">
                      <span>监听剪贴板中的下载链接</span>
                      <Switch
                        checked={draft.clipboard_monitor}
                        onCheckedChange={(v) => update("clipboard_monitor", v)}
                      />
                    </label>
                    <label className="flex cursor-pointer items-center justify-between">
                      <span>关闭窗口时最小化到系统托盘</span>
                      <Switch
                        checked={draft.minimize_to_tray}
                        onCheckedChange={(v) => update("minimize_to_tray", v)}
                      />
                    </label>
                  </div>
                </div>
              )}

              {section === "categories" && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-[15px] font-semibold">文件分类与自动归档</h3>
                    <div className="flex items-center gap-1.5">
                      <Input
                        value={newCatName}
                        onChange={(e) => setNewCatName(e.target.value)}
                        placeholder="新分类名称"
                        className="h-7 w-32 text-[12px]"
                      />
                      <Button variant="secondary" size="sm" onClick={handleAddCategory}>
                        <Plus className="h-3.5 w-3.5" />
                        新建
                      </Button>
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {draft.categories.map((cat) => (
                      <button
                        key={cat.key}
                        type="button"
                        onClick={() => setSelectedCatKey(cat.key)}
                        className={cn(
                          "rounded-md border px-2.5 py-1 text-[12px] transition-colors",
                          selectedCatKey === cat.key
                            ? "border-zinc-900 bg-zinc-900 text-white dark:border-zinc-100 dark:bg-zinc-100 dark:text-zinc-900"
                            : "border-black/[0.08] bg-black/[0.025] text-muted-foreground hover:text-foreground dark:border-white/[0.09] dark:bg-white/[0.04]"
                        )}
                      >
                        {cat.name}
                      </button>
                    ))}
                  </div>

                  {activeCategory && (
                    <div className="space-y-3 rounded-xl border border-black/[0.07] bg-black/[0.02] p-3.5 dark:border-white/[0.08] dark:bg-white/[0.025]">
                      <div className="flex items-center justify-between">
                        <span className="font-medium text-foreground">
                          编辑分类：{activeCategory.name}
                        </span>
                        {!activeCategory.builtin && (
                          <Button
                            variant="danger"
                            size="sm"
                            onClick={() => handleDeleteCategory(activeCategory.key)}
                          >
                            <Trash2 className="h-3 w-3" /> 删除分类
                          </Button>
                        )}
                      </div>
                      <div className="space-y-1">
                        <label className="text-muted-foreground">自动归类扩展名（空格分隔）</label>
                        <Input
                          disabled={activeCategory.key === "General"}
                          value={activeCategory.key === "General" ? "" : activeCategory.extensions}
                          onChange={(e) => updateActiveCategory({ extensions: e.target.value })}
                          placeholder={
                            activeCategory.key === "General"
                              ? "未匹配其他分类的文件默认归入此项"
                              : "如 zip rar 7z"
                          }
                        />
                      </div>
                      <div className="space-y-1">
                        <label className="text-muted-foreground">默认保存目录</label>
                        <div className="flex gap-1.5">
                          <Input
                            value={activeCategory.save_dir}
                            onChange={(e) => updateActiveCategory({ save_dir: e.target.value })}
                            className="font-mono text-[12px]"
                          />
                          <Button
                            variant="secondary"
                            onClick={() =>
                              pickDirectory(activeCategory.save_dir, (p) =>
                                updateActiveCategory({ save_dir: p })
                              )
                            }
                          >
                            浏览
                          </Button>
                        </div>
                      </div>
                      <label className="flex cursor-pointer items-center justify-between pt-1">
                        <span>记忆该分类上次使用的保存目录</span>
                        <Switch
                          checked={activeCategory.use_last_save_dir}
                          onCheckedChange={(v) => updateActiveCategory({ use_last_save_dir: v })}
                        />
                      </label>
                    </div>
                  )}

                  <div className="space-y-2.5 border-t border-black/[0.06] pt-3 dark:border-white/[0.07]">
                    <label className="flex cursor-pointer items-center justify-between">
                      <span>按分类自动归档到对应文件夹</span>
                      <Switch
                        checked={draft.auto_categorize_folders}
                        onCheckedChange={(v) => update("auto_categorize_folders", v)}
                      />
                    </label>
                    <label className="flex cursor-pointer items-center justify-between">
                      <span>使用服务器文件时间戳 (Last-Modified)</span>
                      <Switch
                        checked={draft.use_server_timestamp}
                        onCheckedChange={(v) => update("use_server_timestamp", v)}
                      />
                    </label>
                    <div className="space-y-1">
                      <label className="text-muted-foreground">临时下载块目录（留空则位于保存目录）</label>
                      <div className="flex gap-1.5">
                        <Input
                          value={draft.temp_dir}
                          onChange={(e) => update("temp_dir", e.target.value)}
                          placeholder="留空自动"
                          className="font-mono text-[12px]"
                        />
                        <Button
                          variant="secondary"
                          onClick={() => pickDirectory(draft.temp_dir, (p) => update("temp_dir", p))}
                        >
                          浏览
                        </Button>
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {section === "intercept" && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-[15px] font-semibold">浏览器接管与拦截规则</h3>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() =>
                        setExtText((draft.default_intercept_extensions || []).join(" "))
                      }
                    >
                      <RefreshCw className="h-3 w-3" /> 恢复默认后缀
                    </Button>
                  </div>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">自动接管文件后缀（空格或逗号分隔）</label>
                    <Textarea rows={3} value={extText} onChange={(e) => setExtText(e.target.value)} />
                  </div>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">排除域名（每行一个）</label>
                    <Textarea
                      rows={3}
                      value={domainsText}
                      onChange={(e) => setDomainsText(e.target.value)}
                    />
                  </div>
                  <div className="grid grid-cols-2 items-center gap-3">
                    <div className="space-y-1">
                      <label className="text-muted-foreground">最小接管大小 (MB，0 为不限)</label>
                      <Input
                        type="number"
                        step="0.5"
                        min={0}
                        value={draft.min_intercept_size_mb}
                        onChange={(e) =>
                          update("min_intercept_size_mb", Math.max(0, Number(e.target.value) || 0))
                        }
                        className="tabular-nums"
                      />
                    </div>
                    <label className="mt-4 flex cursor-pointer items-center justify-between">
                      <span>接管时弹出下载确认框</span>
                      <Switch
                        checked={draft.show_dialog_on_browser_capture}
                        onCheckedChange={(v) => update("show_dialog_on_browser_capture", v)}
                      />
                    </label>
                  </div>
                </div>
              )}

              {section === "network" && (
                <div className="space-y-4">
                  <h3 className="text-[15px] font-semibold">网络请求与媒体合并</h3>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">代理地址</label>
                    <Input
                      value={draft.proxy_url}
                      onChange={(e) => update("proxy_url", e.target.value)}
                      placeholder="http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">默认 User-Agent</label>
                    <Input
                      value={draft.user_agent}
                      onChange={(e) => update("user_agent", e.target.value)}
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1">
                      <label className="text-muted-foreground">失败重试次数</label>
                      <Input
                        type="number"
                        min={1}
                        max={50}
                        value={draft.retry_count}
                        onChange={(e) => update("retry_count", Number(e.target.value) || 5)}
                        className="tabular-nums"
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-muted-foreground">连接超时 (秒)</label>
                      <Input
                        type="number"
                        min={1}
                        max={600}
                        value={draft.connect_timeout_sec}
                        onChange={(e) => update("connect_timeout_sec", Number(e.target.value) || 20)}
                        className="tabular-nums"
                      />
                    </div>
                  </div>
                  <div className="space-y-1 border-t border-black/[0.06] pt-3 dark:border-white/[0.07]">
                    <label className="text-muted-foreground">FFmpeg 可执行文件路径（留空自动检测）</label>
                    <Input
                      value={draft.ffmpeg_path}
                      onChange={(e) => update("ffmpeg_path", e.target.value)}
                      placeholder="自动检测系统 PATH 中的 ffmpeg"
                      className="font-mono text-[12px]"
                    />
                    <div className="text-[11.5px] text-muted-foreground">
                      当前检测：{draft.ffmpeg_detected || "未检测到 FFmpeg"}
                    </div>
                  </div>
                </div>
              )}

              {section === "sound" && (
                <div className="space-y-4">
                  <h3 className="text-[15px] font-semibold">声音与桌面通知</h3>
                  <label className="flex cursor-pointer items-center justify-between">
                    <span>下载完成时显示系统通知</span>
                    <Switch
                      checked={draft.show_notifications}
                      onCheckedChange={(v) => update("show_notifications", v)}
                    />
                  </label>
                  <label className="flex cursor-pointer items-center justify-between">
                    <span>下载完成时播放提示音</span>
                    <Switch
                      checked={draft.play_sound_on_complete}
                      onCheckedChange={(v) => update("play_sound_on_complete", v)}
                    />
                  </label>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">自定义提示音路径 (.wav)</label>
                    <Input
                      value={draft.complete_sound_path}
                      onChange={(e) => update("complete_sound_path", e.target.value)}
                      placeholder="留空使用系统默认提示音"
                      className="font-mono text-[12px]"
                    />
                  </div>
                </div>
              )}

              {section === "gpt" && (
                <div className="space-y-3.5">
                  <div className="flex items-center justify-between">
                    <h3 className="text-[15px] font-semibold">GPT 智能模型配置</h3>
                    <Switch
                      checked={draft.gpt.enabled}
                      onCheckedChange={(v) => updateGpt("enabled", v)}
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1">
                      <label className="text-muted-foreground">服务提供商</label>
                      <select
                        value={draft.gpt.provider}
                        onChange={(e) => {
                          const key = e.target.value;
                          const preset = GPT_PRESETS.find((p) => p.key === key);
                          updateGpt("provider", key);
                          if (preset && preset.base) updateGpt("base_url", preset.base);
                          if (preset && preset.model) updateGpt("model", preset.model);
                        }}
                        className="flex h-8 w-full rounded-lg border border-black/[0.09] bg-white/80 px-2.5 text-[12.5px] dark:border-white/[0.1] dark:bg-zinc-900/70"
                      >
                        {GPT_PRESETS.map((p) => (
                          <option key={p.key} value={p.key}>
                            {p.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="space-y-1">
                      <label className="text-muted-foreground">Temperature</label>
                      <Input
                        type="number"
                        step="0.1"
                        min={0}
                        max={2}
                        value={draft.gpt.temperature}
                        onChange={(e) => updateGpt("temperature", Number(e.target.value) || 0.3)}
                        className="tabular-nums"
                      />
                    </div>
                  </div>

                  <div className="space-y-1">
                    <label className="text-muted-foreground">Base URL</label>
                    <Input
                      value={draft.gpt.base_url}
                      onChange={(e) => updateGpt("base_url", e.target.value)}
                      placeholder="https://api.openai.com/v1"
                    />
                  </div>

                  <div className="space-y-1">
                    <div className="flex items-center justify-between">
                      <label className="text-muted-foreground">API Key</label>
                      <button
                        type="button"
                        onClick={() => setShowKey((v) => !v)}
                        className="text-[11px] text-muted-foreground hover:text-foreground"
                      >
                        {showKey ? "隐藏" : "显示"}
                      </button>
                    </div>
                    <Input
                      type={showKey ? "text" : "password"}
                      value={draft.gpt.api_key}
                      onChange={(e) => updateGpt("api_key", e.target.value)}
                      placeholder="sk-..."
                    />
                  </div>

                  <div className="space-y-1">
                    <label className="text-muted-foreground">Model</label>
                    <div className="flex gap-1.5">
                      <Input
                        list="novaidm-gpt-models"
                        value={draft.gpt.model}
                        onChange={(e) => updateGpt("model", e.target.value)}
                      />
                      <datalist id="novaidm-gpt-models">
                        {models.map((m) => (
                          <option key={m} value={m} />
                        ))}
                      </datalist>
                      <Button variant="secondary" disabled={gptBusy} onClick={handleFetchModels}>
                        拉取列表
                      </Button>
                      <Button variant="secondary" disabled={gptBusy} onClick={handleTestGpt}>
                        {gptBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                        测试连接
                      </Button>
                    </div>
                    {gptStatus && (
                      <div className="pt-0.5 text-[11.5px] text-muted-foreground">{gptStatus}</div>
                    )}
                  </div>

                  <label className="flex cursor-pointer items-center justify-between">
                    <span>探测链接后自动使用 AI 命名</span>
                    <Switch
                      checked={draft.gpt.auto_ai_rename}
                      onCheckedChange={(v) => updateGpt("auto_ai_rename", v)}
                    />
                  </label>

                  <div className="space-y-1">
                    <label className="text-muted-foreground">System Prompt</label>
                    <Textarea
                      rows={3}
                      value={draft.gpt.system_prompt}
                      onChange={(e) => updateGpt("system_prompt", e.target.value)}
                    />
                  </div>
                </div>
              )}

              {section === "extension" && (
                <div className="space-y-4">
                  <h3 className="text-[15px] font-semibold">浏览器桥接服务</h3>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">本地监听端口（修改后重启生效）</label>
                    <Input
                      type="number"
                      min={1}
                      max={65535}
                      value={draft.bridge_port}
                      onChange={(e) => update("bridge_port", Number(e.target.value) || 17890)}
                      className="w-40 tabular-nums"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">API Token</label>
                    <div className="flex gap-1.5">
                      <Input readOnly type="password" value={draft.bridge_token} />
                      <Button
                        variant="secondary"
                        onClick={async () => {
                          await copyToClipboard(draft.bridge_token);
                          onNotify("已复制 API Token");
                        }}
                      >
                        <Copy className="h-3.5 w-3.5" /> 复制
                      </Button>
                    </div>
                  </div>
                </div>
              )}
            </div>

            <div className="flex items-center justify-between border-t border-black/[0.06] bg-black/[0.02] px-6 py-3 dark:border-white/[0.07] dark:bg-white/[0.025]">
              <span className="text-[11.5px] text-muted-foreground">
                保存后目录、限速、主题与 GPT 配置立即生效
              </span>
              <div className="flex gap-2">
                <Button variant="ghost" onClick={() => onOpenChange(false)}>
                  取消
                </Button>
                <Button variant="primary" disabled={saving} onClick={handleSave}>
                  {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  保存设置
                </Button>
              </div>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
