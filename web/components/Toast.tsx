"use client";

import { useCallback, useState } from "react";

export interface ToastState {
  text: string;
  bad?: boolean;
}

/** A small message at the bottom of the screen for a few seconds. */
export function useToast(): [ToastState | null, (text: string, bad?: boolean) => void] {
  const [toast, setToast] = useState<ToastState | null>(null);
  const show = useCallback((text: string, bad = false) => {
    setToast({ text, bad });
    setTimeout(() => setToast((t) => (t?.text === text ? null : t)), bad ? 6000 : 3000);
  }, []);
  return [toast, show];
}

export function Toast({ toast }: { toast: ToastState | null }) {
  if (!toast) return null;
  return (
    <div className={`toast ${toast.bad ? "bad" : ""}`} role="status">
      {toast.text}
    </div>
  );
}
