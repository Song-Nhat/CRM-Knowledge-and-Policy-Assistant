"use client";

/**
 * Shared ref callback ensuring Astryx v0.7.22 Switch forwards a reliable aria-label
 * directly onto <input role="switch">.
 */
import { useCallback } from "react";

export function useSwitchAriaLabel(label: string): (el: HTMLInputElement | null) => void {
  return useCallback(
    (el: HTMLInputElement | null) => {
      if (el) {
        el.setAttribute("aria-label", label);
      }
    },
    [label]
  );
}
