import { Copy, FolderOpen, Puzzle } from "lucide-react";
import { NativeMessagingPanel } from "@/components/NativeMessagingPanel";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { copyToClipboard, getNativeApi } from "@/lib/native";
import type { AppConfig, NativeMessagingStatus } from "@/types";
import { cn } from "@/lib/utils";

interface ExtensionModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  config: AppConfig | null;
  onNativeMessagingChange: (status: NativeMessagingStatus) => void;
  bridgeOnline: boolean;
  onNotify: (msg: string) => void;
}

export function ExtensionModal({
  open,
  onOpenChange,
  config,
  onNativeMessagingChange,
  bridgeOnline,
  onNotify,
}: ExtensionModalProps) {
  const extDir = config?.extension_dir || "extension/";

  const handleOpenExtDir = async () => {
    const native = getNativeApi();
    if (native?.open_extension_dir) {
      const ok = await native.open_extension_dir();
      if (!ok) onNotify("无法打开扩展目录");
    } else {
      await copyToClipboard(extDir);
      onNotify("已复制扩展目录路径");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[540px] p-0 overflow-hidden">
        <div className="border-b border-black/[0.06] px-5 py-4 dark:border-white/[0.07]">
          <div className="flex items-center gap-2">
            <Puzzle className="h-4 w-4 text-muted-foreground" strokeWidth={1.6} />
            <DialogTitle className="text-[15px] font-semibold tracking-tight">
              Chrome / Edge 浏览器扩展
            </DialogTitle>
          </div>
          <DialogDescription className="mt-0.5 text-[12px] text-muted-foreground">
            自动接管浏览器下载并嗅探网页 MP4 / M3U8 / DASH 音视频流
          </DialogDescription>
        </div>

        <div className="space-y-4 px-5 py-4 text-[12.5px]">
          <div className="flex items-center justify-between rounded-lg border border-black/[0.07] bg-black/[0.025] px-3.5 py-2.5 dark:border-white/[0.08] dark:bg-white/[0.035]">
            <div className="flex items-center gap-2">
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  bridgeOnline ? "bg-emerald-500" : "bg-rose-500"
                )}
              />
              <span className="font-medium text-foreground">
                本地桥接 · {bridgeOnline ? "正在监听" : "未连接"}
              </span>
            </div>
            <span className="font-mono text-[11.5px] text-muted-foreground tabular-nums">
              {config?.bridge_host || "127.0.0.1"}:{config?.bridge_port || 17890}
            </span>
          </div>

          <ol className="space-y-1.5 pl-4 text-muted-foreground list-decimal">
            <li>在 Chrome 打开 <code className="rounded bg-black/[0.06] px-1 py-0.5 font-mono text-[11.5px] dark:bg-white/[0.1]">chrome://extensions</code>，或在 Edge 打开 <code className="rounded bg-black/[0.06] px-1 py-0.5 font-mono text-[11.5px] dark:bg-white/[0.1]">edge://extensions</code>。</li>
            <li>开启右上角「开发者模式」，点击「加载已解压的扩展程序」。</li>
            <li>选择下方扩展目录。安装后点击扩展中的「唤醒并连接」即可同步连接信息。</li>
          </ol>

          <NativeMessagingPanel
            status={config?.native_messaging_status}
            onChange={onNativeMessagingChange}
            onNotify={onNotify}
          />

          <div className="space-y-1.5">
            <label className="text-[11.5px] font-medium text-muted-foreground">扩展程序目录</label>
            <div className="flex gap-1.5">
              <Input readOnly value={extDir} className="font-mono text-[11.5px]" />
              <Button
                variant="secondary"
                onClick={async () => {
                  await copyToClipboard(extDir);
                  onNotify("已复制扩展目录路径");
                }}
              >
                <Copy className="h-3.5 w-3.5" strokeWidth={1.6} />
              </Button>
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-[11.5px] font-medium text-muted-foreground">API Token</label>
            <div className="flex gap-1.5">
              <Input
                readOnly
                type="password"
                value={config?.bridge_token || ""}
                className="font-mono text-[11.5px]"
              />
              <Button
                variant="secondary"
                onClick={async () => {
                  await copyToClipboard(config?.bridge_token || "");
                  onNotify("已复制 API Token");
                }}
              >
                <Copy className="h-3.5 w-3.5" strokeWidth={1.6} />
                复制
              </Button>
            </div>
          </div>
        </div>

        <div className="flex items-center justify-between border-t border-black/[0.06] bg-black/[0.02] px-5 py-3 dark:border-white/[0.07] dark:bg-white/[0.025]">
          <Button variant="primary" onClick={handleOpenExtDir}>
            <FolderOpen className="h-3.5 w-3.5" strokeWidth={1.6} />
            打开扩展目录
          </Button>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
