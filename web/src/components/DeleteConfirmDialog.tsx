import { useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Switch,
} from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

interface DeleteConfirmDialogProps {
  name: string;
  initialDeleteFile: boolean;
  onClose: () => void;
  onConfirm: (deleteFile: boolean) => Promise<void>;
}

export function DeleteConfirmDialog({
  name,
  initialDeleteFile,
  onClose,
  onConfirm,
}: DeleteConfirmDialogProps) {
  const [deleteFile, setDeleteFile] = useState(initialDeleteFile);
  const [deleting, setDeleting] = useState(false);

  const handleConfirm = async () => {
    if (deleting) return;
    setDeleting(true);
    try {
      await onConfirm(deleteFile);
    } finally {
      onClose();
    }
  };

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !deleting) onClose(); }}>
      <DialogContent className="max-w-[440px] overflow-hidden p-0">
        {/* Header */}
        <div className="flex items-start gap-3 border-b border-black/[0.06] px-5 py-4 pr-12 dark:border-white/[0.07]">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-red-500/10 text-red-600 dark:bg-red-500/15 dark:text-red-400">
            <Trash2 className="h-4 w-4" strokeWidth={1.7} />
          </span>
          <div className="min-w-0">
            <DialogTitle className="text-[15px] font-semibold tracking-tight text-foreground">
              确认删除
            </DialogTitle>
            <p className="mt-0.5 text-[12px] text-muted-foreground">
              将从任务列表中移除以下下载记录
            </p>
          </div>
        </div>

        {/* Body */}
        <div className="space-y-3.5 px-5 py-4">
          <div className="rounded-lg border border-black/[0.06] bg-black/[0.025] px-3.5 py-2.5 dark:border-white/[0.07] dark:bg-white/[0.035]">
            <DialogDescription className="max-h-24 overflow-y-auto break-all text-[12.5px] leading-relaxed text-foreground/90">
              {name}
            </DialogDescription>
          </div>

          <label
            className={cn(
              "flex cursor-pointer select-none items-center justify-between gap-3 rounded-lg border px-3.5 py-2.5 transition-colors",
              deleteFile
                ? "border-red-500/25 bg-red-500/[0.05] dark:border-red-500/30 dark:bg-red-500/[0.08]"
                : "border-black/[0.07] bg-black/[0.02] hover:bg-black/[0.035] dark:border-white/[0.08] dark:bg-white/[0.025] dark:hover:bg-white/[0.04]",
              deleting && "pointer-events-none opacity-60"
            )}
          >
            <div className="min-w-0">
              <div className="text-[12.5px] font-medium text-foreground">
                同时删除本地磁盘上的文件
              </div>
              <div
                className={cn(
                  "mt-0.5 text-[11.5px]",
                  deleteFile
                    ? "text-red-600 dark:text-red-400"
                    : "text-muted-foreground"
                )}
              >
                {deleteFile
                  ? "注意：已下载的本地文件将被永久删除，无法撤销"
                  : "未开启时仅移除列表记录，保留已下载文件"}
              </div>
            </div>
            <Switch
              checked={deleteFile}
              disabled={deleting}
              onCheckedChange={setDeleteFile}
            />
          </label>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-2 border-t border-black/[0.06] bg-black/[0.02] px-5 py-3 dark:border-white/[0.07] dark:bg-white/[0.025]">
          <Button variant="ghost" disabled={deleting} onClick={onClose}>
            取消
          </Button>
          <Button
            variant="danger"
            className="border-red-600/20 bg-red-600 text-white shadow-sm hover:bg-red-700 active:bg-red-800 dark:border-red-500/30 dark:bg-red-600 dark:text-white dark:hover:bg-red-500"
            disabled={deleting}
            onClick={() => void handleConfirm()}
          >
            {deleting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {deleting ? "正在删除…" : "确认删除"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
