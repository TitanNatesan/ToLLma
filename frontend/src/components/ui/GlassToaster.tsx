"use client";

import { useEffect, useState } from "react";
import { Toaster as SileoToaster } from "sileo";
import { useGlassStore } from "@/store/glass";

/** ToLLma theme is a `dark` class on <html>, not the OS preference. */
function useDarkMode(): boolean {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    const el = document.documentElement;
    const update = () => setDark(el.classList.contains("dark"));
    update();
    const observer = new MutationObserver(update);
    observer.observe(el, { attributes: true, attributeFilter: ["class"] });
    return () => observer.disconnect();
  }, []);
  return dark;
}

/**
 * Theme-specific toast defaults: explicit fill + solid text colors per theme
 * (Sileo's `theme` fill alone leaves warning/info text low-contrast), keyed by
 * theme so a mid-session toggle remounts with the right palette.
 *
 * Screen-reader announcements are covered by Sileo's viewport, which renders
 * `aria-live="polite"` — no wrapper live region needed (verified in sileo dist).
 */
export function Toaster() {
  const dark = useDarkMode();
  const position = useGlassStore((s) => s.config.notificationPosition);
  return (
    // Stacking context below DialogOverlay/DialogContent (z-50): Sileo's own
    // viewport hardcodes z-index 50, which let toasts intercept clicks on
    // controls inside open modals (e.g. the provider wizard footer).
    <div className="pointer-events-none fixed inset-0 z-40">
      <SileoToaster
        key={dark ? "dark" : "light"}
        position={position}
        theme={dark ? "light" : "dark"}
        options={
          dark
            ? {
                fill: "#ffffff",
                styles: {
                  title: "text-zinc-900!",
                  description: "text-zinc-600!",
                },
              }
            : {
                fill: "#18181b",
                styles: {
                  title: "text-zinc-50!",
                  description: "text-zinc-300!",
                },
              }
        }
      />
    </div>
  );
}
