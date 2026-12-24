// Push notification registration + permission + token upload.
//
// One public hook: `usePushRegistration()`. It:
// 1. Asks the OS for notification permission (first time only).
// 2. Fetches the Expo push token from the Expo service.
// 3. POSTs it to /mobile/register-token so the backend dispatcher can
//    deliver alerts to this device.
//
// State is surfaced as { status, token, error } so the Settings
// screen can display progress.
//
// Registration used to be tried once per app process. A server that was
// asleep (503, or no answer) left "Error" until the app was killed and
// reopened; a thrown permission call left "Requesting permission..." for
// good; the server's reason for a refusal was never shown; and a token the
// server had dropped (Expo said the device was unregistered) was never sent
// again, while the phone went on showing "Registered". Now: a failed upload
// is tried again after a pause, registration runs again when the app comes
// back to the foreground after a failure, and a registered phone tells the
// server again once an hour on return.

import { useEffect, useState } from "react";
import { AppState, Platform } from "react-native";
import Constants from "expo-constants";
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import { API_BASE, reasonOf, timedFetch } from "./api";

Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowAlert: true,
    shouldShowBanner: true,
    shouldShowList: true,
    shouldPlaySound: true,
    shouldSetBadge: false,
  }),
});

type Status =
  | "idle"
  | "requesting_permission"
  | "fetching_token"
  | "registering"
  | "registered"
  | "denied"
  | "unsupported"
  | "error";

export type PushState = {
  status: Status;
  token: string | null;
  error: string | null;
  /** On an error: trying again later can help (the server asleep, no network), as opposed to a refusal. */
  transient?: boolean;
};

/** Pauses before the upload is tried again (the free host takes about 45 seconds to wake). */
export const UPLOAD_RETRY_DELAYS_MS = [5_000, 20_000];
/** A registered phone tells the server again this often, when the app returns to the foreground. */
export const REGISTER_AGAIN_AFTER_MS = 60 * 60 * 1000;

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

type Upload = { ok: true } | { ok: false; error: string; again: boolean };

/** One upload of the token. `again` says whether trying again can help. */
async function uploadToken(token: string): Promise<Upload> {
  try {
    const url = new URL("/mobile/register-token", API_BASE);
    url.searchParams.set("token", token);
    url.searchParams.set("platform", Platform.OS);
    const resp = await timedFetch(url.toString(), "POST", "/mobile/register-token");
    if (resp.ok) return { ok: true };
    // The server says why: "Not a valid Expo push token" (400), "All 10
    // places are taken" (409), "Not registered just now; try again." (503).
    const why = await reasonOf(resp);
    return {
      ok: false,
      error: why ? `${why} (server answered ${resp.status})` : `Backend returned ${resp.status}`,
      again: resp.status >= 500,
    };
  } catch (e) {
    return { ok: false, error: `Backend request failed: ${String(e)}`, again: true };
  }
}

export async function registerForPushNotifications(
  report: (status: Status) => void = () => {},
  wait: (ms: number) => Promise<void> = sleep,
  // false for the quiet hourly renewal: it must never put the system's
  // permission prompt on screen with nothing in the app asking for it
  ask: boolean = true,
): Promise<PushState> {
  if (!Device.isDevice) {
    return {
      status: "unsupported",
      token: null,
      error: "Push requires a physical device, not a simulator.",
    };
  }

  if (Platform.OS === "android") {
    try {
      await Notifications.setNotificationChannelAsync("default", {
        name: "default",
        importance: Notifications.AndroidImportance.DEFAULT,
        vibrationPattern: [0, 250, 250, 250],
      });
    } catch {
      /* channel creation best-effort */
    }
  }

  let status: string;
  try {
    const existing = await Notifications.getPermissionsAsync();
    status = existing.status;
    if (status !== "granted" && ask) {
      _asked = true;
      const req = await Notifications.requestPermissionsAsync();
      status = req.status;
    }
  } catch (e) {
    // (a throw here used to reject the whole flow: "Requesting permission..." for good)
    // Nothing was refused: trying again later can help, so a quiet renewal keeps "Registered".
    return {
      status: "error", token: null, transient: true,
      error: `Could not ask for notification permission: ${String(e)}`,
    };
  }
  if (status !== "granted") {
    return {
      status: "denied",
      token: null,
      error: "Notification permission was not granted.",
    };
  }

  const projectId =
    Constants.expoConfig?.extra?.eas?.projectId ||
    Constants.easConfig?.projectId ||
    undefined;

  report("fetching_token");
  let tokenData;
  try {
    tokenData = await Notifications.getExpoPushTokenAsync(
      projectId ? { projectId } : undefined,
    );
  } catch (e) {
    return {
      status: "error",
      token: null,
      transient: !!projectId,
      error: projectId
        ? `Failed to fetch Expo push token: ${String(e)}`
        : // the commonest cause, said plainly: without it no build of this app can get a token
          "This build has no Expo project id (extra.eas.projectId in app.json), so it cannot get a push token. " +
          `Run "eas init", add the push credentials, and rebuild. (${String(e)})`,
    };
  }
  const token = tokenData.data;

  // Register with our backend, trying again after a pause when the server
  // was asleep or failed; a refusal (400, 409) is final.
  report("registering");
  let last: Upload = await uploadToken(token);
  for (const delay of UPLOAD_RETRY_DELAYS_MS) {
    if (last.ok || !last.again) break;
    await wait(delay);
    last = await uploadToken(token);
  }
  if (!last.ok) return { status: "error", token, error: last.error, transient: last.again };

  return { status: "registered", token, error: null };
}

// The system is asked for permission at most once per app process, by the
// first run that gets that far. A run started by a return to the app only
// looks: on Android a second request can put the system's prompt on screen
// with nothing in the app asking for it.
let _asked = false;

// Module-level state: one registration flow at a time, and every hook
// subscriber observes its progress and result.
let _cached: PushState = { status: "idle", token: null, error: null };
let _running: Promise<PushState> | null = null;
let _registeredAt = 0;
const _subscribers = new Set<(s: PushState) => void>();

function _publish(s: PushState) {
  _cached = s;
  for (const fn of _subscribers) fn(s);
}

function _run(quiet: boolean, now: () => number): Promise<PushState> {
  if (_running) return _running;
  const before = _cached;
  // (a retry after an error has its permission already: do not show "Requesting permission")
  if (!quiet) _publish({ ..._cached, status: before.status === "error" ? "fetching_token" : "requesting_permission", error: null });
  const report = quiet ? () => {} : (status: Status) => _publish({ ..._cached, status });
  _running = registerForPushNotifications(report, undefined, !quiet && !_asked)
    .catch((e): PushState => ({ status: "error", token: null, error: String(e), transient: true }))
    .then((result) => {
      _running = null;
      if (result.status === "registered") _registeredAt = now();
      // A quiet renewal that could not reach the server leaves "Registered"
      // as it was. One the server refused for good ("All 10 places are
      // taken"), or one that found the permission taken away, is shown: the
      // phone is not registered any more.
      const unreachable = result.status === "error" && result.transient === true;
      _publish(quiet && unreachable && before.status === "registered" ? before : result);
      return result;
    });
  return _running;
}

/** Called when the app returns to the foreground: try again after a
 *  failure, and tell the server again when the last time was long ago (it
 *  drops a token Expo reports as unregistered, and keeps only 10 phones). */
export function refreshPushRegistration(now: () => number = Date.now): Promise<PushState> | null {
  if (_running) return _running;
  if (_cached.status === "error") return _run(false, now);
  if (_cached.status === "registered" && now() - _registeredAt >= REGISTER_AGAIN_AFTER_MS) return _run(true, now);
  if (_cached.status === "denied") {
    // Permission given later in the system settings used to change nothing
    // until the app was killed. Look (never ask) and register when it is there.
    return Notifications.getPermissionsAsync()
      .then((p) => (p.status === "granted" ? _run(false, now) : _cached))
      .catch(() => _cached);
  }
  return null;
}

/** For tests: forget everything. */
export function _resetPushForTests() {
  _cached = { status: "idle", token: null, error: null };
  _running = null;
  _registeredAt = 0;
  _asked = false;
  _subscribers.clear();
}

/** For tests: the first run, as the hook starts it. */
export function _startPushForTests(now: () => number = Date.now): Promise<PushState> {
  return _run(false, now);
}

export function getPushState(): PushState {
  return _cached;
}

export function usePushRegistration(): PushState {
  const [state, setState] = useState<PushState>(_cached);

  useEffect(() => {
    _subscribers.add(setState);
    if (_cached.status === "idle") _run(false, Date.now);
    const sub = AppState.addEventListener("change", (appState) => {
      if (appState === "active") refreshPushRegistration();
    });
    return () => {
      _subscribers.delete(setState);
      sub.remove();
    };
  }, []);

  return state;
}
