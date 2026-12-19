/** @fileoverview no-static-heavy-client-import — the documentation and executable examples of `@sarj/no-static-heavy-client-import`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STATIC_HEAVY_CLIENT_IMPORT_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Require dynamic loading for heavy client libraries in Next.js App Router files.",
  rationale:
    "Static top-level value imports of heavy browser-only editors, diff viewers, audio waveform players, markdown/QR renderers (`lexical`, `@lexical/*`, `react-diff-viewer-continued`, `wavesurfer.js`, `react-markdown`, `uqr`) in `app/` files—or charting, real-time media, and animation runtimes (`recharts`, `livekit-client`, `@livekit/components-react`, `motion`, `framer-motion`) directly inside App Router entrypoints (`page`, `layout`, `loading`, `error`, `template`, `not-found`)—pull tens to hundreds of kilobytes into initial route JavaScript bundles.",
  remediation:
    "Move the heavy UI into a dedicated client island outside the route entrypoint and load it lazily with `next/dynamic(..., { ssr: false })` or `await import(...)`, keeping any type references as `import type`.",
  category: "performance",
  requiresTypeInformation: false,
  limitations: [
    "Applies only inside Next.js App Router trees (`app/**`). Flags browser-only libraries (`lexical`, `@lexical/*`, `react-diff-viewer-continued`, `wavesurfer.js`) in any `app/**` file, flags SSR-capable heavy renderers and markdown plugins (`react-markdown`, `remark-gfm`, `rehype-raw`, `rehype-sanitize`, `uqr`) in `'use client'` files under `app/**` (allowing React Server Components to render them with zero client JS), and flags `recharts`, `livekit-client`, `@livekit/components-react`, `motion`, and `framer-motion` in App Router entrypoints (`page`, `layout`, `template`, `loading`, `error`, `global-error`, `not-found`, `default`).",
    "Allows `import type` declarations, dynamic `import()` / `next/dynamic`, reusable component wrappers outside `app/`, test/story/script/generated files, and `'use server'` / `server-only` modules.",
  ],
  examples: [
    {
      id: "dynamic-heavy-client-island",
      title: "Load a diff viewer client island via next/dynamic",
      outcome: "no-match",
      files: [{
        path: "src/app/scenarios/comparison.tsx",
        source: "import dynamic from \"next/dynamic\";\n\nconst DiffViewer = dynamic(\n  async () => {\n    const loaded = await import(\"@/components/sentence-diff-viewer\");\n    return loaded.SentenceDiffViewer;\n  },\n  { ssr: false },\n);\n\nexport function Comparison({ before, after }: { readonly before: string; readonly after: string }) {\n  return <DiffViewer newValue={after} oldValue={before} />;\n}\n",
      }],
      focusPath: "src/app/scenarios/comparison.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "static-heavy-client-import-in-route",
      title: "Statically import react-diff-viewer-continued inside an App Router file",
      outcome: "match",
      files: [{
        path: "src/app/scenarios/comparison.tsx",
        source: "import ReactDiffViewer from \"react-diff-viewer-continued\";\n\nexport function Comparison({ before, after }: { readonly before: string; readonly after: string }) {\n  return <ReactDiffViewer newValue={after} oldValue={before} />;\n}\n",
      }],
      focusPath: "src/app/scenarios/comparison.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
