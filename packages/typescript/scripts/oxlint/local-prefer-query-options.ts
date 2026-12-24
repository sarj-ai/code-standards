import type { CreateRule } from "@oxlint/plugins";

import type { ESTree, Identifier, Node, SourceCode } from "../../src/types.js";
import { unwrapExpression } from "../../src/utils/ast.js";
import { importSpecifierName } from "../../src/utils/import-specifier-name.js";
import { findVariable, staticString } from "../../src/utils/static-string.js";
import { findTypeBinding } from "../../src/utils/type-binding.js";
import { intercept } from "./local-parent-state.js";

const OPTION_METHODS: ReadonlySet<string> = new Set([
  "ensureInfiniteQueryData",
  "ensureQueryData",
  "fetchInfiniteQuery",
  "fetchQuery",
  "prefetchInfiniteQuery",
  "prefetchQuery",
]);

const KEY_METHODS: ReadonlySet<string> = new Set([
  "getQueryData",
  "getQueryDefaults",
  "getQueryState",
  "setQueryData",
  "setQueryDefaults",
]);

const FILTER_METHODS: ReadonlySet<string> = new Set([
  "cancelQueries",
  "getQueriesData",
  "invalidateQueries",
  "isFetching",
  "refetchQueries",
  "removeQueries",
  "resetQueries",
  "setQueriesData",
]);

/**
 * Upstream knows a client only by the call that creates it, so it misses a helper that takes `client: QueryClient`
 * and a test's `let client: QueryClient`. Apply the same checks to a binding annotated with the TanStack type.
 * Upstream also reports `{ ...voiceOptions(id), queryFn }`, whose key already comes from the spread options: allow it.
 */
export function localPreferQueryOptions(rule: CreateRule): CreateRule {
  return {
    ...rule,
    create(context) {
      const reported = new Set<Node>();
      const visitor = rule.create(intercept(context, (descriptor) => {
        reported.add(descriptor.node);
        if (!overridesSharedOptions(descriptor.node)) context.report(descriptor);
      }));
      return {
        ...visitor,
        CallExpression(call) {
          visitor.CallExpression?.(call);
          const [argument] = call.arguments;
          if (argument === undefined || reported.has(argument) || call.callee.type !== "MemberExpression" ||
            call.callee.computed || call.callee.property.type !== "Identifier") return;
          const messageId = inlineQuery(call.callee.property.name, unwrapExpression(argument));
          const client = unwrapExpression(call.callee.object);
          if (messageId === null || client.type !== "Identifier" || !isTypedClient(context.sourceCode, client)) return;
          context.report({ node: argument, messageId });
        },
      };
    },
  };
}

function inlineQuery(method: string, argument: Node): string | null {
  if (KEY_METHODS.has(method)) return argument.type === "ArrayExpression" ? "preferQueryOptionsQueryKey" : null;
  if (argument.type !== "ObjectExpression" || overridesSharedOptions(argument)) return null;
  const queryKey = optionValue(argument, "queryKey");
  if (OPTION_METHODS.has(method)) {
    return queryKey !== undefined || optionValue(argument, "queryFn") !== undefined ? "preferQueryOptions" : null;
  }
  return FILTER_METHODS.has(method) && queryKey !== undefined && unwrapExpression(queryKey).type === "ArrayExpression"
    ? "preferQueryOptionsQueryKey"
    : null;
}

function overridesSharedOptions(options: Node): boolean {
  return options.type === "ObjectExpression" && options.properties.some(({ type }) => type === "SpreadElement") &&
    optionValue(options, "queryKey") === undefined;
}

function optionValue(options: ESTree.ObjectExpression, name: string): Node | undefined {
  for (const property of options.properties) {
    if (property.type !== "Property" || property.computed) continue;
    if ((property.key.type === "Identifier" ? property.key.name : staticString(property.key)) === name) return property.value;
  }
  return undefined;
}

function isTypedClient(source: SourceCode, client: Identifier): boolean {
  const scope = source.getScope(client);
  const definitions = findVariable(scope, client.name)?.defs;
  const binding = definitions?.length === 1 ? definitions[0]?.name : undefined;
  const type = binding?.type === "Identifier" ? binding.typeAnnotation?.typeAnnotation : undefined;
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return false;
  const imported = findTypeBinding(source.getScope(type), type.typeName.name)?.defs[0];
  return imported?.type === "ImportBinding" && imported.node.type === "ImportSpecifier" &&
    imported.parent?.type === "ImportDeclaration" &&
    /^@tanstack\/[^/]+-query$/u.test(imported.parent.source.value) &&
    importSpecifierName(imported.node) === "QueryClient";
}
