/**
 * @fileoverview require-stream-encoding — report Node stream chunks that become text one at a time.
 *
 * A chunk ends after any byte. A letter of two or more bytes that is split between two chunks turns into replacement characters.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { isFunction, outerExpression, parentOf, rootIdentifier, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { getPropertyName, staticString, variableOf } from "../utils/static-string.js";
import { calledName, isProductCode } from "./_server-reads.js";

const NAME = "require-stream-encoding";
const LISTENS: ReadonlySet<string> = new Set(["addListener", "on"]);
const CHAINS: ReadonlySet<string> = new Set([...LISTENS, "once", "setEncoding"]);
const OUTPUTS: ReadonlySet<string> = new Set(["stderr", "stdout"]);
const STARTS_PROCESS: ReadonlySet<string> = new Set(["fork", "spawn"]);
const HTTP_MODULES: ReadonlySet<string> = new Set(["http", "https"]);
const UTF8: ReadonlySet<string> = new Set(["utf-8", "utf8"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Set the encoding of a Node stream before its chunks are joined as text", url: docsUrl(NAME) },
    schema: [],
    messages: {
      requireStreamEncoding:
        "A chunk can end in the middle of a letter. Arabic letters and emoji take two to four bytes, so the two halves become `\uFFFD` and nothing fails. Call `{{stream}}.setEncoding(\"utf8\")` before reading, or use `text()` from `node:stream/consumers`.",
    },
  },
  createOnce(context) {
    let reads: { readonly chunk: Identifier; readonly stream: Node }[] = [];
    let encoded: Node[] = [];
    return {
      before(): boolean | void {
        reads = [];
        encoded = [];
        const { text } = context.sourceCode;
        if (!/["'`]data["'`]|\bfor await\b/u.test(text) || !/\b(?:createReadStream|createServer|fork|https?|IncomingMessage|spawn|stdin)\b/u.test(text) || !isProductCode(context)) return false;
      },
      CallExpression(node): void {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        if (method === "setEncoding") encoded.push(chainStart(callee.object));
        const [event, listener] = node.arguments;
        if (method === null || !LISTENS.has(method) || staticString(event) !== "data" || listener === undefined || !isFunction(listener)) return;
        const chunk = listener.params[0];
        if (chunk?.type === "Identifier") reads.push({ chunk, stream: chainStart(callee.object) });
      },
      ForOfStatement(node): void {
        if (!node.await || node.left.type !== "VariableDeclaration") return;
        const chunk = node.left.declarations[0]?.id;
        if (chunk?.type === "Identifier") reads.push({ chunk, stream: node.right });
      },
      "Program:exit"(): void {
        const { sourceCode } = context;
        if (encoded.some((stream) => isAlias(stream, sourceCode))) return;
        for (const { chunk, stream } of reads) {
          if (!yieldsBytes(stream, sourceCode) || encoded.some((other) => isSameStream(other, stream, sourceCode))) continue;
          const joined = joinedChunk(chunk, sourceCode);
          if (joined !== null) context.report({ node: joined, messageId: "requireStreamEncoding", data: { stream: streamText(stream, sourceCode) } });
        }
      },
    };
  },
});

// `child.stdout` in `child.stdout.on("error", log).setEncoding("utf8")`, because these methods return the stream.
function chainStart(input: Node): Node {
  const stream = unwrapExpression(input);
  if (stream.type !== "CallExpression") return stream;
  const callee = unwrapExpression(stream.callee);
  return callee.type === "MemberExpression" && CHAINS.has(getPropertyName(callee) ?? "") ? chainStart(callee.object) : stream;
}

// A variable that holds a stream from elsewhere, such as each of `[child.stdout, child.stderr]`. Which one is not followed.
function isAlias(stream: Node, source: SourceCode): boolean {
  const definition = variableOf(stream, source)?.defs[0]?.node;
  return definition?.type === "VariableDeclarator" && !(definition.init && opensFile(unwrapExpression(definition.init), source));
}

// Whether the stream is one that Node opens without an encoding.
function yieldsBytes(input: Node, source: SourceCode): boolean {
  const stream = unwrapExpression(input);
  if (stream.type === "CallExpression") return opensFile(stream, source);
  if (stream.type === "Identifier") {
    const definition = variableOf(stream, source)?.defs[0];
    if (definition?.type === "Parameter") return isIncomingMessage(definition.name, definition.node, source);
    const value = definition?.node.type === "VariableDeclarator" ? definition.node.init : null;
    return value != null && opensFile(unwrapExpression(value), source);
  }
  if (stream.type !== "MemberExpression") return false;
  const owner = unwrapExpression(stream.object);
  const property = getPropertyName(stream);
  if (owner.type !== "Identifier" || property === null) return false;
  const definition = variableOf(owner, source)?.defs[0]?.node;
  if (owner.name === "process" && definition?.type !== "VariableDeclarator") return property === "stdin";
  const value = definition?.type === "VariableDeclarator" && definition.init ? unwrapExpression(definition.init) : null;
  // `exec` and `execFile` set the encoding themselves.
  return OUTPUTS.has(property) && value?.type === "CallExpression" && STARTS_PROCESS.has(nodeFunction(value, source) ?? "");
}

function opensFile(node: Node, source: SourceCode): boolean {
  if (node.type !== "CallExpression" || nodeFunction(node, source) !== "createReadStream") return false;
  const [path, options] = node.arguments;
  return path !== undefined && options === undefined && path.type !== "ObjectExpression" && path.type !== "SpreadElement";
}

// The name of the called function, unless the repository wrote it itself.
function nodeFunction(call: ESTree.CallExpression, source: SourceCode): string | null {
  const callee = unwrapExpression(call.callee);
  const origin = variableOf(callee, source)?.defs[0]?.parent;
  return origin?.type === "ImportDeclaration" && origin.source.value.startsWith(".") ? null : calledName(callee);
}

// A request or a response of `node:http`, by its type or by the call that hands it over.
function isIncomingMessage(parameter: Node, owner: Node, source: SourceCode): boolean {
  if (parameter.type !== "Identifier" || !isFunction(owner)) return false;
  const type = parameter.typeAnnotation?.typeAnnotation;
  if (type !== undefined) return type.type === "TSTypeReference" && /(?:^|\.)IncomingMessage$/u.test(source.getText(type.typeName));
  const call = parentOf(owner);
  if (call?.type !== "CallExpression" || owner.params[0] !== parameter) return false;
  const callee = unwrapExpression(call.callee);
  const name = calledName(callee);
  if (name === "createServer") return true;
  const api = callee.type === "MemberExpression" ? unwrapExpression(callee.object) : null;
  return (name === "get" || name === "request") && api?.type === "Identifier" && HTTP_MODULES.has(api.name);
}

function isSameStream(left: Node, right: Node, source: SourceCode): boolean {
  if (streamText(left, source) !== streamText(right, source)) return false;
  const [first, second] = [left, right].map((node) => rootIdentifier(unwrapExpression(node)));
  return first && second ? variableOf(first, source) === variableOf(second, source) : first === second;
}

function streamText(stream: Node, source: SourceCode): string {
  return source.getText(unwrapExpression(stream)).replaceAll(/[!?\s]/gu, "");
}

// Where the chunk becomes part of a text. Code that changes the chunk or asks for its type may decode it in another way.
function joinedChunk(chunk: Node, source: SourceCode): Node | null {
  const uses = (variableOf(chunk, source)?.references ?? []).filter((reference) => !reference.init);
  if (uses.some((reference) => reference.isWrite())) return null;
  const isChecked = uses.some(({ identifier }) => {
    const parent = parentOf(identifier);
    return parent?.type === "UnaryExpression" && parent.operator === "typeof";
  });
  return uses.find(({ identifier }) => (!isChecked || asText(identifier) !== null) && joinsText(identifier, source))?.identifier ?? null;
}

// Whether the chunk, as text, is added to a string or a list.
function joinsText(chunk: Node, source: SourceCode): boolean {
  const text = asText(chunk);
  if (text === null) return addition(chunk) === "string";
  if (addition(text) !== null) return true;
  const declarator = parentOf(outerExpression(text));
  if (declarator?.type !== "VariableDeclarator") return false;
  return variableOf(declarator.id, source)?.references.some(({ identifier }) => addition(identifier) !== null) ?? false;
}

// What this value is added to: a string with `+=`, or a list with `push`.
function addition(input: Node): "list" | "string" | null {
  const value = outerExpression(input);
  const parent = parentOf(value);
  if (parent?.type === "ConditionalExpression" && parent.test !== value) return addition(parent);
  if (parent?.type === "AssignmentExpression") return parent.operator === "+=" && parent.right === value ? "string" : null;
  if (parent?.type !== "CallExpression" || calledName(unwrapExpression(parent.callee)) !== "push") return null;
  return parent.arguments.some((argument) => argument === value) ? "list" : null;
}

// `String(chunk)`, `chunk.toString()`, `chunk.toString("utf8")` or `${chunk}`.
function asText(chunk: Node): Node | null {
  const value = outerExpression(chunk);
  const parent = parentOf(value);
  if (parent?.type === "TemplateLiteral") return parent;
  if (parent?.type === "CallExpression") return parent.callee.type === "Identifier" && parent.callee.name === "String" && parent.arguments[0] === value ? parent : null;
  if (parent?.type !== "MemberExpression" || parent.object !== value || getPropertyName(parent) !== "toString") return null;
  const call = parentOf(parent);
  if (call?.type !== "CallExpression" || call.callee !== parent) return null;
  const [encoding] = call.arguments;
  return encoding === undefined || UTF8.has(staticString(encoding) ?? "") ? call : null;
}
