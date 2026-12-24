import React from "react";
import { fireEvent, waitFor } from "@testing-library/react-native";
import { renderWithProviders } from "./_helpers";
import { WatchlistStar } from "../app/instrument/[symbol]";

// The star on a stock's page. A tap names the one stock to add or remove and
// the server applies it to its stored list. The app used to send its whole
// copy of the list back: tapped before the list had loaded, or after the
// server had answered a failed read with an empty list, that replaced every
// saved name with this one.

type Init = { method?: string } | undefined;

function serve(list: () => unknown, getOk = true) {
  const fetchMock = jest.fn((_url: string, init?: Init) => {
    if (init?.method === "POST") {
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve({ status: "saved", symbols: [] }),
      });
    }
    return Promise.resolve({
      ok: getOk,
      status: getOk ? 200 : 503,
      json: () => Promise.resolve(list()),
    });
  });
  (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
  return fetchMock;
}

// Generous waits: the whole suite runs in parallel and a slow worker must not
// fail a test that is only waiting for a mocked answer.
const WAIT = { timeout: 5000 };

function posts(fetchMock: jest.Mock) {
  return fetchMock.mock.calls
    .filter(([, init]) => (init as Init)?.method === "POST")
    .map(([url]) => new URL(String(url)));
}

describe("WatchlistStar", () => {
  it("adds a stock that is not in the list, by name", async () => {
    const fetchMock = serve(() => ["AAPL", "MSFT"]);
    const { getByTestId } = renderWithProviders(<WatchlistStar symbol="NVDA" />);
    // disabled until the list has loaded
    expect(getByTestId("watchlist-star").props.accessibilityState.disabled).toBe(true);
    await waitFor(
      () => expect(getByTestId("watchlist-star").props.accessibilityState.disabled).toBe(false),
      WAIT,
    );
    fireEvent.press(getByTestId("watchlist-star"));
    await waitFor(() => expect(posts(fetchMock).length).toBe(1), WAIT);
    const sent = posts(fetchMock)[0];
    expect(sent.pathname).toBe("/watchlist/server");
    expect(sent.searchParams.get("add")).toBe("NVDA");
    expect(sent.searchParams.has("symbols")).toBe(false);
    expect(sent.searchParams.has("remove")).toBe(false);
  });

  it("removes a stock that is in the list, by name", async () => {
    const fetchMock = serve(() => ["AAPL", "NVDA"]);
    const { findByText } = renderWithProviders(<WatchlistStar symbol="NVDA" />);
    fireEvent.press(await findByText("★", {}, WAIT));
    await waitFor(() => expect(posts(fetchMock).length).toBe(1), WAIT);
    const sent = posts(fetchMock)[0];
    expect(sent.searchParams.get("remove")).toBe("NVDA");
    expect(sent.searchParams.has("symbols")).toBe(false);
    expect(sent.searchParams.has("add")).toBe(false);
  });

  it("sends nothing while the list has not loaded", async () => {
    let release: (v: unknown) => void = () => {};
    const fetchMock = jest.fn(
      () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    );
    (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
    const { getByText } = renderWithProviders(<WatchlistStar symbol="NVDA" />);
    fireEvent.press(getByText("☆"));
    fireEvent.press(getByText("☆"));
    expect(fetchMock.mock.calls.length).toBe(1); // the list request only
    release({ ok: true, status: 200, json: () => Promise.resolve([]) });
  });

  it("sends nothing when the list could not be read", async () => {
    const fetchMock = serve(() => ({ detail: "The watchlist could not be read." }), false);
    const { getByTestId } = renderWithProviders(<WatchlistStar symbol="NVDA" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled(), WAIT);
    await new Promise((r) => setTimeout(r, 20));
    expect(getByTestId("watchlist-star").props.accessibilityState.disabled).toBe(true);
    fireEvent.press(getByTestId("watchlist-star"));
    await new Promise((r) => setTimeout(r, 20));
    expect(posts(fetchMock).length).toBe(0);
  });
});
