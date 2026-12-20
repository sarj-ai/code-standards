/**
 * @fileoverview no-search-param-filter-read-outside-parser — filter URL keys are parsed in one module.
 *
 * Reading a filter key straight from `URLSearchParams` in a component lets each reader
 * invent its own defaults, validation and spelling of the same filter. The configured
 * filter keys may be read only inside the configured parser modules.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, matchesAnyPattern, scopedFilename } from "../utils/paths.js";
import { findVariable, getPropertyName, scopedStaticString } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "no-search-param-filter-read-outside-parser";
const READ_METHODS: ReadonlySet<string> = new Set(["get", "getAll", "has"]);
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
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

    function isSearchParamsReceiver(node: Node): boolean {
      const receiver = unwrapExpression(node);
      if (receiver.type !== "Identifier") return isSearchParamsValue(receiver);
      const definition = findVariable(sourceCode.getScope(receiver), receiver.name)?.defs[0];
      if (definition === undefined) return false;
      if (definition.node.type === "VariableDeclarator" && definition.node.id.type === "ObjectPattern") {
        const property = parentOf(definition.name);
        return property?.type === "Property" && getPropertyName(property) === "searchParams";
      }
      if (definition.node.type === "VariableDeclarator") return definition.node.init !== null && isSearchParamsValue(definition.node.init);
      const declared = definition.name;
      return definition.type === "Parameter" && declared.type === "Identifier" && declared.typeAnnotation != null &&
        /SearchParams/u.test(sourceCode.getText(declared.typeAnnotation));
    }

    function isSearchParamsValue(node: Node): boolean {
      const value = unwrapExpression(node);
      if (value.type === "CallExpression") return isImportedCall(sourceCode, value, SEARCH_PARAMS_HOOKS, NAVIGATION_MODULES);
      if (value.type === "NewExpression") {
        const callee = unwrapExpression(value.callee);
        if (callee.type === "Identifier") return callee.name === "URLSearchParams";
        if (callee.type === "MemberExpression" && getPropertyName(callee) === "URLSearchParams") {
          const receiver = unwrapExpression(callee.object);
          return receiver.type === "Identifier" && GLOBAL_RECEIVERS.has(receiver.name);
        }
        return false;
      }
      return value.type === "MemberExpression" && getPropertyName(value) === "searchParams";
    }

    /** A plain object of the params: the page `searchParams` prop, or `Object.fromEntries` of a params object. */
    function isParamsRecord(node: Node): boolean {
      const value = withoutAwait(node);
      if (value.type === "MemberExpression") {
        if (getPropertyName(value) !== "searchParams") return false;
        const owner = withoutAwait(value.object);
        return owner.type === "Identifier" && findVariable(sourceCode.getScope(owner), owner.name)?.defs[0]?.type === "Parameter";
      }
      if (value.type === "CallExpression") {
        const callee = unwrapExpression(value.callee);
        const [source] = value.arguments;
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "fromEntries" || source === undefined) return false;
        const entries = unwrapExpression(source);
        const params = entries.type === "CallExpression" && unwrapExpression(entries.callee).type === "MemberExpression" ? unwrapExpression(entries.callee) : null;
        return isSearchParamsReceiver(params !== null && params.type === "MemberExpression" && getPropertyName(params) === "entries" ? params.object : entries);
      }
      if (value.type !== "Identifier") return false;
      const definition = findVariable(sourceCode.getScope(value), value.name)?.defs[0];
      if (definition === undefined) return false;
      if (definition.type === "Parameter") return value.name === "searchParams";
      if (definition.node.type === "VariableDeclarator" && definition.node.id.type === "Identifier") {
        return definition.node.init !== null && definition.node.init !== undefined && isParamsRecord(definition.node.init);
      }
      return false;
    }

    function withoutAwait(node: Node): Node {
      const value = unwrapExpression(node);
      return value.type === "AwaitExpression" ? withoutAwait(value.argument) : value;
    }

    function report(node: Node, key: string): void {
      context.report({ node, messageId: "noSearchParamFilterRead", data: { key } });
    }

    function isDestructuredReadMethod(identifier: Extract<Node, { type: "Identifier" }>): boolean {
      const definition = findVariable(sourceCode.getScope(identifier), identifier.name)?.defs[0];
      if (definition?.node.type !== "VariableDeclarator" || definition.node.id.type !== "ObjectPattern" || definition.node.init === null) {
        return false;
      }
      const property = parentOf(definition.name);
      const method = property?.type === "Property" ? getPropertyName(property) : null;
      return method !== null && READ_METHODS.has(method) && isSearchParamsReceiver(definition.node.init);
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
        const [argument] = node.arguments;
        const key = argument === undefined ? null : scopedStaticString(argument, sourceCode);
        if (key === null || !filterKeys.has(key)) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier") {
          if (isDestructuredReadMethod(callee)) report(node, key);
          return;
        }
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        if (method !== null && READ_METHODS.has(method) && isSearchParamsReceiver(callee.object)) report(node, key);
      },
      MemberExpression(node: ESTree.MemberExpression) {
        const key = node.computed ? scopedStaticString(node.property, sourceCode) : getPropertyName(node);
        if (key === null || !filterKeys.has(key) || !isParamsRecord(node.object)) return;
        report(node, key);
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.id.type !== "ObjectPattern" || node.init === null || node.init === undefined || !isParamsRecord(node.init)) return;
        for (const property of node.id.properties) {
          if (property.type !== "Property") continue;
          const key = property.computed ? scopedStaticString(property.key, sourceCode) : getPropertyName(property);
          if (key !== null && filterKeys.has(key)) report(property, key);
        }
      },
    };
  },
});
