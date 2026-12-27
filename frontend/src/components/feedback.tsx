"use client";

import { useMutation } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { sendFeedback } from "@/lib/api";

/** A quiet link at the bottom of the page that opens a small feedback window. */
export function Feedback() {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const save = useMutation({
    mutationFn: sendFeedback,
    // If saving fails, the text stays so it can be sent again.
    onSuccess: () => setMessage(""),
  });

  function open() {
    if (!save.isPending) save.reset();
    dialog.current?.showModal();
  }

  function submit(event: React.SyntheticEvent) {
    event.preventDefault();
    if (!save.isPending) save.mutate({ message, name: name.trim() || null });
  }

  const close = (
    <button type="button" className="button" onClick={() => dialog.current?.close()}>
      Close
    </button>
  );

  return (
    <footer className="mt-10 text-center">
      <button
        type="button"
        onClick={open}
        className="cursor-pointer text-xs text-muted hover:underline"
      >
        Feedback
      </button>
      <dialog
        ref={dialog}
        aria-labelledby={`${id}-title`}
        className="m-auto w-[calc(100%-2rem)] max-w-sm rounded-xl border border-line bg-card p-5 text-left text-ink backdrop:bg-black/40"
      >
        <h2 id={`${id}-title`} className="mb-4 text-lg font-medium">
          Feedback
        </h2>
        {save.isSuccess ? (
          <>
            <p role="status" className="mb-4 text-sm">
              Thanks, your feedback is saved.
            </p>
            <div className="flex justify-end">{close}</div>
          </>
        ) : (
          <form onSubmit={submit}>
            <label htmlFor={`${id}-name`} className="mb-1 block text-sm text-muted">
              Name (optional)
            </label>
            <input
              id={`${id}-name`}
              className="field mb-4"
              value={name}
              maxLength={100}
              autoComplete="name"
              onChange={(event) => setName(event.target.value)}
            />
            <label htmlFor={`${id}-message`} className="mb-1 block text-sm text-muted">
              Your feedback
            </label>
            <textarea
              id={`${id}-message`}
              className="field h-32 resize-y py-2"
              value={message}
              maxLength={2000}
              required
              onChange={(event) => setMessage(event.target.value)}
            />
            {save.isError && (
              <p role="alert" className="mt-3 rounded-lg bg-bad-soft px-3 py-2 text-sm text-bad">
                {save.error.message}
              </p>
            )}
            <div className="mt-4 flex justify-end gap-2">
              {close}
              <button
                type="submit"
                disabled={save.isPending || !message.trim()}
                className="button border-ink bg-ink text-card hover:bg-ink disabled:cursor-default disabled:opacity-50"
              >
                {save.isPending ? "Saving…" : "Save"}
              </button>
            </div>
          </form>
        )}
      </dialog>
    </footer>
  );
}
