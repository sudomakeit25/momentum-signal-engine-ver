import React from "react";
import { Alert } from "react-native";
import { fireEvent, waitFor } from "@testing-library/react-native";
import { renderWithProviders } from "./_helpers";
import JournalScreen from "../app/journal";

// The rows and the statistics as the server sends them (src/journal/trade_journal.py).
const OPEN_TRADE = {
  id: "t1", symbol: "AAPL", side: "buy", shares: 10, entry_price: 150, stop_loss: 145, target: 165,
  setup_type: "breakout", notes: "", status: "open", entry_date: "2026-12-20T15:00:00", exit_date: null,
  exit_price: null, pnl: null, r_multiple: null,
};
const STATS = { total_trades: 3, open_trades: 1, closed_trades: 2, win_rate: 50, avg_r_multiple: 0.7, total_pnl: 120.5 };

let stats: object = STATS;
let posts: string[] = [];

function install(closeAnswer: { ok: boolean; status: number; body: unknown } = { ok: true, status: 200, body: { status: "closed", pnl: 23 } }) {
  posts = [];
  (global as unknown as { fetch: jest.Mock }).fetch = jest.fn((url: string, init?: { method?: string }) => {
    const u = String(url);
    if (init?.method === "POST") {
      posts.push(u);
      return Promise.resolve({ ok: closeAnswer.ok, status: closeAnswer.status, json: () => Promise.resolve(closeAnswer.body) });
    }
    const body = u.includes("/journal/stats") ? stats : u.includes("/journal/trades") ? [OPEN_TRADE] : [];
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  });
}

describe("JournalScreen", () => {
  let alert: jest.SpyInstance;
  beforeEach(() => {
    stats = STATS;
    install();
    alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
  });
  afterEach(() => alert.mockRestore());

  it("shows the average R the server sends (it read a field that is never sent)", async () => {
    const { findByText, getByText } = renderWithProviders(<JournalScreen />);
    expect(await findByText("0.70")).toBeTruthy();          // avg_r_multiple
    expect(getByText("50.0%")).toBeTruthy();
  });

  it("shows no win rate when nothing is closed", async () => {
    stats = { total_trades: 1, open_trades: 1, closed_trades: 0, win_rate: 0, avg_r_multiple: 0, total_pnl: 0 };
    const { findByText, queryByText } = renderWithProviders(<JournalScreen />);
    expect(await findByText("1 / 0")).toBeTruthy();
    expect(queryByText("0.0%")).toBeNull();
  });

  it("says when the journal could not be loaded, and loads it on Try again", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn(() =>
      Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({ detail: "The journal could not be read just now." }) }));
    const ui = renderWithProviders(<JournalScreen />);
    expect(await ui.findByText(/The journal could not be loaded: The journal could not be read just now\./)).toBeTruthy();
    expect(ui.queryByText(/No trades yet/)).toBeNull();
    install();
    fireEvent.press(ui.getByText("Try again"));
    expect(await ui.findByText("Close Trade")).toBeTruthy();
  });

  async function openCloseDialog(ui: ReturnType<typeof renderWithProviders>, typed: string) {
    fireEvent.press(await ui.findByText("Close Trade"));
    fireEvent.changeText(await ui.findByPlaceholderText("0.00"), typed);
    fireEvent.press(ui.getAllByText(/^Close$/).pop()!);
  }

  it("closes at the price typed with a comma (it was closed at the whole number)", async () => {
    const ui = renderWithProviders(<JournalScreen />);
    await openCloseDialog(ui, "152,30");
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toContain("/journal/trades/t1/close");
    expect(posts[0]).toContain("exit_price=152.3");
  });

  it("refuses a price that is not a number, and sends nothing", async () => {
    const ui = renderWithProviders(<JournalScreen />);
    await openCloseDialog(ui, "abc");
    await waitFor(() => expect(alert).toHaveBeenCalledWith("Close failed", "Enter the exit price as a number."));
    expect(posts).toHaveLength(0);
  });

  it("says when the trade is not there any more, with the server's words", async () => {
    install({ ok: false, status: 404, body: { detail: "Trade not found." } });
    const ui = renderWithProviders(<JournalScreen />);
    await openCloseDialog(ui, "152.30");
    await waitFor(() => expect(alert).toHaveBeenCalledWith("Close failed", "Trade not found. (API error 404)"));
  });
});
