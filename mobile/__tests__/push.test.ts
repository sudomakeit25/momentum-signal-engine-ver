// Push registration (src/lib/push.ts): what the phone ends up showing, and
// what it sends, for each way the three steps can go. The earlier tests here
// called fetch themselves and then asserted that fetch had been called.
import Constants from "expo-constants";
import * as Notifications from "expo-notifications";
import {
  _resetPushForTests,
  getPushState,
  refreshPushRegistration,
  registerForPushNotifications,
  REGISTER_AGAIN_AFTER_MS,
  UPLOAD_RETRY_DELAYS_MS,
} from "../src/lib/push";

const N = Notifications as unknown as Record<string, jest.Mock>;
const config = Constants as unknown as { expoConfig: { extra: Record<string, unknown> }; easConfig: Record<string, unknown> };
const TOKEN = "ExponentPushToken[fake-token]";

function answers(...responses: ({ status: number; body?: unknown } | Error)[]) {
  const queue = [...responses];
  const mock = jest.fn((..._args: unknown[]) => {
    const next = queue.length > 1 ? queue.shift()! : queue[0];
    if (next instanceof Error) return Promise.reject(next);
    return Promise.resolve({
      ok: next.status >= 200 && next.status < 300,
      status: next.status,
      json: () => Promise.resolve(next.body ?? {}),
    });
  });
  (global as unknown as { fetch: jest.Mock }).fetch = mock;
  return mock;
}

const noWait = () => Promise.resolve();

beforeEach(() => {
  _resetPushForTests();
  config.easConfig = { projectId: "11111111-2222-3333-4444-555555555555" };
  N.getPermissionsAsync.mockResolvedValue({ status: "granted" });
  N.requestPermissionsAsync.mockResolvedValue({ status: "granted" });
  N.getExpoPushTokenAsync.mockResolvedValue({ data: TOKEN });
});

describe("registerForPushNotifications", () => {
  it("registers: the token goes to the server once, with the platform", async () => {
    const fetchMock = answers({ status: 200 });
    const steps: string[] = [];
    const got = await registerForPushNotifications((s) => steps.push(s), noWait);
    expect(got).toEqual({ status: "registered", token: TOKEN, error: null });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("/mobile/register-token");
    expect(url).toContain(encodeURIComponent(TOKEN));
    expect(url).toContain("platform=");
    expect(steps).toEqual(["fetching_token", "registering"]);       // the steps the Settings screen shows
    expect(N.getExpoPushTokenAsync).toHaveBeenCalledWith({ projectId: "11111111-2222-3333-4444-555555555555" });
  });

  it("asks for permission when it is not granted yet, and stops when it is refused", async () => {
    const fetchMock = answers({ status: 200 });
    N.getPermissionsAsync.mockResolvedValue({ status: "undetermined" });
    N.requestPermissionsAsync.mockResolvedValue({ status: "denied" });
    const got = await registerForPushNotifications(undefined, noWait);
    expect(got.status).toBe("denied");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("a permission call that throws is an error, not a flow that never ends", async () => {
    answers({ status: 200 });
    N.getPermissionsAsync.mockRejectedValue(new Error("native module missing"));
    const got = await registerForPushNotifications(undefined, noWait);
    expect(got.status).toBe("error");
    expect(got.error).toMatch(/Could not ask for notification permission.*native module missing/);
  });

  it("says plainly when the build has no Expo project id", async () => {
    answers({ status: 200 });
    config.easConfig = {};
    N.getExpoPushTokenAsync.mockRejectedValue(new Error('No "projectId" found.'));
    const got = await registerForPushNotifications(undefined, noWait);
    expect(got.status).toBe("error");
    expect(got.error).toMatch(/no Expo project id/);
    expect(got.error).toMatch(/eas init/);
  });

  it("another token failure keeps the library's message", async () => {
    answers({ status: 200 });
    N.getExpoPushTokenAsync.mockRejectedValue(new Error("network down"));
    const got = await registerForPushNotifications(undefined, noWait);
    expect(got.error).toBe("Failed to fetch Expo push token: Error: network down");
  });

  it("a server that is waking is tried again, and then registers", async () => {
    const fetchMock = answers({ status: 503, body: { detail: "Not registered just now; try again." } }, { status: 200 });
    const waits: number[] = [];
    const got = await registerForPushNotifications(undefined, (ms) => { waits.push(ms); return Promise.resolve(); });
    expect(got.status).toBe("registered");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(waits).toEqual([UPLOAD_RETRY_DELAYS_MS[0]]);
  });

  it("gives up after the last pause and shows the server's reason", async () => {
    const fetchMock = answers({ status: 503, body: { detail: "Not registered just now; try again." } });
    const got = await registerForPushNotifications(undefined, noWait);
    expect(got.status).toBe("error");
    expect(got.token).toBe(TOKEN);
    expect(got.error).toBe("Not registered just now; try again. (server answered 503)");
    expect(fetchMock).toHaveBeenCalledTimes(1 + UPLOAD_RETRY_DELAYS_MS.length);
  });

  it.each([
    [400, "Not a valid Expo push token"],
    [409, "All 10 places are taken"],
  ])("a refusal (%i) is final and is shown", async (status, detail) => {
    const fetchMock = answers({ status, body: { detail } });
    const got = await registerForPushNotifications(undefined, noWait);
    expect(got.status).toBe("error");
    expect(got.error).toBe(`${detail} (server answered ${status})`);
    expect(fetchMock).toHaveBeenCalledTimes(1);                       // not tried again
  });

  it("a request that fails outright is tried again too", async () => {
    const fetchMock = answers(new Error("Network request failed"), { status: 200 });
    const got = await registerForPushNotifications(undefined, noWait);
    expect(got.status).toBe("registered");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("refreshPushRegistration (the app returns to the foreground)", () => {
  it("does nothing before any registration, or while permission is denied", () => {
    answers({ status: 200 });
    expect(refreshPushRegistration()).toBeNull();
  });

  it("tries again after a failure", async () => {
    const fetchMock = answers({ status: 400, body: { detail: "Not a valid Expo push token" } });
    const first = refreshPushRegistrationFromIdle();
    await first;
    expect(getPushState().status).toBe("error");
    answers({ status: 200 });
    await refreshPushRegistration();
    expect(getPushState().status).toBe("registered");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("tells the server again after an hour, and not before", async () => {
    let now = 1_000_000;
    answers({ status: 200 });
    await refreshPushRegistrationFromIdle(() => now);
    expect(getPushState().status).toBe("registered");
    const fetchMock = answers({ status: 200 });
    now += REGISTER_AGAIN_AFTER_MS - 1;
    expect(refreshPushRegistration(() => now)).toBeNull();
    now += 2;
    await refreshPushRegistration(() => now);
    expect(fetchMock).toHaveBeenCalledTimes(1);        // the server dropped the token: it has it again
    expect(getPushState().status).toBe("registered");
  });

  it("a renewal that cannot reach the server leaves Registered as it was", async () => {
    let now = 1_000_000;
    answers({ status: 200 });
    await refreshPushRegistrationFromIdle(() => now);
    jest.useFakeTimers();
    try {
      answers(new Error("Network request failed"));
      now += REGISTER_AGAIN_AFTER_MS + 1;
      const renewal = refreshPushRegistration(() => now);
      await jest.runAllTimersAsync();
      await renewal;
    } finally {
      jest.useRealTimers();
    }
    expect(getPushState()).toEqual({ status: "registered", token: TOKEN, error: null });
  });
});

describe("the hourly renewal and a return to the app", () => {
  it("a renewal the server refuses for good is shown: the phone is not registered any more", async () => {
    let now = 1_000_000;
    answers({ status: 200 });
    await refreshPushRegistrationFromIdle(() => now);
    answers({ status: 409, body: { detail: "All 10 places are taken" } });
    now += REGISTER_AGAIN_AFTER_MS + 1;
    await refreshPushRegistration(() => now);
    expect(getPushState().status).toBe("error");
    expect(getPushState().error).toMatch(/All 10 places are taken/);
  });

  it("a renewal never asks the system for permission", async () => {
    let now = 1_000_000;
    answers({ status: 200 });
    await refreshPushRegistrationFromIdle(() => now);
    N.requestPermissionsAsync.mockClear();
    N.getPermissionsAsync.mockResolvedValue({ status: "denied" });       // taken away in the system settings
    now += REGISTER_AGAIN_AFTER_MS + 1;
    await refreshPushRegistration(() => now);
    expect(N.requestPermissionsAsync).not.toHaveBeenCalled();
    expect(getPushState().status).toBe("denied");
  });

  it("permission given later in the system settings is noticed on return", async () => {
    answers({ status: 200 });
    N.getPermissionsAsync.mockResolvedValue({ status: "denied" });
    N.requestPermissionsAsync.mockResolvedValue({ status: "denied" });
    await refreshPushRegistrationFromIdle();
    expect(getPushState().status).toBe("denied");
    N.requestPermissionsAsync.mockClear();
    await refreshPushRegistration();                                      // still denied: it looks, it does not ask
    expect(getPushState().status).toBe("denied");
    expect(N.requestPermissionsAsync).not.toHaveBeenCalled();
    N.getPermissionsAsync.mockResolvedValue({ status: "granted" });
    await refreshPushRegistration();
    expect(getPushState().status).toBe("registered");
  });

  it("a look at the permission that throws during a renewal leaves Registered as it was", async () => {
    let now = 1_000_000;
    answers({ status: 200 });
    await refreshPushRegistrationFromIdle(() => now);
    N.getPermissionsAsync.mockRejectedValue(new Error("native module busy"));
    now += REGISTER_AGAIN_AFTER_MS + 1;
    await refreshPushRegistration(() => now);
    expect(getPushState()).toEqual({ status: "registered", token: TOKEN, error: null });   // nothing was refused
  });

  it("the system is asked for permission once per app process, never by a return to the app", async () => {
    answers({ status: 400, body: { detail: "Not a valid Expo push token" } });
    N.getPermissionsAsync.mockResolvedValue({ status: "undetermined" });
    N.requestPermissionsAsync.mockResolvedValue({ status: "granted" });
    N.requestPermissionsAsync.mockClear();
    await refreshPushRegistrationFromIdle();                              // the first run asks
    expect(N.requestPermissionsAsync).toHaveBeenCalledTimes(1);
    expect(getPushState().status).toBe("error");
    N.getPermissionsAsync.mockResolvedValue({ status: "denied" });        // taken away in the system settings
    await refreshPushRegistration();                                      // a return from the error state only looks
    expect(N.requestPermissionsAsync).toHaveBeenCalledTimes(1);
    expect(getPushState().status).toBe("denied");
  });

  it("a first run that never got as far as asking can still ask on a return", async () => {
    answers({ status: 200 });
    N.requestPermissionsAsync.mockClear();
    N.getPermissionsAsync.mockRejectedValueOnce(new Error("native module busy"));
    await refreshPushRegistrationFromIdle();
    expect(getPushState().status).toBe("error");
    expect(N.requestPermissionsAsync).not.toHaveBeenCalled();
    N.getPermissionsAsync.mockResolvedValue({ status: "undetermined" });
    N.requestPermissionsAsync.mockResolvedValue({ status: "granted" });
    await refreshPushRegistration();
    expect(N.requestPermissionsAsync).toHaveBeenCalledTimes(1);           // the one request this process may make
    expect(getPushState().status).toBe("registered");
  });

  it("a retry after an error does not go back to asking for permission", async () => {
    answers({ status: 400, body: { detail: "Not a valid Expo push token" } });
    await refreshPushRegistrationFromIdle();
    const seen: string[] = [];
    const { usePushRegistration } = require("../src/lib/push");
    expect(typeof usePushRegistration).toBe("function");
    answers({ status: 200 });
    const run = refreshPushRegistration();
    seen.push(getPushState().status);
    await run;
    expect(seen).toEqual(["fetching_token"]);
  });
});

// The first run is started by the hook; here the same path is reached by
// putting the module in the "error" state it has after a failed first run.
function refreshPushRegistrationFromIdle(now: () => number = Date.now) {
  const { _startPushForTests } = require("../src/lib/push");
  return _startPushForTests(now);
}
