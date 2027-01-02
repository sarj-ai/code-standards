/**
 * @fileoverview require-csv-byte-order-mark — a CSV file that people download must start with a byte order mark.
 *
 * Excel reads a CSV file without the mark in the code page of Windows, so Arabic turns into garbage. The rule reports
 * only text that is visibly put together in the same file, because a helper from another file may add the mark itself.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { behindConstants, stableFunction } from "../utils/stable-value-binding.js";
import { docsUrl } from "../utils/docs-url.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isGlobalName } from "../utils/intl.js";
import { forEachAstChild, isErasedExpression, outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";

const NAME = "require-csv-byte-order-mark";
/** How many names, calls and operators are followed to the start of the text. */
const MAX_DEPTH = 12;

const CSV = /text\/csv/iu;
/** The mark itself, its escapes, its bytes, or a name for it. */
const MARK = /\uFEFF|\\u(?:FEFF|\{0*FEFF\})|0xFEFF|65279|0xEF\s*,\s*0xBB|\\xEF\\xBB|byte_?order_?mark|(?<![a-z])BOM(?![a-z])|(?:utf-?8|with|add|prepend)_?Bom(?![a-z])/iu;
/** UTF-8 CSV. A type that names another encoding is the author's choice. */
const UTF8_CSV_TYPE = /^\s*text\/csv\s*(?:;(?!.*charset\s*=\s*["']?(?!utf-?8)).*)?$/iu;
const ATTACHMENT = /^["'`]\s*attachment\b/iu;
const NON_ASCII = /[\u0080-\u{10FFFF}]/u;
/** What stands between two cells, with the quotes around them. */
const CELL_SEPARATOR = /^["']?\s?[,;\t]\s?["']?$/u;
const STARTS_WITH_SEPARATOR = /^["']?\s?[,;\t]/u;
const HOLDS_STATEMENTS = /Statement$|^SwitchCase$|^CatchClause$/u;
const BLOB: ReadonlySet<string> = new Set(["Blob"]);
const RESPONSE: ReadonlySet<string> = new Set(["Response", "NextResponse"]);
const HEADERS: ReadonlySet<string> = new Set(["Headers"]);
/** Methods that make one row per item, so the text starts in this file whatever the list holds. */
const BUILDS_ROWS: ReadonlySet<string> = new Set(["map", "flatMap"]);
const VISITS_ITEMS: ReadonlySet<string> = new Set(["filter", "flatMap", "forEach", "map"]);
/** Methods that keep the beginning of a list or text. */
const KEEPS_START: ReadonlySet<string> = new Set(["filter", "slice", "toSorted", "toString", "trim", "trimEnd"]);
/** Methods that can put a mark from elsewhere at the beginning of a list. */
const CHANGES_START: ReadonlySet<string> = new Set(["splice", "unshift"]);

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Start a downloaded CSV file with a byte order mark, so Excel reads Arabic correctly.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      missingMark:
        "Excel reads this CSV file in the code page of Windows and shows Arabic as garbage, because the file does not start with a byte order mark. Put `\\uFEFF` before the text.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    let blobs: Node[] = [];
    let hasDownload = false;

    return {
      before() {
        source = context.sourceCode;
        blobs = [];
        hasDownload = false;
        const file = { filename: context.filename, cwd: context.cwd };
        return CSV.test(source.text) && !MARK.test(source.text) &&
          !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, source.text);
      },
      NewExpression(node) {
        if (isGlobalName(source, node.callee, BLOB)) {
          if (isCsvBlobBuiltHere(node, source) && isOfferedAsUrl(node, source)) blobs.push(node);
        } else if (node.callee.type === "Identifier" && RESPONSE.has(node.callee.name) && isCsvResponseBuiltHere(node, source)) {
          context.report({ node, messageId: "missingMark" });
        }
      },
      AssignmentExpression({ left }) {
        if (left.type === "MemberExpression" && getPropertyName(left) === "download") hasDownload = true;
      },
      CallExpression({ callee, arguments: [name] }) {
        if (callee.type === "MemberExpression" && getPropertyName(callee) === "setAttribute" && staticValue(name)?.value === "download") hasDownload = true;
      },
      JSXAttribute({ name }) {
        if (name.type === "JSXIdentifier" && name.name === "download") hasDownload = true;
      },
      "Program:exit"() {
        if (!hasDownload) return;
        for (const node of blobs) context.report({ node, messageId: "missingMark" });
      },
    };
  },
});

function isCsvBlobBuiltHere({ arguments: [parts, options] }: ESTree.NewExpression, source: SourceCode): boolean {
  if (parts === undefined || options === undefined || !isUtf8Csv(optionOf(options, "type", source), source)) return false;
  const list = behindConstants(parts, source);
  const first = list.type === "ArrayExpression" ? list.elements[0] : undefined;
  if (first == null) return false;
  const isHere = first.type === "SpreadElement" ? isListBuiltHere(first.argument, source, 0) : isBuiltHere(first, source, 0);
  return isHere && mayHoldNonAscii(list, source);
}

// `URL.createObjectURL(blob)`, which tells a download from an upload in the same file.
function isOfferedAsUrl(blob: Node, source: SourceCode): boolean {
  const use = outerExpression(blob);
  const parent = parentOf(use);
  if (parent === null) return false;
  if (parent.type !== "VariableDeclarator" || parent.id.type !== "Identifier") return isObjectUrlArgument(use, parent);
  return findVariable(source.getScope(parent.id), parent.id.name)?.references.some(({ identifier }) => {
    const call = parentOf(identifier);
    return call !== null && isObjectUrlArgument(identifier, call);
  }) ?? false;
}

function isObjectUrlArgument(node: Node, call: Node): boolean {
  if (call.type !== "CallExpression" || call.arguments[0] !== node) return false;
  const callee = unwrapChain(call.callee);
  return callee.type === "MemberExpression" && getPropertyName(callee) === "createObjectURL";
}

function isCsvResponseBuiltHere({ arguments: [body, options] }: ESTree.NewExpression, source: SourceCode): boolean {
  const headers = body === undefined || options === undefined ? null : headersOf(options, source);
  if (body === undefined || headers === null || !isUtf8Csv(optionOf(headers, "content-type", source), source)) return false;
  const disposition = optionOf(headers, "content-disposition", source);
  return disposition !== null && ATTACHMENT.test(source.getText(behindConstants(disposition, source))) &&
    isBuiltHere(body, source, 0) && mayHoldNonAscii(body, source);
}

function headersOf(options: Node, source: SourceCode): Node | null {
  const headers = optionOf(options, "headers", source);
  if (headers === null) return null;
  const value = behindConstants(headers, source);
  return value.type === "NewExpression" && isGlobalName(source, value.callee, HEADERS) ? value.arguments[0] ?? null : value;
}

// The value of a name that nothing later can replace, compared without case because header names have none.
function optionOf(object: Node, name: string, source: SourceCode): Node | null {
  const value = behindConstants(object, source);
  if (value.type !== "ObjectExpression") return null;
  const last = value.properties.findLast((item) => item.type === "SpreadElement" || getPropertyName(item)?.toLowerCase() === name);
  return last?.type === "Property" ? last.value : null;
}

function isUtf8Csv(type: Node | null, source: SourceCode): boolean {
  const value = type === null ? null : fixedText(type, source);
  return value !== null && UTF8_CSV_TYPE.test(value);
}

// Whether the beginning of a text is written in this file, where the mark would be visible.
function isBuiltHere(node: Node, source: SourceCode, depth: number): boolean {
  if (depth > MAX_DEPTH) return false;
  const value = behindConstants(node, source);
  const text = staticValue(value)?.value;
  if (typeof text === "string") return text !== "";
  switch (value.type) {
    case "TemplateLiteral":
      return isTemplateBuiltHere(value, source, depth);
    case "BinaryExpression":
      return value.operator === "+" && startOfSum(value, source, depth);
    case "Identifier":
      return isGrowingText(value, source, depth);
    case "CallExpression":
      return isCallBuiltHere(value, source, depth);
    default:
      return false;
  }
}

// `${row.name},${row.city}` starts with a cell, but `${csv}\n` starts with whatever `csv` holds.
function isTemplateBuiltHere({ expressions: [first], quasis: [start, next] }: ESTree.TemplateLiteral, source: SourceCode, depth: number): boolean {
  if ((start !== undefined && start.value.cooked !== "") || (next !== undefined && STARTS_WITH_SEPARATOR.test(next.value.raw))) return true;
  return first !== undefined && isBuiltHere(first, source, depth + 1);
}

function startOfSum(sum: ESTree.BinaryExpression, source: SourceCode, depth: number): boolean {
  let start: Node = sum;
  let second: Node = sum.right;
  while (start.type === "BinaryExpression" && start.operator === "+") {
    second = start.right;
    start = unwrapChain(start.left);
  }
  return isBuiltHere(fixedText(start, source) === "" ? second : start, source, depth + 1);
}

// `let csv = "name,city\n"` that only grows with `csv += row`.
function isGrowingText(name: Identifier, source: SourceCode, depth: number): boolean {
  const variable = findVariable(source.getScope(name), name.name);
  const initial = variable === null ? null : initialValue(variable);
  const added = variable === null ? null : addedTexts(variable);
  if (initial === null || added === null) return false;
  const start = fixedText(initial, source) === "" ? added[0] : initial;
  return start !== undefined && isBuiltHere(start, source, depth + 1);
}

function initialValue({ defs }: TsVariable): Node | null {
  const declaration = defs.length === 1 ? defs[0]?.node : undefined;
  return declaration?.type === "VariableDeclarator" && declaration.id.type === "Identifier" ? declaration.init : null;
}

// What `+=` adds to a variable, or `null` if something else writes it.
function addedTexts({ references }: TsVariable): readonly Node[] | null {
  const added: Node[] = [];
  for (const reference of references) {
    if (!reference.isWrite() || reference.init === true) continue;
    const write = parentOf(reference.identifier);
    if (write?.type !== "AssignmentExpression" || write.operator !== "+=") return null;
    added.push(write.right);
  }
  return added;
}

function isCallBuiltHere(call: ESTree.CallExpression, source: SourceCode, depth: number): boolean {
  const callee = unwrapChain(call.callee);
  if (callee.type === "MemberExpression") {
    const method = getPropertyName(callee);
    if (method === "join") return joinsCells(call, source) || isListBuiltHere(callee.object, source, depth + 1);
    return method !== null && KEEPS_START.has(method) && isBuiltHere(callee.object, source, depth + 1);
  }
  const helper = stableFunction(source, callee);
  const result = helper === null ? null : onlyResult(helper, source);
  return result !== null && isBuiltHere(result, source, depth + 1);
}

// `COLUMNS.join(",")` makes one row of cells, wherever the columns come from.
function joinsCells({ arguments: [separator] }: ESTree.CallExpression, source: SourceCode): boolean {
  const text = separator === undefined ? null : fixedText(separator, source);
  return text !== null && CELL_SEPARATOR.test(text);
}

// Whether the first row that a `join` puts into the text is made in this file.
function isListBuiltHere(node: Node, source: SourceCode, depth: number): boolean {
  if (depth > MAX_DEPTH || changesStart(node, source)) return false;
  const list = behindConstants(node, source);
  if (list.type === "ArrayExpression") {
    const first = list.elements[0] ?? firstPushed(node, source);
    if (first === null) return false;
    return first.type === "SpreadElement" ? isListBuiltHere(first.argument, source, depth + 1) : isBuiltHere(first, source, depth + 1);
  }
  const callee = list.type === "CallExpression" ? unwrapChain(list.callee) : null;
  const method = callee?.type === "MemberExpression" ? getPropertyName(callee) : null;
  if (callee?.type !== "MemberExpression" || method === null) return false;
  return BUILDS_ROWS.has(method) || (KEEPS_START.has(method) && isListBuiltHere(callee.object, source, depth + 1));
}

// `lines.unshift(...)` and `lines[0] = ...`.
function changesStart(list: Node, source: SourceCode): boolean {
  return usesAsObject(list, source).some((member) => {
    const method = getPropertyName(member);
    const parent = parentOf(member);
    return (method !== null && CHANGES_START.has(method)) || (parent?.type === "AssignmentExpression" && parent.left === member);
  });
}

function firstPushed(list: Node, source: SourceCode): ESTree.Argument | null {
  for (const member of usesAsObject(list, source)) {
    const call = parentOf(member);
    if (getPropertyName(member) === "push" && call?.type === "CallExpression") return call.arguments[0] ?? null;
  }
  return null;
}

function usesAsObject(list: Node, source: SourceCode): readonly ESTree.MemberExpression[] {
  const name = unwrapChain(list);
  const variable = name.type === "Identifier" ? findVariable(source.getScope(name), name.name) : null;
  return variable?.references.flatMap(({ identifier }) => {
    const use = outerExpression(identifier);
    const member = parentOf(use);
    return member?.type === "MemberExpression" && member.object === use ? [member] : [];
  }) ?? [];
}

// The one text that a helper returns. An early `return ""` does not count.
function onlyResult(helper: FunctionNode, source: SourceCode): Node | null {
  if (helper.async || helper.generator || helper.body === null) return null;
  if (helper.body.type !== "BlockStatement") return helper.body;
  const results: Node[] = [];
  const collect = (node: Node): void => {
    if (node.type === "ReturnStatement" && node.argument !== null && fixedText(node.argument, source) !== "") results.push(node.argument);
    if (HOLDS_STATEMENTS.test(node.type)) forEachAstChild(node, source.visitorKeys, collect);
  };
  collect(helper.body);
  const [only, another] = results;
  return only !== undefined && another === undefined ? only : null;
}

// A template file with fixed English headers reads the same in every code page. Anything computed may hold Arabic.
function mayHoldNonAscii(root: Node, source: SourceCode): boolean {
  const seen = new Set<TsVariable>();
  const open: Node[] = [root];
  for (let node = open.pop(); node !== undefined; node = open.pop()) {
    const parts = partsOf(node, source, seen);
    if (parts === null) return true;
    open.push(...parts);
  }
  return false;
}

// What a node puts into the text, or `null` if that may hold other letters than ASCII.
function partsOf(node: Node, source: SourceCode, seen: Set<TsVariable>): readonly Node[] | null {
  if (isErasedExpression(node)) return [unwrapExpression(node)];
  switch (node.type) {
    case "Identifier":
      return valuesOf(node, source, seen);
    case "Literal":
      return typeof node.value === "string" && NON_ASCII.test(node.value) ? null : [];
    case "TemplateElement":
      return NON_ASCII.test(node.value.cooked ?? "") ? null : [];
    case "MemberExpression":
      return node.computed ? [node.object, node.property] : [node.object];
    case "Property":
      return node.computed ? [node.key, node.value] : [node.value];
    default:
      return childrenOf(node, source);
  }
}

// Every expression that a name can hold, or `null` if some value comes from elsewhere.
function valuesOf(name: Identifier, source: SourceCode, seen: Set<TsVariable>): readonly Node[] | null {
  const variable = findVariable(source.getScope(name), name.name);
  if (variable === null) return null;
  if (seen.has(variable)) return [];
  seen.add(variable);
  const definition = variable.defs[0]?.node;
  if (definition?.type === "ArrowFunctionExpression") return listBehindCallback(definition);
  if (definition?.type === "FunctionDeclaration" && variable.defs[0]?.type === "FunctionName") return [definition.body ?? definition];
  const initial = initialValue(variable);
  const added = addedTexts(variable);
  if (initial === null || added === null || usesAsObject(name, source).some((member) => getPropertyName(member) === "push")) return null;
  return [initial, ...added];
}

// The list whose items a callback gets: `ROWS` in `ROWS.map((row) => row.join(","))`.
function listBehindCallback(callback: ESTree.ArrowFunctionExpression): readonly Node[] | null {
  const call = parentOf(callback);
  const callee = call?.type === "CallExpression" ? unwrapChain(call.callee) : null;
  const method = callee?.type === "MemberExpression" ? getPropertyName(callee) : null;
  return callee?.type === "MemberExpression" && method !== null && VISITS_ITEMS.has(method) ? [callee.object] : null;
}

function childrenOf(node: Node, source: SourceCode): readonly Node[] {
  const children: Node[] = [];
  forEachAstChild(node, source.visitorKeys, (child) => {
    if (!child.type.startsWith("TSType")) children.push(child);
  });
  return children;
}

function fixedText(node: Node, source: SourceCode): string | null {
  const value = staticValue(behindConstants(node, source))?.value;
  return typeof value === "string" ? value : null;
}
