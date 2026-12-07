"use client";

import { useEffect, useRef } from "react";
import { X } from "lucide-react";

interface ModalDialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
}

export function ModalDialog({ open, onClose, title, children }: ModalDialogProps) {
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-labelledby="modal-title"
      closedby="any"
      onClose={() => {
        if (ref.current) ref.current.returnValue = "";
        onClose();
      }}
    >
      <div className="flex items-center justify-between px-5 py-3.5 border-b border-[var(--border-subtle)]">
        <h1 id="modal-title" className="text-base font-semibold">
          {title}
        </h1>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close dialog"
          className="p-1.5 rounded-md hover:bg-[var(--bg-muted)] transition"
        >
          <X className="w-4 h-4" />
        </button>
      </div>
      <div className="p-5 max-h-[80vh] overflow-y-auto">{children}</div>
    </dialog>
  );
}
