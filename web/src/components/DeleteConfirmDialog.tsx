import { useState } from "react";
import { Button, Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/primitives";

interface DeleteConfirmDialogProps {
  name: string;
  initialDeleteFile: boolean;
  onClose: () => void;
  onConfirm: (deleteFile: boolean) => Promise<void>;
}

export function DeleteConfirmDialog({ name, initialDeleteFile, onClose, onConfirm }: DeleteConfirmDialogProps) {
  const [deleteFile, setDeleteFile] = useState(initialDeleteFile);
  const [deleting, setDeleting] = useState(false);

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !deleting) onClose(); }}>
      <DialogContent className="max-w-[420px] space-y-4">
        <DialogTitle className="text-base font-semibold">确认删除</DialogTitle>
        <DialogDescription className="break-all pr-3 text-sm text-muted-foreground">
          {name}
        </DialogDescription>
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5 accent-blue-600" checked={deleteFile}
            disabled={deleting} onChange={(event) => setDeleteFile(event.target.checked)} />
          同时删除本地磁盘上的文件（无法撤销）
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" disabled={deleting} onClick={onClose}>取消</Button>
          <Button variant="primary" className="bg-red-600 hover:bg-red-700" disabled={deleting}
            onClick={async () => {
              setDeleting(true);
              try {
                await onConfirm(deleteFile);
              } finally {
                onClose();
              }
            }}
          >
            {deleting ? "正在删除…" : "确认删除"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
