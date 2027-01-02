/** @fileoverview no-fallback-font-on-paired-script — the documentation and executable examples of `@sarj/no-fallback-font-on-paired-script`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_FALLBACK_FONT_ON_PAIRED_SCRIPT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Require `adjustFontFallback: false` on Latin-only `next/font` calls paired with a non-Latin script font.",
  rationale:
    "By default, `next/font/google` and `next/font/local` generate a metric-adjusted system fallback `@font-face` (such as Arial or Times New Roman) with no `unicode-range` descriptor and place it right after the loaded font. When a font covering Latin precedes a paired non-Latin script font in a CSS `font-family` stack, the browser matches non-Latin glyphs in that un-ranged system fallback and never reaches the paired script font. Supplying `fallback: [...]` does not avoid this, because Next.js inserts the adjusted fallback ahead of custom fallbacks.",
  remediation:
    "Set `adjustFontFallback: false` on every Latin `next/font/google` and `next/font/local` call that does not already cover every paired non-Latin script in the module so non-Latin glyphs fall through to the paired script font.",
  category: "correctness",
  limitations: [
    "Single-file scope: checks `next/font/google` (named, aliased, and namespace imports) and `next/font/local` (default and namespace imports) within one file. Fonts split across separate modules or loaded via CSS `@font-face` cannot be paired. The rule does not parse CSS files to check `font-family` order, so a paired layout that strictly places the non-Latin font first or separates LTR/RTL stacks may still warn unless `adjustFontFallback: false` is set.",
    "Standalone monospace utility fonts (`*_Mono`, `*_Code`, `--font-mono`, and known monospace families) are exempt because they are rarely stacked ahead of a non-Latin body font.",
    "Reports only when the file loads at least one non-Latin script font and another font that covers Latin without covering every paired non-Latin script in the file. Non-script Google subsets (`emoji`, `math`, `symbols`, `symbols2`, `music`, `menu`, `braille`, `signwriting`, `mayan-numerals`) and icon `localFont` declarations whose `unicode-range` covers no Latin letters are ignored.",
    "`next/font/local` calls are classified as non-Latin when `declarations` defines a `unicode-range` covering at least four codepoints in a non-Latin Unicode block (excluding `U+FEFF` and isolated technical symbols), or when `src` paths, `variable`, or the local binding name include a non-Latin script token or trailing script suffix; otherwise they are treated as Latin-only.",
    "Follows local `const` option objects, `Object.freeze(...)`, `Object.assign(...)`, object and array spreads (last property wins), and `as const` / `satisfies` assertions. A font that omits `variable` and whose non-exported binding is only read or destructured as `.className` stays silent because `.className` applies a standalone `font-family` rule rather than composing ahead of another font.",
    "Generated files, tests, and stories are excluded.",
  ],
  references: ["https://nextjs.org/docs/app/api-reference/components/font#adjustfontfallback"],
  examples: [
    {
      id: "paired-latin-font-without-adjust-false",
      scenarioId: "paired-script-fonts",
      title: "Latin font keeps Next.js metric-adjusted fallback beside a non-Latin script font",
      outcome: "match",
      files: [
        {
          path: "src/app/layout.tsx",
          source:
            'import type { ReactNode } from "react";\nimport { Inter, Noto_Sans_Hebrew } from "next/font/google";\n\nconst inter = Inter({\n  display: "swap",\n  subsets: ["latin"],\n  variable: "--font-inter",\n});\n\nconst hebrew = Noto_Sans_Hebrew({\n  display: "swap",\n  subsets: ["hebrew"],\n  variable: "--font-hebrew",\n  weight: ["400", "700"],\n});\n\nexport default function RootLayout({ children }: { readonly children: ReactNode }) {\n  return (\n    <html className={`${inter.variable} ${hebrew.variable}`} dir="rtl" lang="he">\n      <body>{children}</body>\n    </html>\n  );\n}',
        },
      ],
      focusPath: "src/app/layout.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "paired-latin-font-with-adjust-false",
      scenarioId: "paired-script-fonts",
      title: "Latin font disables Next.js fallback so non-Latin glyphs reach the paired font",
      outcome: "no-match",
      files: [
        {
          path: "src/app/layout.tsx",
          source:
            'import type { ReactNode } from "react";\nimport { Inter, Noto_Sans_Hebrew } from "next/font/google";\n\nconst inter = Inter({\n  adjustFontFallback: false,\n  display: "swap",\n  subsets: ["latin"],\n  variable: "--font-inter",\n});\n\nconst hebrew = Noto_Sans_Hebrew({\n  display: "swap",\n  subsets: ["hebrew"],\n  variable: "--font-hebrew",\n  weight: ["400", "700"],\n});\n\nexport default function RootLayout({ children }: { readonly children: ReactNode }) {\n  return (\n    <html className={`${inter.variable} ${hebrew.variable}`} dir="rtl" lang="he">\n      <body>{children}</body>\n    </html>\n  );\n}',
        },
      ],
      focusPath: "src/app/layout.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
