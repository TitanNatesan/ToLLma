import type { ReactNode } from "react";
import { Space_Grotesk, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import "sileo/styles.css";
import { Shell } from "@/components/Shell";

const spaceGrotesk = Space_Grotesk({
  variable: "--font-sans",
  subsets: ["latin"],
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-mono",
  subsets: ["latin"],
  display: "swap",
});

export const metadata = {
  title: "ToLLma",
  description: "Toll to your Large Language Models & Agents",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={`${spaceGrotesk.variable} ${jetbrainsMono.variable} font-sans h-full antialiased`}
    >
      <head>
        {/* Pre-hydration bootstrap: applies the persisted theme (incl. the
            merged black mode), accent palette, and animation preference
            before first paint so the page never flashes the wrong theme. */}
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{var g=null;try{g=JSON.parse(localStorage.getItem("tollma-glass")||"null")}catch(e){g=null}var ap=g&&((g.state&&g.state.config&&g.state.config.appearance)||(g.config&&g.config.appearance));var t=(ap==="light"||ap==="dark")?ap:localStorage.getItem("theme");var dark=t!=="light"&&(t==="dark"||t==="black"||window.matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",dark);document.documentElement.classList.remove("black");var v=localStorage.getItem("tollma-accent-vars");if(v){var m=JSON.parse(v);for(var k in m){document.documentElement.style.setProperty(k,m[k])}}var a=localStorage.getItem("tollma-accent");if(a){document.documentElement.setAttribute("data-accent",a)}if(localStorage.getItem("tollma-animations")==="off"){document.documentElement.setAttribute("data-animations","off")}}catch(e){}})();`,
          }}
        />
      </head>
      <body className="min-h-full flex flex-col bg-white text-zinc-950 dark:bg-zinc-950 dark:text-zinc-50">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-[200] focus:rounded-md focus:bg-white focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:shadow-lg dark:focus:bg-zinc-900"
        >
          Skip to main content
        </a>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}
