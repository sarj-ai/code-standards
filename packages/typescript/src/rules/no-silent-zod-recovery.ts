/**
 * @fileoverview no-silent-zod-recovery — a schema must not hide a parse failure behind a legal value.
 *
 * `z.array(z.unknown())` whose rows are `flatMap`ped through `X.safeParse` with failures mapped to `[]`
 * drops rows the producer sent, `.catch([])` on a list of object rows empties the list for one invalid
 * row, and `.catch(value)` on a configuration schema turns a mistyped environment value into the
 * fallback. A callback that reads the parse error is not silent.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { ZOD_PARSE_METHODS, ZOD_STANDALONE_PARSE_FUNCTIONS, zodFactory, zodSchemaChain } from "./_zod-schema.js";

const NAME = "no-silent-zod-recovery";
const CONFIG_FILE = /(?:^|[/\\_.-])(?:env|config)\.[cm]?[jt]sx?$/u;
const OBJECT_ROW_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject"]);
const UNTYPED_ROW_FACTORIES: ReadonlySet<string> = new Set(["unknown", "any", "json"]);

function findNode(root: Node, predicate: (node: Node) => boolean): Node | null {
  let found: Node | null = null;
  const visit = (node: Node): boolean => {
    if (predicate(node)) found = node;
    return found !== null || forEachOwnAstChild(node, visit);
  };
  visit(root);
  return found;
}

/** `(row) => Row.safeParse(row).success` or `(row) => { const p = Row.safeParse(row); return p.success; }`. */
function filtersFailedRows(callback: Node, source: Readonly<SourceCode>): boolean {
  if (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") return false;
  const [param] = callback.params;
  const body = callback.body;
  if (param?.type !== "Identifier" || body === null) return false;
  return findNode(body, (node) => isRowSafeParseCall(node, param.name, source)) !== null;
}

/** `(row) => { const p = S.safeParse(row); … return []; }` or `… ? [p.data] : []` or `!p.success ? [] : [p.data]`. */
function dropsFailedRows(callback: Node, source: Readonly<SourceCode>): boolean {
  if (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") return false;
  const [param] = callback.params;
  const body = callback.body;
  if (param?.type !== "Identifier" || body === null) return false;
  const parses = findNode(body, (node) => isRowSafeParseCall(node, param.name, source)) !== null;
  return parses && findNode(body, (node) =>
    (node.type === "ReturnStatement" && isEmptyArray(node.argument)) ||
    (node.type === "ConditionalExpression" && (isEmptyArray(node.consequent) || isEmptyArray(node.alternate))) ||
    (node === body && isEmptyArray(node))) !== null;
}

function isRowSafeParseCall(node: Node, paramName: string, source: Readonly<SourceCode>): boolean {
  if (node.type !== "CallExpression" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (zodFactory(callee, source) === "safeParse") {
    const [, value] = node.arguments;
    const unwrapped = value !== undefined && value.type !== "SpreadElement" ? unwrapExpression(value) : null;
    return unwrapped?.type === "Identifier" && unwrapped.name === paramName;
  }
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "safeParse") return false;
  const [argument] = node.arguments;
  const unwrapped = argument !== undefined && argument.type !== "SpreadElement" ? unwrapExpression(argument) : null;
  return unwrapped?.type === "Identifier" && unwrapped.name === paramName;
}

function isEmptyArray(input: Node | null | undefined): boolean {
  if (input == null) return false;
  const node = unwrapExpression(input);
  return node.type === "ArrayExpression" && node.elements.length === 0;
}

/** `console.error("skipped row", parsed.error.issues)`: the drop leaves a trace. */
function readsParseError(callback: Node): boolean {
  return findNode(callback, (node) => node.type === "MemberExpression" && getPropertyName(node) === "error") !== null;
}

/** The receiver chain of the `.transform(…)` call whose callback contains `node`. */
function transformedSchema(node: Node, source: Readonly<SourceCode>): Node | null {
  for (let child = node, parent = parentOf(node); parent !== null; child = parent, parent = parentOf(parent)) {
    if (parent.type !== "CallExpression" || !parent.arguments.some((argument) => argument === child)) continue;
    const callee = unwrapExpression(parent.callee);
    if (callee.type === "MemberExpression" && getPropertyName(callee) === "transform" && zodSchemaChain(callee.object, source) !== null) return callee.object;
  }
  return null;
}

function isUnknownArray(node: Node, source: Readonly<SourceCode>): boolean {
  if (node.type !== "CallExpression" || node.optional) return false;
  if (zodFactory(node.callee, source) === "array") {
    const [element] = node.arguments;
    if (element === undefined || element.type === "SpreadElement") return false;
    const unwrapped = unwrapExpression(element);
    const factory = unwrapped.type === "CallExpression" ? zodFactory(unwrapped.callee, source) : null;
    return factory !== null && UNTYPED_ROW_FACTORIES.has(factory);
  }
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "array") return false;
  const receiver = unwrapExpression(callee.object);
  const factory = receiver.type === "CallExpression" ? zodFactory(receiver.callee, source) : null;
  return factory !== null && UNTYPED_ROW_FACTORIES.has(factory);
}

function isStaticFallback(argument: ESTree.Expression | ESTree.SpreadElement | undefined): boolean {
  if (argument === undefined || argument.type === "SpreadElement") return false;
  const fallback = unwrapExpression(argument);
  return fallback.type !== "ArrowFunctionExpression" && fallback.type !== "FunctionExpression";
}

/** `z.array(z.object({…})).catch([])`: the first invalid row replaces every valid one with nothing. */
function catchesObjectRowList(callee: ESTree.MemberExpression, fallback: Node | undefined, source: Readonly<SourceCode>): boolean {
  if (getPropertyName(callee) !== "catch" || !returnsEmptyArray(fallback)) return false;
  const list = zodSchemaChain(callee.object, source);
  if (list?.factory !== "array") return false;
  const [element] = list.base.arguments;
  if (element === undefined || element.type === "SpreadElement") return false;
  const schema = unwrapExpression(element);
  const row = zodSchemaChain(schema.type === "Identifier" ? stableConstInitializer(source, schema)?.value ?? schema : schema, source);
  return row !== null && OBJECT_ROW_FACTORIES.has(row.factory) && !row.methods.some(({ name }) => name === "keyof" || name === "catch");
}

function returnsEmptyArray(fallback: Node | undefined): boolean {
  if (fallback === undefined) return false;
  const value = unwrapExpression(fallback);
  return isEmptyArray(value.type === "ArrowFunctionExpression" ? value.body : value);
}

function isTopLevelStaticCatch(node: ESTree.CallExpression, source: Readonly<SourceCode>): boolean {
  const [schemaArg, fallbackArg] = node.arguments;
  return (
    zodFactory(node.callee, source) === "catch" &&
    schemaArg !== undefined &&
    schemaArg.type !== "SpreadElement" &&
    isStaticFallback(fallbackArg) &&
    zodSchemaChain(schemaArg, source) !== null
  );
}

/** Whether the schema holding `node`, or a same-file schema built from it, parses `process.env`. */
function parsesProcessEnv(node: Node, source: Readonly<SourceCode>): boolean {
  const pending: Node[] = [node];
  const seen = new Set<Node>();
  for (const start of pending) {
    for (let child = start, parent = parentOf(start); parent !== null; child = parent, parent = parentOf(parent)) {
      if (parent.type === "CallExpression" && isEnvParse(parent, child, source)) return true;
      if (parent.type.endsWith("Statement") || parent.type.endsWith("FunctionExpression")) break;
      if (parent.type !== "VariableDeclarator") continue;
      const { id } = parent;
      if (id.type !== "Identifier" || seen.has(parent)) break;
      seen.add(parent);
      const references = findVariable(source.getScope(id), id.name)?.references ?? [];
      pending.push(...references.map(({ identifier }) => identifier).filter((identifier) => identifier !== id));
      break;
    }
  }
  return false;
}

/** `schema.parse(process.env)` or `z.parse(schema, process.env)`, where `schema` is `child`. */
function isEnvParse(call: ESTree.CallExpression, child: Node, source: Readonly<SourceCode>): boolean {
  const [schema, ...input] = call.arguments;
  const callee = unwrapExpression(call.callee);
  const values = call.callee === child && callee.type === "MemberExpression" && ZOD_PARSE_METHODS.has(getPropertyName(callee) ?? "")
    ? call.arguments
    : schema === child && ZOD_STANDALONE_PARSE_FUNCTIONS.has(zodFactory(callee, source) ?? "") ? input : [];
  return values.some((value) => source.getText(value).includes("process.env"));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not recover from a Zod parse failure with a value that is also legal data.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      droppedRows: "Rows that fail this safeParse vanish from the list, so a producer change hides real records. Log the id and issues of each dropped row, or parse with `z.array(RowSchema)` if one bad row should fail the whole list.",
      droppedList: "One invalid row makes this `.catch([])` replace the whole list with an empty one, so real records look absent. Log the issues in a `.catch` callback, or remove the catch if one bad row should fail the parse; keep `.default([])` if the field can be missing.",
      configCatch: "`.catch(…)` turns a mistyped configuration value into the fallback. Remove the catch so the settings parse fails on an invalid value. Check deployed values first, including empty ones, or log the issues in a `.catch` callback.",
    },
  },
  createOnce(context) {
    let configFile = false;
    let mayReadConfig = false;
    const isConfigCatch = (node: Node): boolean => configFile || parsesProcessEnv(node, context.sourceCode);
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        configFile = CONFIG_FILE.test(context.filename);
        mayReadConfig = configFile || context.sourceCode.text.includes("process.env");
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression) {
        if (mayReadConfig && isTopLevelStaticCatch(node, context.sourceCode) && isConfigCatch(node)) {
          context.report({ node: node.callee, messageId: "configCatch" });
          return;
        }
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        const [argument] = node.arguments;
        if (
          argument !== undefined &&
          ((method === "flatMap" && dropsFailedRows(unwrapExpression(argument), context.sourceCode)) ||
            (method === "filter" && filtersFailedRows(unwrapExpression(argument), context.sourceCode))) &&
          !readsParseError(argument)
        ) {
          const schema = transformedSchema(node, context.sourceCode);
          const rows = schema === null ? null : findNode(schema, (child) => isUnknownArray(child, context.sourceCode));
          if (rows !== null) context.report({ node: rows, messageId: "droppedRows" });
          return;
        }
        if (catchesObjectRowList(callee, argument, context.sourceCode)) {
          context.report({ node: callee.property, messageId: "droppedList" });
          return;
        }
        if (
          method === "catch" &&
          mayReadConfig &&
          isStaticFallback(argument) &&
          zodSchemaChain(callee.object, context.sourceCode) !== null &&
          isConfigCatch(node)
        ) {
          context.report({ node: callee.property, messageId: "configCatch" });
        }
      },
    };
  },
});
