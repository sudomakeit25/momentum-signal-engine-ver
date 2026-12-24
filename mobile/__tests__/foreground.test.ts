import { focusManager } from "@tanstack/react-query";
import { queryClient, wireForegroundRefetch } from "../src/lib/foreground";

describe("wireForegroundRefetch", () => {
  afterEach(() => focusManager.setFocused(undefined));

  function fakeAppState() {
    const listeners: ((state: string) => void)[] = [];
    let removed = 0;
    return {
      emit: (state: string) => listeners.forEach((l) => l(state)),
      removed: () => removed,
      addEventListener: (_type: "change", listener: (state: string) => void) => {
        listeners.push(listener);
        return { remove: () => { removed += 1; listeners.splice(listeners.indexOf(listener), 1); } };
      },
    };
  }

  it("tells react-query when the app leaves and returns to the foreground", () => {
    const app = fakeAppState();
    wireForegroundRefetch(app as never);
    app.emit("background");
    expect(focusManager.isFocused()).toBe(false);
    app.emit("active");
    expect(focusManager.isFocused()).toBe(true);
    app.emit("inactive");
    expect(focusManager.isFocused()).toBe(false);
  });

  it("asks again for what went stale when the app comes back", () => {
    const app = fakeAppState();
    wireForegroundRefetch(app as never);
    const seen: boolean[] = [];
    const off = focusManager.subscribe((focused) => seen.push(focused));
    app.emit("background");
    app.emit("active");
    off();
    expect(seen).toEqual([false, true]);       // react-query refetches stale queries on the change to true
  });

  it("unhooks itself", () => {
    const app = fakeAppState();
    const off = wireForegroundRefetch(app as never);
    off();
    expect(app.removed()).toBe(1);
    app.emit("background");
    expect(focusManager.isFocused()).not.toBe(false);
  });
});

describe("the app's query client", () => {
  it("asks again on focus for what has gone stale, and only that", () => {
    const options = queryClient.getDefaultOptions().queries;
    expect(options?.refetchOnWindowFocus).toBe(true);
    expect(options?.staleTime).toBe(2 * 60 * 1000);
  });

  it("refetches a stale query when the app returns, through the real client", async () => {
    const { QueryClient, QueryObserver } = require("@tanstack/react-query");
    const client = new QueryClient({ defaultOptions: queryClient.getDefaultOptions() });
    client.mount();                                 // what QueryClientProvider does: listen for focus
    let calls = 0;
    const observer = new QueryObserver(client, { queryKey: ["k"], queryFn: async () => ++calls, staleTime: 0 });
    const off = observer.subscribe(() => {});
    await new Promise((r) => setTimeout(r, 0));
    expect(calls).toBe(1);
    focusManager.setFocused(false);
    focusManager.setFocused(true);                 // what wireForegroundRefetch does on "active"
    await new Promise((r) => setTimeout(r, 0));
    expect(calls).toBe(2);
    off();
    client.unmount();
    client.clear();
  });
});
