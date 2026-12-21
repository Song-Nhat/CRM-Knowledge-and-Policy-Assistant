"use client";

import { MotionConfig } from "motion/react";
import NextLink from "next/link";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type AnchorHTMLAttributes,
  type ReactNode,
} from "react";

import { InternationalizationProvider } from "@astryxdesign/core/i18n";
import { LayerProvider } from "@astryxdesign/core/Layer";
import { LinkProvider } from "@astryxdesign/core/Link";
import viVN from "@astryxdesign/core/locales/vi-VN.generated.js";
import { Theme } from "@astryxdesign/core/theme";
import { defaultThemeSlug, themes } from "../astryx-themes";
import { ToastProvider } from "./ui/ToastProvider";

export type ThemeMode = "light" | "dark";

export const THEME_STORAGE_KEY = "ckpa_theme_mode";

export interface ThemeModeContextValue {
  mode: ThemeMode;
  setMode: (next: ThemeMode) => void;
  toggleMode: () => void;
}

const ThemeModeContext = createContext<ThemeModeContextValue | null>(null);

function applyThemeToDocument(mode: ThemeMode) {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.setAttribute("data-theme", mode);
  root.style.colorScheme = mode;
  root.classList.toggle("dark", mode === "dark");
}

/** Read and toggle Light Precision / Deep Graphite Dark theme mode. */
export function useThemeMode(): ThemeModeContextValue {
  const ctx = useContext(ThemeModeContext);
  if (!ctx) {
    throw new Error("useThemeMode must be used within AstryxProviders.");
  }
  return ctx;
}

function NextLinkAdapter({
  href = "#",
  children,
  ...rest
}: AnchorHTMLAttributes<HTMLAnchorElement>) {
  return (
    <NextLink href={href} {...rest}>
      {children}
    </NextLink>
  );
}

export default function AstryxProviders({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ThemeMode>("light");

  useEffect(() => {
    let initial: ThemeMode = "light";
    try {
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (saved === "dark" || saved === "light") {
        initial = saved;
      }
    } catch {
      // Restricted storage fallback stays Light Precision default
    }
    setModeState(initial);
    applyThemeToDocument(initial);
  }, []);

  const setMode = useCallback((next: ThemeMode) => {
    setModeState(next);
    applyThemeToDocument(next);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Ignore storage write errors
    }
  }, []);

  const toggleMode = useCallback(() => {
    setModeState((prev) => {
      const next: ThemeMode = prev === "light" ? "dark" : "light";
      applyThemeToDocument(next);
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // Ignore storage write errors
      }
      return next;
    });
  }, []);

  const themeContextValue = useMemo<ThemeModeContextValue>(
    () => ({ mode, setMode, toggleMode }),
    [mode, setMode, toggleMode]
  );

  return (
    <ThemeModeContext.Provider value={themeContextValue}>
      <MotionConfig reducedMotion="user">
        <InternationalizationProvider locale="vi-VN" messages={{ "vi-VN": viVN }}>
          <Theme theme={themes[defaultThemeSlug]} mode={mode}>
            <LayerProvider>
              <LinkProvider component={NextLinkAdapter}>
                <ToastProvider>{children}</ToastProvider>
              </LinkProvider>
            </LayerProvider>
          </Theme>
        </InternationalizationProvider>
      </MotionConfig>
    </ThemeModeContext.Provider>
  );
}
