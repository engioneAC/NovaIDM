import { useState } from "react";
import { Loader2 } from "lucide-react";
import { Button, Input } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import type { NativeMessagingStatus } from "@/types";

export function NativeMessagingPanel({
  status,
  onChange,
  onNotify,
}: {
  status: NativeMessagingStatus | undefined;
  onChange: (status: NativeMessagingStatus) => void;
  onNotify: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const register = async () => {
    setBusy(true);
    try {
      const result = await api.registerNativeMessaging();
      onChange(result);
      onNotify(result.chrome && result.edge ? "已为 Chrome 和 Edge 注册自动唤醒" : "浏览器自动唤醒注册未完成");
    } catch (error) {
      onNotify((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2 rounded-lg border border-black/[0.08] bg-black/[0.02] p-3 dark:border-white/[0.09] dark:bg-white/[0.03]">
      <div className="flex items-center justify-between gap-2">
        <div>
          <div className="font-medium text-foreground">Native Messaging 自动唤醒</div>
          <div className="text-[11.5px] text-muted-foreground">
            {status?.supported
              ? `Chrome ${status.chrome ? "已注册" : "未注册"} · Edge ${status.edge ? "已注册" : "未注册"}`
              : "Windows 桌面端可用"}
          </div>
        </div>
        <Button variant="secondary" disabled={busy || !status?.supported} onClick={() => void register()}>
          {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {status?.registered ? "重新注册" : "一键注册"}
        </Button>
      </div>
      <label className="block space-y-1 text-[11.5px] text-muted-foreground">
        <span>固定扩展 ID</span>
        <Input readOnly value={status?.extension_id || ""} className="font-mono text-[11.5px]" />
      </label>
    </div>
  );
}
