import React from "react";
import { fireEvent } from "@testing-library/react-native";
import { mockFetchJson, renderWithProviders } from "./_helpers";
import AlertsScreen from "../app/alerts";

describe("AlertsScreen", () => {
  it("renders alert history with enriched P&L", async () => {
    mockFetchJson([
      {
        symbol: "NVDA",
        action: "BUY",
        setup_type: "momentum_breakout",
        entry: 200,
        target: 215,
        stop_loss: 195,
        confidence: 0.8,
        // the row as the server stores it: `timestamp`, UTC with its zone
        timestamp: "2026-04-15T19:30:00.123456+00:00",
        telegram_sent: true,
        sms_sent: false,
        webhook_sent: false,
        current_price: 210.5,
        pnl_pct: 5.25,
        pnl_direction: "profit",
      },
    ]);
    const { findByText } = renderWithProviders(<AlertsScreen />);
    expect(await findByText("NVDA")).toBeTruthy();
    expect(await findByText("BUY")).toBeTruthy();
    expect(await findByText(/momentum breakout/i)).toBeTruthy();
    expect(await findByText(/\+5\.25%/)).toBeTruthy();
    // when it was sent, in New York time: no alert used to show a time at all
    expect(await findByText(/Apr 15, 3:30 PM ET/)).toBeTruthy();
  });

  it("says when the history could not be loaded, and asks again on a tap", async () => {
    const failing = mockFetchJson({ detail: "Could not read the alert history." }, false, 503);
    const { findByText, queryByText } = renderWithProviders(<AlertsScreen />);
    expect(await findByText(/could not be loaded/i)).toBeTruthy();
    expect(await findByText(/Could not read the alert history/)).toBeTruthy();
    expect(queryByText(/No alerts have been dispatched/i)).toBeNull();
    expect(failing).toHaveBeenCalledTimes(1);
    mockFetchJson([{ symbol: "AMD", action: "BUY", entry: 100, timestamp: "2026-04-15T19:30:00+00:00" }]);
    fireEvent.press(await findByText("Try again"));
    expect(await findByText("AMD")).toBeTruthy();
  });

  it("shows a webhook alert, which has no setup", async () => {
    mockFetchJson([
      { symbol: "TSLA", action: "SELL", entry: 400, confidence: 0, current_price: 390, pnl_pct: 2.5, pnl_direction: "profit" },
    ]);
    const { findByText } = renderWithProviders(<AlertsScreen />);
    expect(await findByText("TSLA")).toBeTruthy();
    expect(await findByText(/\+2\.50%/)).toBeTruthy();
  });

  it("shows the empty state when no alerts", async () => {
    mockFetchJson([]);
    const { findByText } = renderWithProviders(<AlertsScreen />);
    expect(await findByText(/No alerts have been dispatched/i)).toBeTruthy();
  });
});
