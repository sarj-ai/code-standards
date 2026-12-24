import type { CreateRule } from "@oxlint/plugins";

import type { ESTree, Node, SourceCode } from "../../src/types.js";
import { importSpecifierName } from "../../src/utils/import-specifier-name.js";
import { findVariable } from "../../src/utils/static-string.js";
import { intercept } from "./local-parent-state.js";

interface Edit {
  readonly range: [number, number];
  readonly text: string;
}

/** A hook called by an option would move into the state initializer, where React forbids hooks. */
const HOOK_CALL = /\buse(?:[A-Z]\w*)?\s*[(<?]/u;

/**
 * Upstream's fix always writes `React.useState`, which fails to compile and crashes in a file that does not import
 * `React`. Call the `useState` the file can already reach, or import it. Fix only where a hook is allowed to run.
 */
export function localStableQueryClient(rule: CreateRule): CreateRule {
  return {
    ...rule,
    create(context) {
      return rule.create(intercept(context, (descriptor) => {
        const edits = descriptor.node.type === "VariableDeclarator" ? stateEdits(context.sourceCode, descriptor.node) : null;
        context.report({
          node: descriptor.node,
          messageId: descriptor.messageId,
          fix: (fixer) => edits?.map(({ range, text }) => fixer.replaceTextRange(range, text)) ?? null,
        });
      }));
    },
  };
}

function stateEdits(source: SourceCode, declarator: ESTree.VariableDeclarator): Edit[] | null {
  const { id, init } = declarator;
  if (id.type !== "Identifier" || init?.type !== "NewExpression" || !runsEveryRender(declarator) ||
    source.getCommentsInside(declarator).length > 0) return null;
  // State infers the client type, so dropping any other annotation could stop the file compiling.
  if (id.typeAnnotation != null && source.getText(id.typeAnnotation.typeAnnotation) !== source.getText(init.callee)) return null;
  const client = source.getText(init);
  if (HOOK_CALL.test(client)) return null;
  const hook = reachableUseState(source, declarator);
  if (hook === null) return null;
  const text = `[${id.name}] = ${hook.callee}(() => ${client})`;
  return [...hook.imports, { range: declarator.range, text }];
}

/** A hook needs a `const` in the component's own body, with nothing before it that can return early. */
function runsEveryRender({ parent: declaration }: ESTree.VariableDeclarator): boolean {
  if (declaration.type !== "VariableDeclaration" || declaration.kind !== "const" || declaration.declarations.length !== 1) return false;
  const body = declaration.parent;
  return body.type === "BlockStatement" && /Function/u.test(body.parent.type) &&
    body.body.slice(0, body.body.indexOf(declaration)).every(({ type }) =>
      type === "VariableDeclaration" || type === "ExpressionStatement" || type === "FunctionDeclaration");
}

function reachableUseState(source: SourceCode, node: Node): { callee: string; imports: Edit[] } | null {
  const imports = source.ast.body.filter((statement) => statement.type === "ImportDeclaration");
  const react = imports.filter(({ importKind, source: { value } }) => value === "react" && importKind !== "type");
  const scope = source.getScope(node);
  for (const specifier of react.flatMap(({ specifiers }) => specifiers)) {
    if ((specifier.type === "ImportSpecifier" &&
      (specifier.importKind === "type" || importSpecifierName(specifier) !== "useState")) ||
      findVariable(scope, specifier.local.name)?.defs[0]?.node !== specifier) continue;
    return { callee: specifier.type === "ImportSpecifier" ? specifier.local.name : `${specifier.local.name}.useState`, imports: [] };
  }
  const [first] = imports;
  if (first === undefined || findVariable(scope, "useState") !== null) return null;
  const named = react.flatMap(({ specifiers }) => specifiers).findLast(({ type }) => type === "ImportSpecifier");
  return {
    callee: "useState",
    imports: [named === undefined
      ? { range: [first.range[0], first.range[0]], text: 'import { useState } from "react";\n' }
      : { range: [named.range[1], named.range[1]], text: ", useState" }],
  };
}
