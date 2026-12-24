"use client";

import { useState, useEffect, useCallback } from "react";
import { apiPostJson } from "@/lib/api";

const TOKEN_KEY = "mse-auth-token";
const USER_KEY = "mse-auth-user";
// Told to every useAuth() on the page when the saved sign-in changes, so the
// sidebar and the page agree (each used to keep its own copy until a reload).
const AUTH_EVENT = "mse-auth-changed";

function announce() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(AUTH_EVENT));
}

/** Forget the saved sign-in. Call when a request sent with the token answers
 * 401: the token has expired, or the server restarted with a new signing key.
 * The app used to go on counting "a token is saved" as signed in, so every
 * signed-in page failed with "API error: 401" until the user signed out and
 * in again by hand. */
/** The signed-in user's saved name changed (the Account page): store it and
 *  tell every hook, so the sidebar shows the new name without a reload. */
export function renameSavedUser(name: string) {
  if (typeof window === "undefined") return;
  try {
    const saved = localStorage.getItem(USER_KEY);
    if (!saved) return;
    const user = JSON.parse(saved);
    user.name = name;
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  } catch {
    return;
  }
  announce();
}

export function forgetAuth() {
  if (typeof window === "undefined") return;
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  announce();
}

interface User {
  user_id: string;
  email: string;
  name?: string;
}

export function useAuth() {
  const [user, setUser] = useState<User | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const read = () => {
      const savedToken = localStorage.getItem(TOKEN_KEY);
      const savedUser = localStorage.getItem(USER_KEY);
      if (savedToken && savedUser) {
        setToken(savedToken);
        try {
          setUser(JSON.parse(savedUser));
        } catch {
          // invalid saved user
        }
      } else {
        setToken(null);
        setUser(null);
      }
    };
    read();
    setLoading(false);
    window.addEventListener(AUTH_EVENT, read);
    return () => window.removeEventListener(AUTH_EVENT, read);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const res = await apiPostJson<{
      status: string;
      message?: string;
      user_id?: string;
      email?: string;
      name?: string;
      token?: string;
    }>("/auth/login", { email, password });

    if (res.status === "error") {
      throw new Error(res.message || "Login failed");
    }

    const userData = { user_id: res.user_id!, email: res.email!, name: res.name };
    localStorage.setItem(TOKEN_KEY, res.token!);
    localStorage.setItem(USER_KEY, JSON.stringify(userData));
    setToken(res.token!);
    setUser(userData);
    announce();
    return userData;
  }, []);

  const register = useCallback(async (email: string, password: string, name?: string) => {
    const res = await apiPostJson<{
      status: string;
      message?: string;
      user_id?: string;
      email?: string;
      name?: string;
      token?: string;
    }>("/auth/register", { email, password, name: name || "" });

    if (res.status === "error") {
      throw new Error(res.message || "Registration failed");
    }

    const userData = { user_id: res.user_id!, email: res.email!, name: res.name };
    localStorage.setItem(TOKEN_KEY, res.token!);
    localStorage.setItem(USER_KEY, JSON.stringify(userData));
    setToken(res.token!);
    setUser(userData);
    announce();
    return userData;
  }, []);

  const logout = useCallback(() => {
    forgetAuth();
    setToken(null);
    setUser(null);
  }, []);

  return { user, token, loading, login, register, logout, isAuthenticated: !!token };
}

export function getAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}
