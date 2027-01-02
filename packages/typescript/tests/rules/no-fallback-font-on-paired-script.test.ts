import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-fallback-font-on-paired-script.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "missingAdjustFontFallbackFalse" };

ruleTester({ lang: "tsx" }).run("no-fallback-font-on-paired-script", rule, {
  valid: [
    {
      name: "M01: Latin-only pair without any non-Latin script font",
      code: `
        import { Inter, JetBrains_Mono } from "next/font/google";
        const inter = Inter({ display: "swap", subsets: ["latin"], variable: "--font-inter" });
        const mono = JetBrains_Mono({ display: "swap", subsets: ["latin"], variable: "--font-mono" });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${mono.variable}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M02: both paired fonts include a non-Latin subset alongside latin",
      code: `
        import { IBM_Plex_Sans_Arabic, Rubik } from "next/font/google";
        const plex = IBM_Plex_Sans_Arabic({ subsets: ["arabic", "latin"], variable: "--font-plex", weight: ["400", "700"] });
        const rubik = Rubik({ subsets: ["arabic", "latin"], variable: "--font-rubik", weight: ["500", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${plex.variable} \${rubik.variable}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M03: single non-Latin font without any Latin pair",
      code: `
        import { Tajawal } from "next/font/google";
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={tajawal.variable}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M04: Latin localFont paired with Latin Google font",
      code: `
        import { Inter } from "next/font/google";
        import localFont from "next/font/local";
        const brandDisplay = localFont({ src: "./fonts/BrandDisplay-Regular.woff2", variable: "--font-display" });
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        export default function RootLayout({ children }) {
          return <html className={\`\${brandDisplay.variable} \${inter.variable}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M05: functions named Inter and Tajawal imported from non-next/font module",
      code: `
        import { Inter, Tajawal } from "@/lib/fonts";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal" });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${tajawal.variable}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M06: spread const options and as const provide adjustFontFallback: false",
      code: `
        import { Inter, Lora, Tajawal } from "next/font/google";
        const FONT_OPTS = { adjustFontFallback: false, display: "swap", subsets: ["latin"] } as const;
        const inter = Inter({ ...FONT_OPTS, variable: "--font-inter" });
        const lora = Lora({ adjustFontFallback: false as const, subsets: ["latin"] as const, variable: "--font-lora" });
        const tajawal = Tajawal({ subsets: ["arabic"] as const, variable: "--font-tajawal", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${lora.variable} \${tajawal.variable}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M07: latin-ext subset paired with latin stays silent",
      code: `
        import { Inter, Lora } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const lora = Lora({ subsets: ["latin", "latin-ext"], variable: "--font-lora" });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${lora.variable}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M08: local Latin font omitting variable and read only via .className",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const inter = Inter({ display: "swap", subsets: ["latin"] });
        const tajawal = Tajawal({ display: "swap", subsets: ["arabic"], weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return (
            <html>
              <body className={tajawal.className}>
                <span className={inter.className}>120.00</span>
                {children}
              </body>
            </html>
          );
        }
      `,
    },
    {
      name: "M09-M13: paired Google and local Latin fonts with adjustFontFallback: false",
      code: `
        import { IBM_Plex_Sans_Arabic, Inter, Lora } from "next/font/google";
        import localFont from "next/font/local";
        const plex = IBM_Plex_Sans_Arabic({ subsets: ["arabic", "latin"], variable: "--font-plex", weight: ["400", "700"] });
        const inter = Inter({ adjustFontFallback: false, subsets: ["latin"], variable: "--font-inter" });
        const lora = Lora({ adjustFontFallback: false, subsets: ["latin"], variable: "--font-lora" });
        const localLatin = localFont({ adjustFontFallback: false, src: "./fonts/noto-sans-latin.woff2", variable: "--font-local-latin" });
        export default function RootLayout({ children }) {
          return <html className={\`\${plex.variable} \${inter.variable} \${lora.variable} \${localLatin.variable}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "M16: non-JSX font module with adjustFontFallback: false and style.fontFamily",
      code: `
        import { IBM_Plex_Sans_Arabic, Inter } from "next/font/google";
        const LATIN = Inter({ adjustFontFallback: false, subsets: ["latin"] });
        const ARABIC = IBM_Plex_Sans_Arabic({ subsets: ["arabic"], weight: ["400", "600"] });
        export const FONT_STACK = \`\${LATIN.style.fontFamily}, \${ARABIC.style.fontFamily}, sans-serif\`;
      `,
    },
    {
      name: "M20: single-file boundary when paired font lives in another module",
      code: `
        import { Inter } from "next/font/google";
        import { ARABIC_FONT_VARIABLE } from "./arabic-font";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${ARABIC_FONT_VARIABLE}\`}><body>{children}</body></html>;
        }
      `,
    },
    {
      name: "R01: standard Latin unicode-range including U+FEFF BOM stays silent",
      code: `
        import { Inter } from "next/font/google";
        import localFont from "next/font/local";
        const brand = localFont({
          declarations: [{ prop: "unicode-range", value: "U+0000-00FF, U+0131, U+2000-206F, U+FEFF, U+FFFD" }],
          src: "./fonts/BrandSans-Regular.woff2",
          variable: "--font-brand",
        });
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        export const VARS = \`\${brand.variable} \${inter.variable}\`;
      `,
    },
    {
      name: "R02: emoji, math, and symbols Google subsets stay silent",
      code: `
        import { Inter, Noto_Color_Emoji, Noto_Sans_Math, Noto_Sans_Symbols } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const emoji = Noto_Color_Emoji({ subsets: ["emoji"], variable: "--font-emoji", weight: "400" });
        const math = Noto_Sans_Math({ subsets: ["math"], variable: "--font-math", weight: "400" });
        const symbols = Noto_Sans_Symbols({ subsets: ["symbols"], variable: "--font-symbols" });
        export const VARS = \`\${inter.variable} \${emoji.variable} \${math.variable} \${symbols.variable}\`;
      `,
    },
    {
      name: "R03: leading AR acronym in localFont name and variable is not Arabic",
      code: `
        import { Inter } from "next/font/google";
        import localFont from "next/font/local";
        const arOneSans = localFont({ src: "./fonts/AROneSans-Regular.woff2", variable: "--font-ar-one" });
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        export const VARS = \`\${arOneSans.variable} \${inter.variable}\`;
      `,
    },
    {
      name: "R04: destructured className-only binding without variable stays silent",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const { className: interClass } = Inter({ display: "swap", subsets: ["latin"] });
        const { className: tajawalClass } = Tajawal({ display: "swap", subsets: ["arabic"], weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={tajawalClass}><body className={interClass}>{children}</body></html>;
        }
      `,
    },
    {
      name: "R05: Object.freeze options supplying adjustFontFallback: false stay silent",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const FONT_OPTS = Object.freeze({ adjustFontFallback: false, subsets: ["latin"] });
        const inter = Inter({ ...FONT_OPTS, variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export const VARS = \`\${inter.variable} \${tajawal.variable}\`;
      `,
    },
    {
      name: "R07: known Arabic Google fonts with preload: false and omitted subsets are not misclassified as Latin",
      code: `
        import { IBM_Plex_Sans_Arabic, Readex_Pro, Scheherazade_New } from "next/font/google";
        const plex = IBM_Plex_Sans_Arabic({ subsets: ["arabic", "latin"], variable: "--font-plex", weight: ["400", "700"] });
        const readex = Readex_Pro({ preload: false, variable: "--font-readex" });
        const scheherazade = Scheherazade_New({ preload: false, variable: "--font-scheherazade", weight: ["400", "700"] });
        export const VARS = \`\${plex.variable} \${readex.variable} \${scheherazade.variable}\`;
      `,
    },
    {
      name: "judge-03: non-script symbols2 subset on Fira_Code paired with Inter stays silent",
      code: `
        import { Fira_Code, Inter } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const fira = Fira_Code({ subsets: ["latin", "symbols2"], variable: "--font-mono", weight: ["400", "600"] });
        export const VARS = \`\${inter.variable} \${fira.variable}\`;
      `,
    },
    {
      name: "judge-05: Object.assign supplying adjustFontFallback: false stays silent",
      code: `
        import { Inter, Noto_Sans_Arabic } from "next/font/google";
        const BASE = { display: "swap", subsets: ["latin"] } as const;
        const LATIN_OPTS = Object.assign({}, BASE, { adjustFontFallback: false as const });
        const inter = Inter({ ...LATIN_OPTS, variable: "--font-inter" });
        const arabic = Noto_Sans_Arabic({ subsets: ["arabic"], variable: "--font-arabic", weight: ["400", "700"] });
        export const VARS = \`\${inter.variable} \${arabic.variable}\`;
      `,
    },
    {
      name: "judge-08: PUA icon localFont (no Latin letters in unicode-range) beside Arabic font stays silent",
      code: `
        import { IBM_Plex_Sans_Arabic } from "next/font/google";
        import localFont from "next/font/local";
        const plex = IBM_Plex_Sans_Arabic({ subsets: ["arabic", "latin"], variable: "--font-sans", weight: ["400", "700"] });
        const brandIcons = localFont({
          declarations: [{ prop: "unicode-range", value: "U+E000-F8FF" }],
          src: "./fonts/brand-icons.woff2",
          variable: "--font-icons",
        });
        export const VARS = \`\${plex.variable} \${brandIcons.variable}\`;
      `,
    },
    {
      name: "judge-10: multi-script Rubik with preload: false beside Arabic font stays silent",
      code: `
        import { IBM_Plex_Sans_Arabic, Rubik } from "next/font/google";
        const plex = IBM_Plex_Sans_Arabic({ subsets: ["arabic", "latin"], variable: "--font-plex", weight: ["400", "700"] });
        const rubik = Rubik({ preload: false, variable: "--font-rubik", weight: ["400", "700"] });
        export const VARS = \`\${plex.variable} \${rubik.variable}\`;
      `,
    },
    {
      name: "judge-11: Latin localFont with isolated Greek SI symbols (Omega, mu, pi) stays silent",
      code: `
        import { Inter } from "next/font/google";
        import localFont from "next/font/local";
        const tabular = localFont({
          declarations: [{ prop: "unicode-range", value: "U+0000-00FF, U+03A9, U+03BC, U+03C0, U+2000-206F" }],
          src: "./fonts/TabularNum-Regular.woff2",
          variable: "--font-tabular",
        });
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        export const VARS = \`\${tabular.variable} \${inter.variable}\`;
      `,
    },
    {
      name: "judge-14: standalone monospace utility font beside bilingual layout stays silent",
      code: `
        import { Inter, JetBrains_Mono, Tajawal } from "next/font/google";
        const inter = Inter({ adjustFontFallback: false, subsets: ["latin"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        const mono = JetBrains_Mono({ subsets: ["latin"], variable: "--font-mono", weight: ["400", "600"] });
        export const VARS = \`\${inter.variable} \${tajawal.variable} \${mono.variable}\`;
      `,
    },
    {
      name: "judge-15: two Japanese fonts with preload: false stay silent",
      code: `
        import { M_PLUS_1p, Noto_Sans_JP } from "next/font/google";
        const body = Noto_Sans_JP({ preload: false, variable: "--font-body", weight: ["400", "700"] });
        const heading = M_PLUS_1p({ preload: false, variable: "--font-heading", weight: ["500", "700"] });
        export const VARS = \`\${body.variable} \${heading.variable}\`;
      `,
    },
    {
      name: "mutation-kill: type-only import from next/font/google is ignored",
      code: `
        import type { Inter } from "next/font/google";
        import { Tajawal } from "next/font/google";
        declare function makeFont(opts: Parameters<typeof Inter>[0]): { readonly variable: string };
        const inter = makeFont({ subsets: ["latin"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export const VARS = \`\${inter.variable} \${tajawal.variable}\`;
      `,
    },
    {
      name: "mutation-kill: whitespace-only variable with className-only usage stays silent",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "   " });
        const tajawal = Tajawal({ subsets: ["arabic"], weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={tajawal.className}><body className={inter.className}>{children}</body></html>;
        }
      `,
    },
    {
      name: "mutation-kill: non-unicode-range declaration is ignored",
      code: `
        import { Inter } from "next/font/google";
        import localFont from "next/font/local";
        const brand = localFont({
          declarations: [{ prop: "font-feature-settings", value: "'ss01' U+0600-06FF" }],
          src: "./fonts/BrandSans-Regular.woff2",
          variable: "--font-brand",
        });
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        export const VARS = \`\${brand.variable} \${inter.variable}\`;
      `,
    },
    {
      name: "test file excluded",
      filename: "src/app/layout.test.tsx",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal" });
        export const VARS = \`\${inter.variable} \${tajawal.variable}\`;
      `,
    },
  ],
  invalid: [
    {
      name: "M02: Rubik drops non-Latin subset and becomes Latin-only",
      code: `
        import { IBM_Plex_Sans_Arabic, Rubik } from "next/font/google";
        const plex = IBM_Plex_Sans_Arabic({ subsets: ["arabic", "latin"], variable: "--font-plex", weight: ["400", "700"] });
        const rubik = Rubik({ subsets: ["latin"], variable: "--font-rubik", weight: ["500", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${plex.variable} \${rubik.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M06: trailing adjustFontFallback: true as const overrides spread false",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const FONT_OPTS = { adjustFontFallback: false, subsets: ["latin"] } as const;
        const inter = Inter({ ...FONT_OPTS, adjustFontFallback: true as const, variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"] as const, variable: "--font-tajawal", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${tajawal.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M07: latin-ext paired with non-Latin script is still Latin-only",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const inter = Inter({ subsets: ["latin", "latin-ext"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${tajawal.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M08: Latin font with variable option reports even when paired",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${tajawal.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M09: paired non-Latin font also includes latin subset",
      code: `
        import { IBM_Plex_Sans_Arabic, Inter } from "next/font/google";
        const plex = IBM_Plex_Sans_Arabic({ subsets: ["arabic", "latin"], variable: "--font-plex", weight: ["400", "700"] });
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        export default function RootLayout({ children }) {
          return <html className={\`\${plex.variable} \${inter.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M10: adjustFontFallback: false placed only on non-Latin font",
      code: `
        import { Inter, Noto_Kufi_Arabic } from "next/font/google";
        const kufi = Noto_Kufi_Arabic({ adjustFontFallback: false, subsets: ["arabic"], variable: "--font-kufi", weight: ["400", "700"] });
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${kufi.variable} \${inter.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M11: serif Latin font reports while standalone monospace font stays silent",
      code: `
        import { Inter_Tight, JetBrains_Mono, Lora, Tajawal } from "next/font/google";
        const inter = Inter_Tight({ adjustFontFallback: false, subsets: ["latin"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        const mono = JetBrains_Mono({ subsets: ["latin"], variable: "--font-mono" });
        const lora = Lora({ subsets: ["latin"], variable: "--font-lora", weight: ["500"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${tajawal.variable} \${mono.variable} \${lora.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M12: Google Latin font paired with non-Latin localFont (unicode-range and src)",
      code: `
        import { Nunito } from "next/font/google";
        import localFont from "next/font/local";
        const BRAND_ARABIC = localFont({
          adjustFontFallback: false,
          declarations: [{ prop: "unicode-range", value: "U+0600-06FF, U+0750-077F" }],
          src: [{ path: "./fonts/BrandArabic-Regular.woff2", weight: "400" }],
          variable: "--font-sans",
        });
        const NUNITO = Nunito({ subsets: ["latin"], variable: "--font-nunito", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${BRAND_ARABIC.variable} \${NUNITO.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M13: local Latin font paired with local non-Latin font",
      code: `
        import localFont from "next/font/local";
        const NOTO_LATIN = localFont({
          src: [{ path: "./fonts/noto-sans-latin.woff2", weight: "400 700" }],
          variable: "--font-noto-latin",
        });
        const NOTO_ARABIC = localFont({
          adjustFontFallback: false,
          src: [{ path: "./fonts/noto-sans-arabic.woff2", weight: "400 700" }],
          variable: "--font-noto-arabic",
        });
        export default function RootLayout({ children }) {
          return <html className={\`\${NOTO_LATIN.variable} \${NOTO_ARABIC.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M14: Latin Google font omits subsets with preload: false",
      code: `
        import { IBM_Plex_Sans_Arabic, Inter } from "next/font/google";
        const inter = Inter({ preload: false, variable: "--font-inter" });
        const plexArabic = IBM_Plex_Sans_Arabic({ subsets: ["arabic"], variable: "--font-arabic", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${plexArabic.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M15: aliased and namespace Google font imports",
      code: `
        import { Inter as LatinUi, Tajawal as ArabicUi } from "next/font/google";
        import * as GoogleFonts from "next/font/google";
        const latin = LatinUi({ subsets: ["latin"], variable: "--font-ui" });
        const serif = GoogleFonts.Lora({ subsets: ["latin"], variable: "--font-serif" });
        const arabic = ArabicUi({ subsets: ["arabic"], variable: "--font-ar", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${latin.variable} \${serif.variable} \${arabic.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR, ERROR],
    },
    {
      name: "M16: non-JSX module composing via .style.fontFamily without variable",
      code: `
        import { IBM_Plex_Sans_Arabic, Inter } from "next/font/google";
        const LATIN = Inter({ display: "swap", subsets: ["latin"] });
        const ARABIC = IBM_Plex_Sans_Arabic({ display: "swap", subsets: ["arabic"], weight: ["400", "600"] });
        export const FONT_STACK = \`\${LATIN.style.fontFamily}, \${ARABIC.style.fontFamily}, sans-serif\`;
      `,
      errors: [ERROR],
    },
    {
      name: "M17: non-Arabic scripts (Hebrew and Devanagari)",
      code: `
        import { Inter, Noto_Sans_Devanagari, Noto_Sans_Hebrew } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const hebrew = Noto_Sans_Hebrew({ subsets: ["hebrew"], variable: "--font-hebrew", weight: ["400", "700"] });
        const devanagari = Noto_Sans_Devanagari({ subsets: ["devanagari"], variable: "--font-devanagari", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${hebrew.variable} \${devanagari.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "M18: explicit true, undefined, or Arial on adjustFontFallback",
      code: `
        import { Inter, Lora, Tajawal } from "next/font/google";
        import localFont from "next/font/local";
        const inter = Inter({ adjustFontFallback: true, subsets: ["latin"], variable: "--font-inter" });
        const serif = Lora({ adjustFontFallback: undefined, subsets: ["latin"], variable: "--font-serif" });
        const localLatin = localFont({ adjustFontFallback: "Arial", src: "./fonts/plex-sans-latin.woff2", variable: "--font-local-latin" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${serif.variable} \${localLatin.variable} \${tajawal.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "M19: fallback array without adjustFontFallback: false",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const inter = Inter({
          fallback: ["var(--font-tajawal)", "Tahoma", "sans-serif"],
          subsets: ["latin"],
          variable: "--font-inter",
        });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export default function RootLayout({ children }) {
          return <html className={\`\${inter.variable} \${tajawal.variable}\`}><body>{children}</body></html>;
        }
      `,
      errors: [ERROR],
    },
    {
      name: "R06: known non-Latin Google font with preload: false and omitted subsets triggers pairing",
      code: `
        import { Cairo, Inter } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const cairo = Cairo({ preload: false, variable: "--font-cairo", weight: ["400", "700"] });
        export const VARS = \`\${inter.variable} \${cairo.variable}\`;
      `,
      errors: [ERROR],
    },
    {
      name: "R08: Latin + Cyrillic font paired with Arabic font still misses Arabic",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const inter = Inter({ subsets: ["latin", "cyrillic"], variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export const VARS = \`\${inter.variable} \${tajawal.variable}\`;
      `,
      errors: [ERROR],
    },
    {
      name: "R09: spread declarations array supplies non-Latin unicode-range on localFont",
      code: `
        import { Nunito } from "next/font/google";
        import localFont from "next/font/local";
        const ARABIC_DECLS = [{ prop: "unicode-range", value: "U+0600-06FF, U+0750-077F" }] as const;
        const BRAND_ARABIC = localFont({
          adjustFontFallback: false,
          declarations: [...ARABIC_DECLS, { prop: "size-adjust", value: "105%" }],
          src: "./fonts/BrandArabic-Regular.woff2",
          variable: "--font-sans",
        });
        const NUNITO = Nunito({ subsets: ["latin"], variable: "--font-nunito" });
        export const VARS = \`\${BRAND_ARABIC.variable} \${NUNITO.variable}\`;
      `,
      errors: [ERROR],
    },
    {
      name: "CJK font with subsets: ['latin'] pairs with Latin Inter and reports only Inter",
      code: `
        import { Inter, Noto_Sans_JP } from "next/font/google";
        const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
        const notoJp = Noto_Sans_JP({ subsets: ["latin"], variable: "--font-jp", weight: ["400", "700"] });
        export const VARS = \`\${inter.variable} \${notoJp.variable}\`;
      `,
      errors: [ERROR],
    },
    {
      name: "Object.assign overriding adjustFontFallback back to true reports",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const BASE = { adjustFontFallback: false, subsets: ["latin"] } as const;
        const OPTS = Object.assign({}, BASE, { adjustFontFallback: true });
        const inter = Inter({ ...OPTS, variable: "--font-inter" });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export const VARS = \`\${inter.variable} \${tajawal.variable}\`;
      `,
      errors: [ERROR],
    },
    {
      name: "mutation-kill: unreferenced local Latin font omitting variable still reports",
      code: `
        import { Inter, Tajawal } from "next/font/google";
        const unused = Inter({ subsets: ["latin"] });
        const tajawal = Tajawal({ subsets: ["arabic"], variable: "--font-tajawal", weight: ["400", "700"] });
        export const VARS = tajawal.variable;
      `,
      errors: [ERROR],
    },
    {
      name: "exported Latin font omitting variable still reports because callers can compose it",
      code: `
        import { Inter, Noto_Sans_Hebrew } from "next/font/google";
        export const inter = Inter({ subsets: ["latin"] });
        export const hebrew = Noto_Sans_Hebrew({ subsets: ["hebrew"], weight: ["400", "700"] });
      `,
      errors: [ERROR],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-fallback-font-on-paired-script"])).resolves.toBe(2);
});
