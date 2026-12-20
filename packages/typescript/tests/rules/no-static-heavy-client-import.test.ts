import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-static-heavy-client-import.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noStaticHeavyClientImport" }];

ruleTester().run("no-static-heavy-client-import", rule, {
  valid: [
    {
      name: "dynamic import of diff viewer inside app route",
      filename: "src/app/scenarios/comparison.tsx",
      code: "import dynamic from 'next/dynamic'; export const Diff = dynamic(() => import('react-diff-viewer-continued'), { ssr: false });",
    },
    {
      name: "type-only import of lexical inside app route",
      filename: "src/app/editor/prompt.tsx",
      code: "import type { LexicalEditor } from 'lexical'; export type EditorRef = LexicalEditor | null;",
    },
    {
      name: "inline type-only specifiers from recharts in page.tsx",
      filename: "src/app/dashboard/page.tsx",
      code: "import { type TooltipProps } from 'recharts'; export type ChartTooltip = TooltipProps<number, string>;",
    },
    {
      name: "type-only re-export from wavesurfer.js inside app route",
      filename: "src/app/calls/audio.ts",
      code: "export type { WaveSurferOptions } from 'wavesurfer.js';",
    },
    {
      name: "reusable lexical wrapper outside app/",
      filename: "src/components/rich-text-editor/composer.tsx",
      code: "import { defineExtension } from 'lexical'; export const ext = defineExtension({ name: 'test' });",
    },
    {
      name: "reusable wavesurfer wrapper outside app/",
      filename: "src/components/ui/waveform-player.tsx",
      code: "import WaveSurfer from 'wavesurfer.js'; export const create = WaveSurfer.create;",
    },
    {
      name: "recharts inside dedicated non-entrypoint client island under app/",
      filename: "src/app/dashboard/call-volume-chart.tsx",
      code: "import { AreaChart } from 'recharts'; export const Chart = AreaChart;",
    },
    {
      name: "motion/react inside dedicated non-entrypoint client island under app/",
      filename: "src/app/(playground)/animated-panel.tsx",
      code: "import { motion } from 'motion/react'; export const Box = motion.div;",
    },
    {
      name: "livekit inside dedicated non-entrypoint client island under app/",
      filename: "src/app/(playground)/voice-assistant.tsx",
      code: "import { Track } from 'livekit-client'; export const source = Track.Source.Microphone;",
    },
    {
      name: "server-only module under app/",
      filename: "src/app/reports/render-markdown.ts",
      code: "import 'server-only'; import Markdown from 'react-markdown'; export const Render = Markdown;",
    },
    {
      name: "use server module under app/",
      filename: "src/app/reports/actions.ts",
      code: "'use server'; import { renderSVG } from 'uqr'; export async function makeQr(url: string) { return renderSVG(url); }",
    },
    {
      name: "test file under app/",
      filename: "src/app/calls/player.test.tsx",
      code: "import WaveSurfer from 'wavesurfer.js'; export const ref = WaveSurfer;",
    },
    {
      name: "story file under app/",
      filename: "src/app/calls/player.stories.tsx",
      code: "import WaveSurfer from 'wavesurfer.js'; export const ref = WaveSurfer;",
    },
    {
      name: "server component rendering react-markdown under app/ (zero client JS)",
      filename: "src/app/models/benchmarks/_markdown.tsx",
      code: "import Markdown from 'react-markdown'; export function Doc({ text }: { text: string }) { return <Markdown>{text}</Markdown>; }",
    },
    {
      name: "server component rendering uqr SVG under app/ (zero client JS)",
      filename: "src/app/share/qr-svg.tsx",
      code: "import { renderSVG } from 'uqr'; export function Qr({ url }: { url: string }) { return renderSVG(url); }",
    },
    {
      name: "type-only import of papaparse inside app route",
      filename: "src/app/batch-calls/parse.ts",
      code: "import type { ParseError } from 'papaparse'; export type CsvError = ParseError;",
    },
    {
      name: "unrelated package in page.tsx",
      filename: "src/app/dashboard/page.tsx",
      code: "import { Suspense } from 'react'; export default function Page() { return <Suspense />; }",
    },
  ],
  invalid: [
    {
      name: "static import of react-diff-viewer-continued inside app/",
      filename: "src/app/scenarios/comparison.tsx",
      code: "import ReactDiffViewer from 'react-diff-viewer-continued'; export const Diff = ReactDiffViewer;",
      errors: flagged,
    },
    {
      name: "static subpath import of wavesurfer.js inside app/",
      filename: "src/app/calls/player.tsx",
      code: "import RegionsPlugin from 'wavesurfer.js/plugins/regions'; export const plugin = RegionsPlugin;",
      errors: flagged,
    },
    {
      name: "static import of lexical inside app/",
      filename: "src/app/editor/prompt.tsx",
      code: "import { createEditor } from 'lexical'; export const make = createEditor;",
      errors: flagged,
    },
    {
      name: "static scoped @lexical/* import inside app/",
      filename: "src/app/editor/prompt.tsx",
      code: "import { LexicalComposer } from '@lexical/react/LexicalComposer'; export const Editor = LexicalComposer;",
      errors: flagged,
    },
    {
      name: "static import of react-markdown inside use client app/ file",
      filename: "src/app/help/article.tsx",
      code: "'use client'; import Markdown from 'react-markdown'; export const Article = Markdown;",
      errors: flagged,
    },
    {
      name: "static import of uqr inside use client app/ file",
      filename: "src/app/share/qr-modal.tsx",
      code: "'use client'; import { renderSVG } from 'uqr'; export const qr = renderSVG;",
      errors: flagged,
    },
    {
      name: "value re-export from react-markdown inside use client app/ file",
      filename: "src/app/help/markdown.ts",
      code: "'use client'; export { default as Markdown } from 'react-markdown';",
      errors: flagged,
    },
    {
      name: "wildcard value re-export from lexical inside app/",
      filename: "src/app/editor/reexport.ts",
      code: "export * from 'lexical';",
      errors: flagged,
    },
    {
      name: "static import of recharts directly in page.tsx",
      filename: "src/app/dashboard/page.tsx",
      code: "import { AreaChart } from 'recharts'; export default function Page() { return AreaChart; }",
      errors: flagged,
    },
    {
      name: "static import of motion/react directly in layout.tsx",
      filename: "src/app/dashboard/layout.tsx",
      code: "import { motion } from 'motion/react'; export default function Layout() { return motion.div; }",
      errors: flagged,
    },
    {
      name: "static import of framer-motion directly in template.tsx",
      filename: "src/app/dashboard/template.tsx",
      code: "import { AnimatePresence } from 'framer-motion'; export default function Template() { return AnimatePresence; }",
      errors: flagged,
    },
    {
      name: "static import of livekit-client directly in page.tsx",
      filename: "src/app/(playground)/page.tsx",
      code: "import { Room } from 'livekit-client'; export default function Page() { return Room; }",
      errors: flagged,
    },
    {
      name: "static import of @livekit/components-react directly in loading.tsx",
      filename: "src/app/(playground)/loading.tsx",
      code: "import { LiveKitRoom } from '@livekit/components-react'; export default function Loading() { return LiveKitRoom; }",
      errors: flagged,
    },
    {
      name: "static import of remark-gfm in a 'use client' app module",
      filename: "src/app/docs/preview.tsx",
      code: "'use client'; import remarkGfm from 'remark-gfm'; export const plugins = [remarkGfm];",
      errors: flagged,
    },
    {
      name: "static import of rehype-sanitize in a 'use client' app module",
      filename: "src/app/docs/preview.tsx",
      code: "'use client'; import rehypeSanitize from 'rehype-sanitize'; export const plugins = [rehypeSanitize];",
      errors: flagged,
    },
    {
      name: "static import of papaparse inside app/",
      filename: "src/app/batch-calls/validate.ts",
      code: "import Papa from 'papaparse'; export const parse = Papa.parse;",
      errors: flagged,
    },
    {
      name: "static subpath import of read-excel-file inside app/",
      filename: "src/app/batch-calls/validate.ts",
      code: "import readXlsxFile from 'read-excel-file/browser'; export const read = readXlsxFile;",
      errors: flagged,
    },
    {
      name: "CommonJS require of wavesurfer.js inside app/",
      filename: "src/app/calls/player.ts",
      code: "const WaveSurfer = require('wavesurfer.js'); export const ws = WaveSurfer;",
      errors: flagged,
    },
    {
      name: "CommonJS require of recharts directly in page.tsx",
      filename: "src/app/dashboard/page.tsx",
      code: "const { AreaChart } = require('recharts'); export default function Page() { return AreaChart; }",
      errors: flagged,
    },
    {
      name: "static side-effect import of @livekit/components-styles in page.tsx",
      filename: "src/app/(playground)/page.tsx",
      code: "import '@livekit/components-styles'; export default function Page() { return null; }",
      errors: flagged,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-static-heavy-client-import"])).resolves.toBeGreaterThan(0);
});
