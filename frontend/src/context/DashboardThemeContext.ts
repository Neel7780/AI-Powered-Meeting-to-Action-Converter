import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";

export const DASHBOARD_THEME_KEY = "actionpulse.dashboard-theme";
const DASHBOARD_THEME_EVENT = "actionpulse:dashboard-theme";

// Portalled dialogs inherit this value even when mounted outside the dashboard DOM.
export const DashboardLightContext = createContext(false);

export function useDashboardLight(): boolean {
  return useContext(DashboardLightContext);
}

export function readDashboardLight(): boolean {
  try {
    return localStorage.getItem(DASHBOARD_THEME_KEY) === "light";
  } catch {
    return false;
  }
}

/**
 * Shared light/dark theme hook synchronized across Dashboard and WorkspaceChatPage.
 */
export function useDashboardTheme() {
  const [light, setLight] = useState(readDashboardLight);
  const lightRef = useRef(light);
  lightRef.current = light;

  // Synchronize Tailwind `.dark` class removal while active in Light Mode and restore on exit.
  useLayoutEffect(() => {
    if (!light || typeof document === "undefined") return;
    const root = document.documentElement;
    const wasDark = root.classList.contains("dark");
    root.classList.remove("dark");
    return () => {
      root.classList.toggle("dark", wasDark);
    };
  }, [light]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onStorage = (e: StorageEvent) => {
      if (e.key === DASHBOARD_THEME_KEY) {
        setLight(e.newValue === "light");
      }
    };
    const onCustom = (e: Event) => {
      const detail = (e as CustomEvent<{ light?: boolean }>).detail;
      if (typeof detail?.light === "boolean") {
        setLight(detail.light);
      } else {
        setLight(readDashboardLight());
      }
    };
    window.addEventListener("storage", onStorage);
    window.addEventListener(DASHBOARD_THEME_EVENT, onCustom);
    return () => {
      window.removeEventListener("storage", onStorage);
      window.removeEventListener(DASHBOARD_THEME_EVENT, onCustom);
    };
  }, []);

  const toggleTheme = useCallback(() => {
    const next = !lightRef.current;
    lightRef.current = next;
    setLight(next);
    try {
      localStorage.setItem(DASHBOARD_THEME_KEY, next ? "light" : "dark");
    } catch {
      // Session preference still applies when storage is unavailable.
    }
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent(DASHBOARD_THEME_EVENT, { detail: { light: next } }));
    }
  }, []);

  return { light, toggleTheme };
}
