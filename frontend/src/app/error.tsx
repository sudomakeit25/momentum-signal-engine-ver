"use client";

import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";

/** Shown in place of a page that threw while rendering. Without it, one
 *  missing number in one widget replaced the whole app, sidebar included,
 *  with the framework's blank "Application error" screen. The layout around
 *  the page (sidebar, ticker bar) stays, and "Try again" renders the page
 *  afresh. */
export default function PageError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  const queryClient = useQueryClient();
  useEffect(() => {
    console.error(error);
  }, [error]);

  // When it was an answer from the server that made the page throw, drawing
  // the page again from the same kept answers throws again at once. The
  // answers are fetched afresh first.
  const tryAgain = () => {
    queryClient.resetQueries();
    reset();
  };

  return (
    <div role="alert" className="mx-auto mt-16 max-w-md rounded-lg border border-red-900 bg-red-950/40 p-6 text-center">
      <h2 className="text-base font-semibold text-red-200">This page could not be shown</h2>
      <p className="mt-2 text-sm text-red-300">
        Something on it failed while drawing. The rest of the app still works.
      </p>
      {error.message && (
        <p className="mt-2 break-words font-mono text-xs text-red-400/80">{error.message}</p>
      )}
      <button
        onClick={tryAgain}
        className="mt-4 rounded bg-red-900/60 px-3 py-1.5 text-sm text-red-100 hover:bg-red-900"
      >
        Try again
      </button>
    </div>
  );
}
