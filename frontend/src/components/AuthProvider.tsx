"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import {
  clearStoredToken,
  disconnectGoogleDrive,
  fetchLauncherApps,
  fetchMe,
  getDefaultAccountsUrl,
  getStoredToken,
} from "@/lib/api";
import type {
  DriveStatus,
  LauncherAppItem,
  QuotaStatus,
  UserProfile,
} from "@/lib/types";

interface AuthContextValue {
  user: UserProfile | null;
  quota: QuotaStatus | null;
  drive: DriveStatus | null;
  loading: boolean;
  authError: string | null;
  accountsUrl: string;
  launcherApps: LauncherAppItem[];
  setQuota: (q: QuotaStatus) => void;
  refreshAuth: () => Promise<void>;
  refreshLauncher: () => Promise<void>;
  handleDisconnectDrive: () => Promise<void>;
  signOut: () => void;
}

const AuthContext = createContext<AuthContextValue>({
  user: null,
  quota: null,
  drive: null,
  loading: true,
  authError: null,
  accountsUrl: "https://sse-account.vercel.app",
  launcherApps: [],
  setQuota: () => {},
  refreshAuth: async () => {},
  refreshLauncher: async () => {},
  handleDisconnectDrive: async () => {},
  signOut: () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [quota, setQuota] = useState<QuotaStatus | null>(null);
  const [drive, setDrive] = useState<DriveStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [authError, setAuthError] = useState<string | null>(null);
  const [accountsUrl, setAccountsUrl] = useState(getDefaultAccountsUrl());
  const [launcherApps, setLauncherApps] = useState<LauncherAppItem[]>([]);

  const refreshAuth = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setQuota(null);
      setDrive(null);
      setLoading(false);
      return;
    }

    try {
      const res = await fetchMe();
      setUser(res.user);
      setQuota(res.quota);
      setDrive(res.drive);
      if (res.accountsUrl) setAccountsUrl(res.accountsUrl);
      setAuthError(null);
    } catch (err) {
      clearStoredToken();
      setUser(null);
      setQuota(null);
      setDrive(null);
      setAuthError(
        err instanceof Error ? err.message : "Session expired. Please sign in again."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshLauncher = useCallback(async () => {
    try {
      const res = await fetchLauncherApps();
      setLauncherApps(res.apps);
      if (res.accountsUrl) setAccountsUrl(res.accountsUrl);
    } catch {
      // keep fallback
    }
  }, []);

  const handleDisconnectDrive = useCallback(async () => {
    const updated = await disconnectGoogleDrive();
    setDrive(updated);
  }, []);

  const signOut = useCallback(() => {
    clearStoredToken();
    setUser(null);
    setQuota(null);
    setDrive(null);
  }, []);

  useEffect(() => {
    void refreshAuth();
    void refreshLauncher();
  }, [refreshAuth, refreshLauncher]);

  return (
    <AuthContext.Provider
      value={{
        user,
        quota,
        drive,
        loading,
        authError,
        accountsUrl,
        launcherApps,
        setQuota,
        refreshAuth,
        refreshLauncher,
        handleDisconnectDrive,
        signOut,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useExtractorAuth() {
  return useContext(AuthContext);
}
