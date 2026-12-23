import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono, Jersey_10, Newsreader } from "next/font/google";
import { GITHUB_URL } from "@/lib/site";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "optional",
});

// Serif display face for Nominal-style headlines (Georgia fallback covers
// offline/static-export builds where the webfont fetch fails).
const newsreader = Newsreader({
  subsets: ["latin"],
  variable: "--font-newsreader",
  display: "optional",
});

const mono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono-code",
  display: "optional",
});

// Pixel display face for the footer wordmark, self-hosted at build time
// (replaces the runtime Google Fonts @import).
const jersey = Jersey_10({
  weight: "400",
  subsets: ["latin"],
  variable: "--font-jersey",
  display: "swap",
});

const SITE_DESCRIPTION =
  "Self-hosted, open-source AI gateway for models and agents. OpenAI Chat Completions and Responses across six provider types; Anthropic Messages for Anthropic, Gemini, Vertex, and Bedrock. Virtual keys, hard budgets, guardrails, evals, and a workspace. Apache 2.0.";

export const metadata: Metadata = {
  metadataBase: new URL("https://tollma.dev"),
  applicationName: "ToLLma",
  title: "ToLLma — One Gateway for All Your AI Models & Agents",
  description: SITE_DESCRIPTION,
  keywords: [
    "AI gateway",
    "LLM gateway",
    "self-hosted AI gateway",
    "OpenAI-compatible API",
    "Anthropic Messages API",
    "Anthropic",
    "Google Gemini",
    "Vertex AI",
    "AWS Bedrock",
    "virtual API keys",
    "LLM budgets",
    "LLM guardrails",
    "AI agents",
    "RAG",
    "MCP tools",
    "evals",
    "open source",
    "Apache 2.0",
  ],
  alternates: {
    canonical: "/",
  },
  openGraph: {
    type: "website",
    url: "/",
    locale: "en_US",
    title: "ToLLma — One Gateway for All Your AI Models & Agents",
    description: SITE_DESCRIPTION,
    siteName: "ToLLma",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "ToLLma — One Gateway for All Your AI Models & Agents",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "ToLLma — One Gateway for All Your AI Models & Agents",
    description: SITE_DESCRIPTION,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "ToLLma — One Gateway for All Your AI Models & Agents",
      },
    ],
  },
  icons: {
    icon: [
      {
        url: "/favicon-32x32.png?v=2",
        sizes: "32x32",
        type: "image/png",
        media: "(prefers-color-scheme: light)",
      },
      {
        url: "/favicon-dark-32x32.png?v=2",
        sizes: "32x32",
        type: "image/png",
        media: "(prefers-color-scheme: dark)",
      },
      {
        url: "/favicon-16x16.png?v=2",
        sizes: "16x16",
        type: "image/png",
        media: "(prefers-color-scheme: light)",
      },
      {
        url: "/favicon-dark-16x16.png?v=2",
        sizes: "16x16",
        type: "image/png",
        media: "(prefers-color-scheme: dark)",
      },
    ],
    shortcut: "/favicon.ico?v=2",
    apple: [
      {
        url: "/apple-touch-icon.png?v=2",
        sizes: "180x180",
        type: "image/png",
      },
    ],
  },
  manifest: "/manifest.webmanifest",
};

export const viewport: Viewport = {
  themeColor: "#f7f7ee",
  width: "device-width",
  initialScale: 1,
};

const STRUCTURED_DATA = {
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  name: "ToLLma",
  description: SITE_DESCRIPTION,
  url: "https://tollma.dev",
  applicationCategory: "DeveloperApplication",
  operatingSystem: "Linux",
  license: "https://www.apache.org/licenses/LICENSE-2.0",
  sameAs: [GITHUB_URL],
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html
      lang="en"
      className={`${inter.variable} ${newsreader.variable} ${mono.variable} ${jersey.variable} bg-black`}
    >
      <body className="antialiased">
        <script
          type="application/ld+json"
          // Static, first-party structured data; escape "<" to stay safe in HTML.
          dangerouslySetInnerHTML={{
            __html: JSON.stringify(STRUCTURED_DATA).replace(/</g, "\\u003c"),
          }}
        />
        {/* Page frame: black bars top + bottom that scroll with the page
            (nothing is fixed); body black shows through the margin as
            the surround, full-bleed on the sides. Bottom radius mirrors
            the footer top (40px mobile / 64px md+) so both curves match;
            top stays 28px (hero side). overflow: clip (NOT hidden) clips
            the curvy corners without turning the wrapper into a scroll
            container, so sticky/fixed descendants keep working. Plain
            in print. */}
        <div className="mx-0 my-6 overflow-clip rounded-t-[28px] rounded-b-[40px] bg-cream md:rounded-b-[64px] print:m-0 print:rounded-none print:overflow-visible">
          {children}
        </div>
      </body>
    </html>
  );
}
