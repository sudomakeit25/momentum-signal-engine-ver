import React from "react";
import { FlatList, ScrollView } from "react-native";
import { act, fireEvent, waitFor } from "@testing-library/react-native";
import { mockFetchJson, renderWithProviders } from "./_helpers";
import WatchlistScreen from "../app/(tabs)/watchlist";

describe("WatchlistScreen", () => {
  it("renders symbols from /watchlist/server", async () => {
    mockFetchJson(["AAPL", "NVDA", "RKLB"]);
    const { findByText } = renderWithProviders(<WatchlistScreen />);
    expect(await findByText("AAPL")).toBeTruthy();
    expect(await findByText("NVDA")).toBeTruthy();
    expect(await findByText("RKLB")).toBeTruthy();
  });

  it("tapping the remove button drops the symbol optimistically", async () => {
    // Start with three symbols; after POST, watchlist fetch returns two
    let state = ["AAPL", "NVDA", "RKLB"];
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn(
      (_url: string, init?: { method?: string }) => {
        if (init?.method === "POST") {
          state = state.filter((s) => s !== "NVDA");
          return Promise.resolve({
            ok: true,
            status: 200,
            json: () =>
              Promise.resolve({ status: "saved", symbols: state }),
          });
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve(state),
        });
      },
    );
    const { findByText, getAllByText, queryByText } = renderWithProviders(
      <WatchlistScreen />,
    );
    await findByText("NVDA");
    // There's one ✕ per row; press the second one (next to NVDA)
    const removes = getAllByText("✕");
    expect(removes.length).toBe(3);
    fireEvent.press(removes[1]);
    // (the row leaves about 350 ms after the tap; the default 1 s wait failed on a busy machine)
    await waitFor(() => expect(queryByText("NVDA")).toBeNull(), { timeout: 5000 });
    // It names the stock to remove; the server takes it off its stored list.
    // (It used to send its whole copy of the list back.)
    const fetchMock = (global as unknown as { fetch: jest.Mock }).fetch;
    const posts = fetchMock.mock.calls
      .filter(([, init]) => init?.method === "POST")
      .map(([url]) => new URL(String(url)));
    expect(posts.length).toBe(1);
    expect(posts[0].pathname).toBe("/watchlist/server");
    expect(posts[0].searchParams.get("remove")).toBe("NVDA");
    expect(posts[0].searchParams.has("symbols")).toBe(false);
  });

  it("shows empty state when watchlist is empty", async () => {
    mockFetchJson([]);
    const { findByText } = renderWithProviders(<WatchlistScreen />);
    expect(
      await findByText(/No symbols watched yet/i),
    ).toBeTruthy();
  });

  it("shows error state on backend failure", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest
      .fn()
      .mockResolvedValue({ ok: false, status: 500, json: () => ({}) });
    const { findByText } = renderWithProviders(<WatchlistScreen />);
    expect(await findByText(/API error 500/i)).toBeTruthy();
  });
});

// Pulls, and a removal against a pull (from the phone review: none of these had a test).
describe("WatchlistScreen: pulls and removals", () => {
  const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));
  type UI = ReturnType<typeof renderWithProviders>;
  type Init = { method?: string } | undefined;
  const control = (ui: UI) => {
    const list = ui.UNSAFE_queryAllByType(FlatList)[0];
    if (list) return list.props.refreshControl;
    return ui.UNSAFE_queryAllByType(ScrollView).find((s) => s.props.refreshControl)!.props.refreshControl;
  };
  const ok = (body: unknown) => ({ ok: true, status: 200, json: () => Promise.resolve(body) });
  const setFetch = (impl: (url: string, init?: Init) => unknown) => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn(impl);
  };

  afterEach(() => jest.restoreAllMocks());

  it("the empty state can be pulled, and the pull finds a symbol added elsewhere", async () => {
    let list: string[] = [];
    setFetch(() => Promise.resolve(ok(list)));
    const ui = renderWithProviders(<WatchlistScreen />);
    await ui.findByText(/No symbols watched yet/);
    list = ["AMD"];
    await act(async () => { await control(ui).props.onRefresh(); });
    expect(await ui.findByText("AMD")).toBeTruthy();
    expect(ui.queryByText(/No symbols watched yet/)).toBeNull();
  });

  it("a failed pull keeps the list and says so, and the next good pull clears the line", async () => {
    let fail = false;
    setFetch(() => Promise.resolve(fail
      ? { ok: false, status: 503, json: () => Promise.resolve({ detail: "Waking up." }) }
      : ok(["AAPL", "NVDA"])));
    const ui = renderWithProviders(<WatchlistScreen />);
    await ui.findByText("NVDA");
    fail = true;
    await act(async () => { await control(ui).props.onRefresh(); });
    const said = await ui.findByText(/^Not refreshed: /);
    expect([said.props.children].flat().join("")).toBe("Not refreshed: Waking up. (API error 503)");
    expect(ui.getByText("AAPL")).toBeTruthy();
    expect(ui.getByText("NVDA")).toBeTruthy();
    fail = false;
    await act(async () => { await control(ui).props.onRefresh(); });
    // (the pull's result reaches the screen after the act above has ended: the default 1 s failed on a busy machine)
    await waitFor(() => expect(ui.queryByText(/Not refreshed/)).toBeNull(), { timeout: 5000 });
    expect(ui.getByText("NVDA")).toBeTruthy();
  });

  it("a removal during a pull: the pull's older answer does not bring the row back", async () => {
    let state = ["AAPL", "NVDA", "RKLB"];
    const held: (() => void)[] = [];
    let holdGets = false;
    setFetch((_url, init) => {
      if (init?.method === "POST") {
        state = state.filter((s) => s !== "NVDA");
        return Promise.resolve(ok({ status: "saved", symbols: state }));
      }
      if (holdGets) {
        const snapshot = [...state];                           // what the server had when this request was made
        return new Promise((res) => held.push(() => res(ok(snapshot))));
      }
      return Promise.resolve(ok([...state]));
    });
    const errors = jest.spyOn(console, "error").mockImplementation(() => {});
    const ui = renderWithProviders(<WatchlistScreen />);
    await ui.findByText("NVDA");
    holdGets = true;
    await act(async () => { void control(ui).props.onRefresh(); await pause(30); });
    fireEvent.press(ui.getAllByText("✕")[1]);
    await waitFor(() => expect(ui.queryByText("NVDA")).toBeNull(), { timeout: 5000 });
    holdGets = false;
    await act(async () => { held.forEach((release) => release()); await pause(100); });   // the old answer still has NVDA
    expect(ui.queryByText("NVDA")).toBeNull();
    expect(ui.getByText("AAPL")).toBeTruthy();
    expect(ui.getByText("RKLB")).toBeTruthy();
    expect(control(ui).props.refreshing).toBe(false);
    expect(errors).not.toHaveBeenCalled();
  });

  it("a pull while the removal is unanswered does not bring the row back, then or after", async () => {
    let state = ["AAPL", "NVDA", "RKLB"];
    let releasePost: () => void = () => {};
    let holdGets = false;
    setFetch((_url, init) => {
      if (init?.method === "POST") {
        return new Promise((res) => {
          releasePost = () => {
            state = state.filter((s) => s !== "NVDA");
            res(ok({ status: "saved", symbols: state }));
          };
        });
      }
      if (holdGets) return new Promise(() => {});
      return Promise.resolve(ok([...state]));
    });
    const ui = renderWithProviders(<WatchlistScreen />);
    await ui.findByText("NVDA");
    fireEvent.press(ui.getAllByText("✕")[1]);
    await waitFor(() => expect(ui.queryByText("NVDA")).toBeNull(), { timeout: 5000 });
    // the server has not answered the removal: its list still has NVDA, and the pull reads it
    await act(async () => { await control(ui).props.onRefresh(); await pause(30); });
    expect(ui.queryByText("NVDA")).toBeNull();
    expect(ui.getByText("AAPL")).toBeTruthy();
    // the removal is answered, and the request that follows it is slow: the server's answer is what shows
    holdGets = true;
    await act(async () => { releasePost(); await pause(100); });
    expect(ui.queryByText("NVDA")).toBeNull();
    expect(ui.getByText("AAPL")).toBeTruthy();
    expect(ui.getByText("RKLB")).toBeTruthy();
  });

  it("a removal the server refuses puts the row back", async () => {
    let posts = 0;
    setFetch((_url, init) => {
      if (init?.method === "POST") {
        posts += 1;
        return Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({ detail: "The watchlist is not available." }) });
      }
      return Promise.resolve(ok(["AAPL", "NVDA", "RKLB"]));
    });
    const ui = renderWithProviders(<WatchlistScreen />);
    await ui.findByText("NVDA");
    fireEvent.press(ui.getAllByText("✕")[1]);
    await waitFor(() => expect(posts).toBe(1), { timeout: 5000 });
    await act(async () => { await pause(150); });
    expect(ui.getByText("NVDA")).toBeTruthy();
    expect(ui.getAllByText("✕")).toHaveLength(3);
  });

  it("two removals in flight: each stays gone until its own answer, through a pull and the other's answer", async () => {
    let state = ["AAPL", "NVDA", "RKLB", "AMD"];
    const waiting: Record<string, () => void> = {};
    setFetch((url, init) => {
      if (init?.method === "POST") {
        const symbol = new URL(String(url)).searchParams.get("remove") as string;
        return new Promise((res) => {
          waiting[symbol] = () => {
            state = state.filter((s) => s !== symbol);
            res(ok({ status: "saved", symbols: state }));
          };
        });
      }
      return Promise.resolve(ok([...state]));
    });
    const ui = renderWithProviders(<WatchlistScreen />);
    await ui.findByText("AMD");
    fireEvent.press(ui.getAllByText("✕")[1]);                               // NVDA
    await waitFor(() => expect(ui.queryByText("NVDA")).toBeNull(), { timeout: 5000 });
    fireEvent.press(ui.getAllByText("✕")[1]);                               // RKLB, now the second row
    await waitFor(() => expect(ui.queryByText("RKLB")).toBeNull(), { timeout: 5000 });
    await waitFor(() => expect(Object.keys(waiting).sort()).toEqual(["NVDA", "RKLB"]), { timeout: 5000 });
    // neither is answered: the server still has all four, and a pull reads them
    await act(async () => { await control(ui).props.onRefresh(); await pause(40); });
    expect(ui.queryByText("NVDA")).toBeNull();
    expect(ui.queryByText("RKLB")).toBeNull();
    // NVDA's removal is answered; RKLB's is not, and the server's list still has it
    await act(async () => { waiting.NVDA(); await pause(100); });
    expect(ui.queryByText("NVDA")).toBeNull();
    expect(ui.queryByText("RKLB")).toBeNull();
    await act(async () => { waiting.RKLB(); await pause(100); });
    expect(ui.queryByText("RKLB")).toBeNull();
    expect(ui.getByText("AAPL")).toBeTruthy();
    expect(ui.getByText("AMD")).toBeTruthy();
    expect(ui.getAllByText("✕")).toHaveLength(2);
  });

  it("removing the last symbol shows the empty state, and a pull before the answer leaves it empty", async () => {
    let state = ["NVDA"];
    let releasePost: () => void = () => {};
    setFetch((_url, init) => {
      if (init?.method === "POST") {
        return new Promise((res) => {
          releasePost = () => { state = []; res(ok({ status: "saved", symbols: state })); };
        });
      }
      return Promise.resolve(ok([...state]));
    });
    const ui = renderWithProviders(<WatchlistScreen />);
    await ui.findByText("NVDA");
    fireEvent.press(ui.getAllByText("✕")[0]);
    await ui.findByText(/No symbols watched yet/, {}, { timeout: 5000 });
    await act(async () => { await control(ui).props.onRefresh(); await pause(40); });   // the server still has NVDA
    expect(ui.queryByText("NVDA")).toBeNull();
    expect(ui.getByText(/No symbols watched yet/)).toBeTruthy();
    await act(async () => { releasePost(); await pause(100); });
    expect(ui.queryByText("NVDA")).toBeNull();
    expect(ui.getByText(/No symbols watched yet/)).toBeTruthy();
  });
});
