import React from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowDownToLine, Link2, X } from "lucide-react";
import { Button } from "@/components/ui/primitives";

interface ClipboardToastProps {
  url: string | null;
  onDownload: (url: string) => void;
  onDismiss: () => void;
}

export function ClipboardToast({ url, onDownload, onDismiss }: ClipboardToastProps) {
  return (
    <AnimatePresence>
      {url && (
        <motion.div
          initial={{ opacity: 0, y: 12, scale: 0.97 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: 8, scale: 0.97 }}
          transition={{ duration: 0.18, ease: "easeOut" }}
          className="mica-popover fixed bottom-5 right-5 z-40 flex max-w-[400px] items-center gap-3 rounded-xl px-3.5 py-2.5"
        >
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-500/10 text-blue-600 dark:text-blue-400">
            <Link2 className="h-4 w-4" strokeWidth={1.7} />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[12px] font-medium text-foreground">检测到剪贴板下载链接</div>
            <div className="truncate font-mono text-[11px] text-muted-foreground">{url}</div>
          </div>
          <Button variant="primary" size="sm" onClick={() => onDownload(url)}>
            <ArrowDownToLine className="h-3.5 w-3.5" strokeWidth={1.8} />
            下载
          </Button>
          <button
            type="button"
            onClick={onDismiss}
            aria-label="忽略"
            className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-black/[0.06] dark:hover:bg-white/[0.08]"
          >
            <X className="h-3.5 w-3.5" strokeWidth={1.7} />
          </button>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
