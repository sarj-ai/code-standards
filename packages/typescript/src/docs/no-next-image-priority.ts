/** @fileoverview no-next-image-priority — the documentation and executable examples of `@sarj/no-next-image-priority`. */

import type { RuleDocumentation } from "../documentation.js";

const NEXT_16 = { path: "package.json", source: '{ "dependencies": { "next": "16.5.3" } }\n' } as const;

export const NO_NEXT_IMAGE_PRIORITY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use `preload` instead of the deprecated `priority` prop on `next/image` in Next.js 16.",
  rationale:
    "Next.js 16 deprecated the `priority` prop on `next/image` in favor of `preload` so the `<link rel=\"preload\">` side effect is explicit. Passing both `priority` and `preload` throws an error in development.",
  remediation:
    "Replace `priority` with `preload` to keep the same preloading behavior, or remove it in favor of `loading=\"eager\"` or `fetchPriority=\"high\"` when a preload link is unnecessary.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Only files in a package whose nearest `package.json` declares `next` at major version 16 or later are checked. Packages supporting Next.js 15 stay silent because `preload` was added in Next.js 16.0.0.",
    "Only direct JSX elements and `getImageProps` calls bound to an import from `next/image` are checked. Props spread from an object variable (`<Image {...props} />`) are not inspected.",
    "The autofix skips elements and option objects that already declare `preload`, include a spread, or contain a dynamic computed key, so it never creates duplicate keys or changes override precedence.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/components/image#preload",
    "https://nextjs.org/docs/app/guides/upgrading/version-16",
  ],
  examples: [
    {
      id: "deprecated-priority",
      scenarioId: "next-image-preload",
      title: "Deprecated priority prop on Next.js 16 Image",
      outcome: "match",
      files: [{
        path: "app/hero.tsx",
        source: 'import Image from "next/image";\n\nexport function HeroLogo() {\n  return <Image alt="Brand" height={40} priority src="/logo.png" width={120} />;\n}\n',
      }, NEXT_16],
      fixedFiles: [{
        path: "app/hero.tsx",
        source: 'import Image from "next/image";\n\nexport function HeroLogo() {\n  return <Image alt="Brand" height={40} preload src="/logo.png" width={120} />;\n}\n',
      }, NEXT_16],
      focusPath: "app/hero.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "use-preload",
      scenarioId: "next-image-preload",
      title: "Explicit preload prop on Next.js 16 Image",
      outcome: "no-match",
      files: [{
        path: "app/hero.tsx",
        source: 'import Image from "next/image";\n\nexport function HeroLogo() {\n  return <Image alt="Brand" height={40} preload src="/logo.png" width={120} />;\n}\n',
      }, NEXT_16],
      focusPath: "app/hero.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
