/**
 * @fileoverview no-search-param-filter-read-outside-parser — filter URL keys are parsed in one module.
 *
 * Reading a filter key straight from `URLSearchParams` in a component lets each reader
 * invent its own defaults, validation and spelling of the same filter. The configured
 * filter keys may be read only inside the configured parser modules.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, matchesAnyPattern, scopedFilename } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "no-search-param-filter-read-outside-parser";
const READ_METHODS: ReadonlySet<string> = new Set(["get", "getAll", "has"]);
const NAVIGATION_MODULES: ReadonlySet<string> = new Set(["next/navigation"]);
const SEARCH_PARAMS_HOOKS: ReadonlySet<string> = new Set(["useSearchParams"]);

type Options = readonly [{ filterKeys?: readonly string[]; parserModules?: readonly string[] }];

export default defineRule({
  meta: {
    defaultOptions: [{ filterKeys: [], parserModules: [] }],
    type: "problem",
    docs: { description: "Read configured filter keys from search params only inside the filter parser module.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        filterKeys: {
          description: "Search parameter names that belong to the shared filter parser. The rule reports nothing while this is empty.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
        parserModules: {
          description: "Glob patterns, relative to the working directory, of the modules allowed to read the filter keys.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noSearchParamFilterRead: "The `{{key}}` filter is read from search params here. Parse filter keys in the shared filter parser module and use its result, so every reader applies the same defaults and validation.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let filterKeys: ReadonlySet<string> = new Set();

    function isSearchParamsValue(node: Node): boolean {
      const value = unwrapExpression(node);
      if (value.type === "CallExpression") return isImportedCall(sourceCode, value, SEARCH_PARAMS_HOOKS, NAVIGATION_MODULES);
      if (value.type === "NewExpression") {
        const callee = unwrapExpression(value.callee);
        return callee.type === "Identifier" && callee.name === "URLSearchParams";
      }
      return value.type === "MemberExpression" && getPropertyName(value) === "searchParams";
    }

    function isSearchParamsReceiver(node: Node): boolean {
      const receiver = unwrapExpression(node);
      if (receiver.type !== "Identifier") return isSearchParamsValue(receiver);
      const definition = findVariable(sourceCode.getScope(receiver), receiver.name)?.defs[0];
      if (definition === undefined) return false;
      if (definition.node.type === "VariableDeclarator") return definition.node.init !== null && isSearchParamsValue(definition.node.init);
      const declared = definition.name;
      return definition.type === "Parameter" && declared.type === "Identifier" && declared.typeAnnotation != null &&
        /SearchParams/u.test(sourceCode.getText(declared.typeAnnotation));
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const [options] = context.options as unknown as Options;
        filterKeys = new Set(options.filterKeys ?? []);
        const file = { filename: context.filename, cwd: context.cwd };
        if (filterKeys.size === 0 || isTestFile(file) || isGeneratedFile(file, sourceCode.text)) return false;
        return !matchesAnyPattern(scopedFilename(file).replace(/^\.\//u, ""), options.parserModules ?? []);
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        const key = staticString(node.arguments[0]);
        if (method === null || !READ_METHODS.has(method) || key === null || !filterKeys.has(key)) return;
        if (isSearchParamsReceiver(callee.object)) context.report({ node, messageId: "noSearchParamFilterRead", data: { key } });
      },
    };
  },
});
