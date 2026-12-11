/** @fileoverview no-barrel-icon-import — the documentation and executable examples of `@sarj/no-barrel-icon-import`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BARREL_ICON_IMPORT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow wildcard namespace imports from icon libraries.",
  rationale:
    "Namespace wildcard imports such as `import * as Icons from 'lucide-react'` prevent bundlers from tree-shaking unused icons, pulling thousands of SVG components into client JavaScript bundles.",
  remediation:
    "Replace the namespace import with named imports for the specific icons rendered by the module.",
  category: "performance",
  requiresTypeInformation: false,
  limitations: [
    "Checks runtime namespace imports (`import * as ...`) from `lucide-react`, `@hugeicons/*`, `@heroicons/*`, `@tabler/icons-react`, `@radix-ui/react-icons`, `react-icons`, `phosphor-react`, `@phosphor-icons/react`, and `@fortawesome/*`.",
    "Type-only namespace imports (`import type * as ...`) and named imports are allowed.",
  ],
  examples: [
    {
      id: "named-icon-import",
      title: "Import specific icons by name",
      outcome: "no-match",
      files: [{
        path: "src/toolbar.tsx",
        source: "import { Search } from \"lucide-react\";\n\nexport function Toolbar() {\n  return <Search />;\n}\n",
      }],
      focusPath: "src/toolbar.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "wildcard-icon-import",
      title: "Wildcard namespace import from lucide-react",
      outcome: "match",
      files: [{
        path: "src/toolbar.tsx",
        source: "import * as Icons from \"lucide-react\";\n\nexport function Toolbar() {\n  return <Icons.Search />;\n}\n",
      }],
      focusPath: "src/toolbar.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
