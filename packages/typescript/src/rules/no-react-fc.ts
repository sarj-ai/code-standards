/**
 * @fileoverview no-react-fc — disallow legacy React.FC and React.FunctionComponent annotations.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile } from "../utils/paths.js";

const NAME = "no-react-fc";
const FC_NAMES: ReadonlySet<string> = new Set(["FC", "FunctionComponent"]);
const REACT_MODULE = "react";
const GLOBAL_REACT = "React";

interface CollectedImports {
  readonly fcAliases: Set<string>;
  readonly reactNamespaces: Set<string>;
  shadowedReact: boolean;
}

function collectImports(program: ESTree.Program): CollectedImports {
  const result: CollectedImports = {
    fcAliases: new Set(),
    reactNamespaces: new Set(),
    shadowedReact: false,
  };

  for (const statement of program.body) {
    if (statement.type === "ImportDeclaration") {
      recordImportStatement(statement, result);
    } else if (declaresGlobalReact(statement)) {
      result.shadowedReact = true;
    }
  }

  return result;
}

function recordImportStatement(statement: ESTree.ImportDeclaration, result: CollectedImports): void {
  const fromReact = statement.source.value === REACT_MODULE;
  for (const specifier of statement.specifiers) {
    if (!fromReact) {
      if (specifier.local.name === GLOBAL_REACT) result.shadowedReact = true;
      continue;
    }
    if (specifier.type === "ImportDefaultSpecifier" || specifier.type === "ImportNamespaceSpecifier") {
      result.reactNamespaces.add(specifier.local.name);
    } else if (FC_NAMES.has(importSpecifierName(specifier))) {
      result.fcAliases.add(specifier.local.name);
    }
  }
}

function declaresGlobalReact(statement: ESTree.Statement): boolean {
  switch (statement.type) {
    case "TSTypeAliasDeclaration":
    case "TSInterfaceDeclaration":
    case "TSModuleDeclaration":
    case "ClassDeclaration":
    case "FunctionDeclaration":
      return statement.id?.type === "Identifier" && statement.id.name === GLOBAL_REACT;
    default:
      return false;
  }
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Disallow legacy React.FC and React.FunctionComponent type annotations on components.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noReactFc:
        "Avoid '{{name}}'. Type the component props parameter directly instead (for example `function Component(props: Props)` or `({ prop }: Props) => ...`).",
    },
  },
  createOnce(context) {
    let fcAliases = new Set<string>();
    let reactNamespaces = new Set<string>();
    let shadowedReact = false;

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (context.filename.endsWith(".d.ts") || isGeneratedFile(file, context.sourceCode.text)) return false;
        const collected = collectImports(context.sourceCode.ast);
        fcAliases = collected.fcAliases;
        reactNamespaces = collected.reactNamespaces;
        shadowedReact = collected.shadowedReact;
        return undefined;
      },
      TSTypeReference(node: ESTree.TSTypeReference) {
        const { typeName } = node;
        if (typeName.type === "Identifier" && fcAliases.has(typeName.name)) {
          context.report({ node, messageId: "noReactFc", data: { name: typeName.name } });
          return;
        }
        if (
          typeName.type === "TSQualifiedName" &&
          typeName.left.type === "Identifier" &&
          typeName.right.type === "Identifier" &&
          FC_NAMES.has(typeName.right.name) &&
          (reactNamespaces.has(typeName.left.name) || (typeName.left.name === GLOBAL_REACT && !shadowedReact))
        ) {
          context.report({
            node,
            messageId: "noReactFc",
            data: { name: `${typeName.left.name}.${typeName.right.name}` },
          });
        }
      },
    };
  },
});
