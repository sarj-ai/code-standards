/**
 * @fileoverview no-barrel-icon-import — disallow namespace wildcard imports from icon libraries.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";

const NAME = "no-barrel-icon-import";
const EXACT_ICON_PACKAGES: ReadonlySet<string> = new Set([
  "lucide-react",
  "@tabler/icons-react",
  "@radix-ui/react-icons",
  "react-icons",
  "phosphor-react",
  "@phosphor-icons/react",
]);
const ICON_PACKAGE_PREFIXES: readonly string[] = [
  "lucide-react/",
  "@hugeicons/",
  "@heroicons/",
  "react-icons/",
  "@fortawesome/",
];

function isIconLibrary(source: string): boolean {
  return EXACT_ICON_PACKAGES.has(source) || ICON_PACKAGE_PREFIXES.some((prefix) => source.startsWith(prefix));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Disallow wildcard namespace imports from icon libraries.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noBarrelIconImport:
        "Avoid namespace wildcard import from '{{source}}'. It defeats icon tree-shaking and bloats client bundles; import only the specific icons you render.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isGeneratedFile(file, context.sourceCode.text);
      },
      ImportDeclaration(node: ESTree.ImportDeclaration) {
        if (node.importKind === "type" || !isIconLibrary(node.source.value)) return;
        for (const specifier of node.specifiers) {
          if (specifier.type === "ImportNamespaceSpecifier") {
            context.report({
              node: specifier,
              messageId: "noBarrelIconImport",
              data: { source: node.source.value },
            });
          }
        }
      },
    };
  },
});
