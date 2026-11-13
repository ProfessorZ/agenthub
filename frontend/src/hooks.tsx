import { useMutation, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";

import type { Api } from "./api";

const ApiContext = createContext<Api | null>(null);

export const ApiProvider = ApiContext.Provider;

/** The API client for the signed-in board. */
export const useApi = (): Api => {
  const api = useContext(ApiContext);
  if (api === null) throw new Error("useApi must be used inside ApiProvider");
  return api;
};

/** How often the board re-reads the server; agents change it at any moment. */
export const REFRESH_MS = 4000;

/**
 * Run a write against the API and refresh everything on screen afterwards.
 *
 * Every write can ripple (answering a question requeues a task, logs an event
 * and sends a message), so all cached queries are refetched rather than
 * guessing which ones changed.
 *
 * @param action - The API call to perform.
 * @param onDone - Called after a successful write, for example to close a dialog.
 */
export const useAction = <Input,>(
  action: (input: Input) => Promise<unknown>,
  onDone?: () => void,
) => {
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: action,
    onSuccess: async () => {
      onDone?.();
      await queryClient.invalidateQueries();
    },
  });
  return {
    run: mutation.mutate,
    pending: mutation.isPending,
    error: mutation.error instanceof Error ? mutation.error.message : null,
  };
};

/** Re-render on an interval so relative times and lease bars keep moving. */
export const useNow = (intervalMs = 15_000): Date => {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return now;
};

interface ModalProps {
  title: string;
  onClose: () => void;
  /** "drawer" slides in from the right and is used for task detail. */
  variant?: "dialog" | "drawer";
  children: ReactNode;
}

/** A native modal dialog: focus trapping and Escape handling come for free. */
export const Modal = ({ title, onClose, variant = "dialog", children }: ModalProps) => {
  const ref = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog === null || dialog.open) return;
    opener.current = document.activeElement;
    dialog.showModal();
  }, []);
  useEffect(
    () => () => {
      // The dialog is removed rather than closed, so the browser does not
      // return focus by itself; keyboard users would be dropped at the top.
      const previous = opener.current;
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    },
    [],
  );
  return (
    <dialog
      ref={ref}
      className={variant}
      aria-label={title}
      onClose={onClose}
      onClick={(event) => {
        // A click on the backdrop lands on the dialog element itself.
        if (event.target === ref.current) onClose();
      }}
    >
      <div className="modal-body">
        <header className="modal-head">
          <h2>{title}</h2>
          <button type="button" className="quiet" onClick={onClose}>
            Close
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
};

/** Inline error text shown next to the control that failed. */
export const ErrorText = ({ message }: { message: string | null }) =>
  message === null ? null : (
    <p className="error" role="alert">
      {message}
    </p>
  );
