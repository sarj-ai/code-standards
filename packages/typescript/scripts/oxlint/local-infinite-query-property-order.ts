import type { CreateRule } from "@oxlint/plugins";

import type { ESTree, Identifier, SourceCode } from "../../src/types.js";
import { importSpecifierName } from "../../src/utils/import-specifier-name.js";
import { scopedStaticString, staticString } from "../../src/utils/static-string.js";

const INFINITE_QUERY_APIS: ReadonlySet<string> = new Set([
  "infiniteQueryOptions",
  "useInfiniteQuery",
  "useSuspenseInfiniteQuery",
]);

export function localInfiniteQueryPropertyOrder(rule: CreateRule): CreateRule {
  return {
    ...rule,
    meta: {
      ...rule.meta,
      messages: {
        invalidOrder: "Place `queryFn` before `getNextPageParam` and `getPreviousPageParam` in `{{function}}`.",
      },
    },
    create(context) {
      const { sourceCode } = context;
      return {
        CallExpression(call) {
          const [options] = call.arguments;
          if (call.callee.type !== "Identifier" || options?.type !== "ObjectExpression" ||
            options.properties.length < 2 ||
            !options.properties.some((property) => property.type === "Property" &&
              (property.computed || optionName(property, true, sourceCode) === "queryFn"))) return;

          const imported = isTanStackNamedImport(sourceCode, call.callee);
          if (!imported && !INFINITE_QUERY_APIS.has(call.callee.name)) return;

          const names = options.properties.map((property) => optionName(property, imported, sourceCode));
          const queryIndex = names.lastIndexOf("queryFn");
          const paginationIndex = names.findIndex((name) => name === "getNextPageParam" || name === "getPreviousPageParam");
          if (paginationIndex < 0 || queryIndex <= paginationIndex) return;

          // The upstream name check also covers wrappers and CommonJS. A fix requires a proven API.
          const edit = imported && names.indexOf("queryFn") === queryIndex
            ? moveQueryFunction(sourceCode, options, paginationIndex, queryIndex)
            : null;
          context.report({
            node: options,
            data: { function: call.callee.name },
            messageId: "invalidOrder",
            fix: (fixer) => edit === null ? null : fixer.replaceTextRange(edit.range, edit.text),
          });
        },
      };
    },
  };
}

function isTanStackNamedImport(source: SourceCode, callee: Identifier): boolean {
  const binding = source.getScope(callee).references.find((reference) => reference.identifier === callee)?.resolved;
  const definition = binding?.defs[0];
  if (binding?.defs.length !== 1 || definition?.type !== "ImportBinding" ||
    definition.node.type !== "ImportSpecifier" || definition.node.importKind === "type" ||
    definition.parent?.type !== "ImportDeclaration" || definition.parent.importKind === "type") return false;
  return /^@tanstack\/[^/]+-query$/u.test(definition.parent.source.value) &&
    INFINITE_QUERY_APIS.has(importSpecifierName(definition.node));
}

function optionName(
  property: ESTree.ObjectExpression["properties"][number],
  knownApi: boolean,
  source: SourceCode,
): string | null {
  if (property.type !== "Property") return null;
  if (property.key.type === "Identifier") {
    return property.computed ? scopedStaticString(property.key, source) : property.key.name;
  }
  return knownApi ? staticString(property.key) : null;
}

function moveQueryFunction(
  source: SourceCode,
  options: ESTree.ObjectExpression,
  paginationIndex: number,
  queryIndex: number,
): { range: [number, number]; text: string } | null {
  const properties = options.properties.slice(paginationIndex, queryIndex + 1);
  const [first, next] = properties;
  const previous = properties.at(-2);
  const query = properties.at(-1);
  if (!first || !next || !previous || query?.type !== "Property" || query.kind !== "init" ||
    (query.value.type !== "ArrowFunctionExpression" && query.value.type !== "FunctionExpression")) return null;

  // Moving only a deferred function preserves the order of the other initializers.
  // A later definition can replace the value at an earlier key's insertion position.
  if (options.properties.some((property) => property.type !== "Property" || property.computed || property.kind !== "init") ||
    source.getCommentsInside(options).length > 0) return null;

  const start = first.range[0];
  const separator = source.text.slice(first.range[1], next.range[0]);
  return {
    range: [start, query.range[1]],
    text: source.getText(query) + separator + source.text.slice(start, previous.range[1]),
  };
}
