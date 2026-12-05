/**
 * Bridge to pywebview native Windows 11 Mica shell (`window.pywebview.api`).
 * Gracefully falls back when opened in a regular browser tab.
 */

export interface NativeDesktopApi {
  minimize: () => Promise<void>;
  toggle_maximize: () => Promise<boolean>;
  close: () => Promise<void>;
  resize_popup?: (width: number, height: number) => Promise<void>;
  show_main_window?: () => Promise<void>;
  is_maximized: () => Promise<boolean>;
  select_directory: (initialDir?: string) => Promise<string>;
  select_file: (title?: string, initialPath?: string, fileTypes?: string[]) => Promise<string>;
  open_path: (path: string) => Promise<boolean>;
  reveal_path: (filePath: string, fallbackDir?: string) => Promise<boolean>;
  open_extension_dir: () => Promise<boolean>;
  get_clipboard: () => Promise<string>;
  set_clipboard: (text: string) => Promise<boolean>;
  set_theme: (mode: "light" | "dark") => Promise<boolean>;
  get_platform_info: () => Promise<{
    is_desktop: boolean;
    mica_enabled: boolean;
    os_build: number;
  }>;
}

declare global {
  interface Window {
    pywebview?: {
      api?: NativeDesktopApi;
    };
    __NOVAIDM_DESKTOP__?: boolean;
  }
}

export function getNativeApi(): NativeDesktopApi | null {
  return window.pywebview?.api ?? null;
}

export function isDesktopShell(): boolean {
  return Boolean(window.__NOVAIDM_DESKTOP__ || window.pywebview?.api);
}

export async function copyToClipboard(text: string): Promise<boolean> {
  const native = getNativeApi();
  if (native?.set_clipboard) {
    try {
      return await native.set_clipboard(text);
    } catch {
      // fall through
    }
  }
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export async function readFromClipboard(): Promise<string> {
  const native = getNativeApi();
  if (native?.get_clipboard) {
    try {
      return (await native.get_clipboard()) || "";
    } catch {
      // fall through
    }
  }
  try {
    return (await navigator.clipboard.readText()) || "";
  } catch {
    return "";
  }
}

export async function syncNativeTheme(resolved: "light" | "dark"): Promise<void> {
  const native = getNativeApi();
  if (native?.set_theme) {
    try {
      await native.set_theme(resolved);
    } catch {
      // ignore
    }
  }
}
