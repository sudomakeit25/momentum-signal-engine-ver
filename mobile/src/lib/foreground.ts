// Ask again when the app comes back to the foreground.
//
// The tab screens stay mounted, focus refetching was switched off, and
// nothing told react-query about the app's state, so after the first load
// nothing triggered another: on Tuesday afternoon the Market tab opened on
// Monday still listed Monday's signals and "tonight's picks", with no date.
import { focusManager, QueryClient } from "@tanstack/react-query";
import { AppState, type AppStateStatus } from "react-native";

type AppStateLike = {
  addEventListener: (type: "change", listener: (state: AppStateStatus) => void) => { remove: () => void };
};

/** Tell react-query when the app is in front. Queries that have gone stale
 *  are then asked again on return. Returns the function that unhooks it. */
export function wireForegroundRefetch(appState: AppStateLike = AppState): () => void {
  const sub = appState.addEventListener("change", (state) => {
    focusManager.setFocused(state === "active");
  });
  return () => sub.remove();
}

/** The app's one query client. */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 2 * 60 * 1000,
      retry: 1,
      // "window focus" on a phone is the app coming back to the foreground
      // (wireForegroundRefetch above): what has gone stale is asked again
      // then. It was switched off, so nothing ever reloaded.
      refetchOnWindowFocus: true,
    },
  },
});
