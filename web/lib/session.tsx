"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { api, ApiError, Health, Me } from "./api";

interface Session {
  health: Health | null;
  me: Me | null;
  /** True once we know whether this edition needs a sign-in and, if so, who it is. */
  ready: boolean;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
}

const Ctx = createContext<Session>({
  health: null,
  me: null,
  ready: false,
  refresh: async () => {},
  signOut: async () => {},
});

export const useSession = () => useContext(Ctx);

const PUBLIC_PATHS = ["/login"];

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [health, setHealth] = useState<Health | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);
  const router = useRouter();
  const path = usePathname() ?? "/";

  const refresh = useCallback(async () => {
    try {
      const h = await api.health();
      setHealth(h);
      if (h.features.accounts) {
        try {
          setMe(await api.me());
        } catch (e) {
          if (e instanceof ApiError && e.status === 401) setMe(null);
        }
      }
    } catch {
      setHealth(null);
    } finally {
      setReady(true);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Any API call answered 401 sends the user to the sign-in page.
  useEffect(() => {
    const out = () => {
      setMe(null);
      if (!PUBLIC_PATHS.some((p) => path.startsWith(p))) {
        router.replace(`/login/?next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
      }
    };
    window.addEventListener("buckclips:signed-out", out);
    return () => window.removeEventListener("buckclips:signed-out", out);
  }, [path, router]);

  useEffect(() => {
    if (ready && health?.features.accounts && !me && !PUBLIC_PATHS.some((p) => path.startsWith(p))) {
      router.replace(`/login/?next=${encodeURIComponent(path)}`);
    }
  }, [ready, health, me, path, router]);

  const signOut = useCallback(async () => {
    await api.logout().catch(() => undefined);
    setMe(null);
    router.replace("/login/");
  }, [router]);

  return <Ctx.Provider value={{ health, me, ready, refresh, signOut }}>{children}</Ctx.Provider>;
}
