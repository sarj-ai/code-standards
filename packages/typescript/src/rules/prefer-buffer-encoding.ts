/**
 * @fileoverview prefer-buffer-encoding — server code lets `Buffer` write hex, base64 and base64url.
 *
 * Reported only where `_has-buffer` proves that `Buffer` exists.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, localValue, stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticString, staticValue } from "../utils/static-string.js";
import { hasBuffer } from "./_has-buffer.js";

const NAME = "prefer-buffer-encoding";
const BYTE_CLASSES: ReadonlySet<string> = new Set(["Buffer", "Uint8Array", "Uint8ClampedArray"]);
const BASE64URL_STEPS: ReadonlyMap<string, string> = new Map([["+", "-"], ["/", "_"], ["=", ""]]);

interface MethodCall {
  readonly object: Node;
  readonly arguments: readonly Node[];
}

type ConversionMethod =
  | "encode" | "from" | "fromCharCode" | "fromCodePoint" | "getRandomValues" | "join" | "map"
  | "padStart" | "replace" | "replaceAll" | "slice" | "stringify" | "subarray" | "toString";

function methodCall(node: Node, method: ConversionMethod): MethodCall | null {
  const call = unwrapExpression(node);
  if (call.type !== "CallExpression") return null;
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" && getPropertyName(callee) === method
    ? { object: unwrapExpression(callee.object), arguments: call.arguments } : null;
}

function isGlobal(node: Node, name: string, source: SourceCode): boolean {
  return node.type === "Identifier" && node.name === name && isUnshadowedGlobal(source, node);
}

/** What a function gives back when it does nothing else. */
function onlyResult(node: ESTree.Function | ESTree.ArrowFunctionExpression): Node | null {
  if (node.async || node.body === null) return null;
  if (node.body.type !== "BlockStatement") return unwrapExpression(node.body);
  const [statement] = node.body.body;
  return node.body.body.length === 1 && statement?.type === "ReturnStatement" && statement.argument !== null ? unwrapExpression(statement.argument) : null;
}

/** What a callback writes for one byte: two hex digits, or the character with the same number. */
type ByteWriter = (result: Node, byte: string, source: SourceCode) => boolean;

/** `byte.toString(16).padStart(2, "0")` */
const writesHex: ByteWriter = (result, byte) => {
  const pad = methodCall(result, "padStart");
  const digits = pad === null ? null : methodCall(pad.object, "toString");
  return digits?.object.type === "Identifier" && digits.object.name === byte &&
    argumentsAre(digits.arguments, 16) && pad !== null && argumentsAre(pad.arguments, 2, "0");
};

const writesCharacter: ByteWriter = (result, byte, source) => characterOf(result, source) === byte;

/** The code of `value` in `String.fromCharCode(value)`. Several values are not one character per byte. */
function characterOf(node: Node, source: SourceCode): string | null {
  const call = methodCall(node, "fromCharCode") ?? methodCall(node, "fromCodePoint");
  const [value] = call?.arguments ?? [];
  return call !== null && value !== undefined && call.arguments.length === 1 && isGlobal(call.object, "String", source)
    ? source.getText(unwrapExpression(value)) : null;
}

function argumentsAre(given: readonly Node[], ...expected: readonly unknown[]): boolean {
  return given.length === expected.length && given.every((argument, index) => staticValue(argument)?.value === expected[index]);
}

/** `[...bytes].map(write).join("")` or `Array.from(bytes, write).join("")`, where `write` may be a local name. */
function joinsBytes(node: Node, writes: ByteWriter, source: SourceCode): boolean {
  const joined = methodCall(node, "join");
  if (joined === null || !argumentsAre(joined.arguments, "")) return false;
  const constant = joined.object.type === "Identifier" ? stableConstInitializer(source, joined.object) : null;
  const unchanged = constant?.variable.references.every(({ identifier, init }) => init === true || readsWhole(identifier, source)) === true;
  const list = constant !== null && unchanged ? constant.value : joined.object;
  const mapped = methodCall(list, "map");
  const from = methodCall(list, "from");
  const given = mapped?.arguments[0] ?? from?.arguments[1];
  const callback = given?.type === "Identifier" ? localValue(source, given) : given;
  if (callback == null || !isFunction(callback)) return false;
  const bytes = mapped !== null ? copiedElements(mapped.object, source) : from !== null && isGlobal(from.object, "Array", source) ? from.arguments[0] : null;
  const [byte] = callback.params;
  const result = onlyResult(callback);
  return bytes != null && isBytes(bytes, source) && byte?.type === "Identifier" && result !== null && writes(result, byte.name, source);
}

function copiedElements(node: Node, source: SourceCode): Node | null {
  if (node.type === "ArrayExpression") {
    const [element] = node.elements;
    return node.elements.length === 1 && element?.type === "SpreadElement" ? element.argument : null;
  }
  const from = methodCall(node, "from");
  const [copied, callback] = from?.arguments ?? [];
  return from !== null && isGlobal(from.object, "Array", source) && callback === undefined ? copied ?? null : null;
}

/** Colour channels, code points and other typed arrays can exceed one byte, so the value must come from a byte array. */
function isBytes(node: Node, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") {
    const initializer = stableConstInitializer(source, value);
    return isByteType(annotationOf(value, source), source) || initializer !== null && isBytes(initializer.value, source);
  }
  if (value.type === "AwaitExpression") return isBytes(value.argument, source);
  if (value.type === "NewExpression") return isByteClass(value.callee, source);
  if (value.type === "ConditionalExpression") {
    const test = source.getText(value.test);
    return [value.consequent, value.alternate].every((branch) => test === `${source.getText(branch)} instanceof Uint8Array` || isBytes(branch, source));
  }
  if (value.type !== "CallExpression") return false;
  if (value.callee.type === "Identifier") {
    const called = localValue(source, value.callee);
    return called !== null && isFunction(called) && isByteType(called.returnType?.typeAnnotation, source);
  }
  const part = methodCall(value, "slice") ?? methodCall(value, "subarray");
  if (part !== null) return isBytes(part.object, source);
  const random = methodCall(value, "getRandomValues");
  if (random !== null) return isGlobal(random.object, "crypto", source) && random.arguments[0] !== undefined && isBytes(random.arguments[0], source);
  const encoder = methodCall(value, "encode")?.object;
  if (encoder?.type === "NewExpression") return isGlobal(encoder.callee, "TextEncoder", source);
  const made = methodCall(value, "from");
  return made !== null && isByteClass(made.object, source);
}

function isByteClass(node: Node, source: SourceCode): boolean {
  return node.type === "Identifier" && BYTE_CLASSES.has(node.name) && isUnshadowedGlobal(source, node);
}

function annotationOf(identifier: Identifier, source: SourceCode): Node | undefined {
  const definitions = findVariable(source.getScope(identifier), identifier.name)?.defs;
  const name = definitions?.length === 1 ? definitions[0]?.name : undefined;
  return name?.type === "Identifier" ? name.typeAnnotation?.typeAnnotation : undefined;
}

function isByteType(type: Node | undefined, source: SourceCode): boolean {
  if (type?.type === "TSUnionType") return type.types.every((member) => isByteType(member, source));
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return false;
  if (type.typeName.name === "Promise") return isByteType(type.typeArguments?.params[0], source);
  return isByteClass(type.typeName, source);
}

/** The base64 text that the three replacements make safe for a URL, here or in a local function that does nothing else. */
function base64urlSource(node: Node, source: SourceCode): Node | null {
  const call = unwrapExpression(node);
  if (call.type !== "CallExpression" || call.callee.type !== "Identifier" || call.arguments.length !== 1) return replacedText(node, source);
  const repair = localValue(source, call.callee);
  const result = repair !== null && isFunction(repair) ? onlyResult(repair) : null;
  const text = result === null ? null : replacedText(result, source);
  const [parameter] = repair !== null && isFunction(repair) ? repair.params : [];
  return text?.type === "Identifier" && parameter?.type === "Identifier" && text.name === parameter.name ? call.arguments[0] ?? null : null;
}

function replacedText(node: Node, source: SourceCode): Node | null {
  const steps = new Set<string>();
  let current = node;
  while (steps.size < BASE64URL_STEPS.size) {
    const found = base64urlStep(current, source);
    if (found === null) return null;
    steps.add(found.step);
    current = found.object;
  }
  return current;
}

/** `+` for a call that replaces every plus by a minus, and so on, or null when it does something else. */
function base64urlStep(node: Node, source: SourceCode): { readonly step: string; readonly object: Node } | null {
  const all = methodCall(node, "replaceAll");
  const call = all ?? methodCall(node, "replace");
  const [searched, replacement] = call?.arguments ?? [];
  if (call === null || searched === undefined || replacement === undefined) return null;
  const step = searchedCharacter(searched, all !== null, source);
  return step !== null && staticString(replacement) === BASE64URL_STEPS.get(step) ? { step, object: call.object } : null;
}

function searchedCharacter(node: Node, all: boolean, source: SourceCode): string | null {
  const constant = node.type === "Identifier" ? stableConstInitializer(source, node)?.value : node;
  const value = staticValue(constant)?.value;
  if (typeof value === "string") return all && BASE64URL_STEPS.has(value) ? value : null;
  if (!(value instanceof RegExp)) return null;
  if (value.source === "=+$") return "=";
  const character = value.source.replace(/^\\|^\[(?=.\]$)|(?<=^\[.)\]$/gu, "");
  return value.global && BASE64URL_STEPS.has(character) ? character : null;
}

/** The `btoa(…)` call itself or behind a constant. A parameter is already base64, so the advice would encode it twice. */
function btoaCall(node: Node, source: SourceCode): ESTree.CallExpression | null {
  const value = unwrapExpression(node);
  if (value.type === "CallExpression") return isGlobal(value.callee, "btoa", source) ? value : null;
  const initializer = value.type === "Identifier" ? stableConstInitializer(source, value) : null;
  return initializer === null ? null : btoaCall(initializer.value, source);
}

/** Whether a string has one character for each byte of a byte array. */
function holdsBytes(node: Node | undefined, source: SourceCode): boolean {
  if (node === undefined) return false;
  const value = unwrapExpression(node);
  if (value.type === "Identifier") {
    const initializer = stableConstInitializer(source, value);
    return initializer === null ? collectsBytes(value, source) : holdsBytes(initializer.value, source);
  }
  if (characterOf(value, source) !== null) {
    const [spread] = value.type === "CallExpression" ? value.arguments : [];
    return spread?.type === "SpreadElement" && isBytes(spread.argument, source);
  }
  const list = methodCall(value, "join");
  return joinsBytes(value, writesCharacter, source) ||
    list?.object.type === "Identifier" && argumentsAre(list.arguments, "") && collectsBytes(list.object, source);
}

/** Text or a list that one loop beside its declaration fills, and that is then only joined or given to `btoa`. */
function collectsBytes(identifier: Identifier, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  const declarator = variable?.defs[0]?.node;
  if (variable === null || declarator?.type !== "VariableDeclarator" || !isEmpty(declarator.init)) return false;
  const uses = variable.references.filter(({ init }) => init !== true).map(({ identifier: used }) => used);
  const [loop] = uses.flatMap((used) => fillingLoop(used, source) ?? []);
  const block = parentOf(declarator);
  return loop !== undefined && block !== null && parentOf(loop) === parentOf(block) &&
    uses.every((used) => used.range[0] < loop.range[1] ? fillingLoop(used, source) !== null : readsWhole(used, source));
}

function readsWhole(used: Node, source: SourceCode): boolean {
  const parent = parentOf(used);
  return parent?.type === "MemberExpression" ? getPropertyName(parent) === "join" : parent?.type === "CallExpression" && isGlobal(parent.callee, "btoa", source);
}

/** The loop whose whole body is `text += String.fromCharCode(byte)` or `parts.push(String.fromCharCode(byte))`. */
function fillingLoop(used: Node, source: SourceCode): Node | null {
  const parent = parentOf(used);
  const append = parent?.type === "MemberExpression" && getPropertyName(parent) === "push" ? parentOf(parent) : parent;
  let added: Node | undefined;
  if (append?.type === "AssignmentExpression" && append.operator === "+=" && append.left === used) added = append.right;
  if (append?.type === "CallExpression" && append !== parent && append.arguments.length === 1) [added] = append.arguments;
  const statement = append == null ? null : parentOf(append);
  const body = statement === null ? null : parentOf(statement);
  const loop = body?.type === "BlockStatement" && body.body.length === 1 ? parentOf(body) : body;
  const part = added === undefined ? null : characterOf(added, source);
  return loop !== null && part !== null && loopParts(loop, source).includes(part) ? loop : null;
}

/** The code that stands for the next bytes in a loop from the first byte to the last. */
function loopParts(loop: Node, source: SourceCode): readonly string[] {
  if (loop.type === "ForOfStatement") {
    const name = loop.left.type === "VariableDeclaration" ? loop.left.declarations[0]?.id : undefined;
    return name?.type === "Identifier" && isBytes(loop.right, source) ? [name.name] : [];
  }
  if (loop.type !== "ForStatement" || loop.init?.type !== "VariableDeclaration" || loop.test?.type !== "BinaryExpression" || loop.update === null) return [];
  const [start] = loop.init.declarations;
  const length = loop.test.right;
  if (start?.id.type !== "Identifier" || staticValue(start.init)?.value !== 0 || length.type !== "MemberExpression" || !isBytes(length.object, source)) return [];
  const index = start.id.name;
  const bytes = source.getText(length.object);
  if (source.getText(loop.test) !== `${index} < ${bytes}.length`) return [];
  const update = source.getText(loop.update);
  if (update === `${index}++`) return [`${bytes}[${index}]`];
  const end = update.replace(`${index} += `, `${index} + `);
  return update === end ? [] : [`...${bytes}.subarray(${index}, ${end})`, `...${bytes}.subarray(${index}, Math.min(${end}, ${bytes}.length))`];
}

function isEmpty(node: Node | null): boolean {
  return node?.type === "ArrayExpression" ? node.elements.length === 0 : staticValue(node)?.value === "";
}

/** JSON, or a parameter of a private function that only receives JSON. Another template or literal may hold bytes. */
function isText(node: Node | undefined, source: SourceCode): boolean {
  if (node === undefined) return false;
  const value = unwrapExpression(node);
  const json = methodCall(value, "stringify");
  if (json !== null) return isGlobal(json.object, "JSON", source);
  if (value.type !== "Identifier") return false;
  const initializer = stableConstInitializer(source, value);
  return initializer === null ? receivesText(value, source) : isText(initializer.value, source);
}

function receivesText(identifier: Identifier, source: SourceCode): boolean {
  const parameter = findVariable(source.getScope(identifier), identifier.name);
  const definition = parameter?.defs[0];
  if (parameter === null || definition?.type !== "Parameter" || !stableValueBinding(parameter)) return false;
  const owner = definition.node;
  const name = isFunction(owner) ? privateName(owner) : null;
  if (!isFunction(owner) || name === null) return false;
  const index = owner.params.findIndex((candidate) => candidate === definition.name);
  const uses = findVariable(source.getScope(name), name.name)?.references.filter((reference) => !reference.isWrite()) ?? [];
  return index !== -1 && uses.length > 0 && uses.every(({ identifier: used }) => {
    const call = parentOf(used);
    const argument = call?.type === "CallExpression" && call.callee === used ? call.arguments[index] : undefined;
    return argument?.type !== "Identifier" && isText(argument, source);
  });
}

function privateName(node: ESTree.Function | ESTree.ArrowFunctionExpression): Identifier | null {
  const declaration = node.type === "FunctionDeclaration" ? node : parentOf(node);
  if (declaration?.type !== "FunctionDeclaration" && declaration?.type !== "VariableDeclarator" || declaration.id?.type !== "Identifier") return null;
  const statement = declaration.type === "FunctionDeclaration" ? declaration : parentOf(declaration);
  return statement === null || parentOf(statement)?.type === "ExportNamedDeclaration" ? null : declaration.id;
}

/** `Buffer.from(bytes)` does not compile for `ArrayBuffer | Uint8Array`, and `new Uint8Array(bytes)` not for a `DataView`. */
function mayBeArrayBuffer(node: Node, source: SourceCode): boolean {
  return enclosingFunction(node)?.params.some((parameter) => {
    const type = parameter.type === "Identifier" ? annotationOf(parameter, source) : undefined;
    return type?.type === "TSUnionType" && type.types.some(isArrayBuffer) && type.types.every((member) => isArrayBuffer(member) || isByteType(member, source));
  }) ?? false;
}

function isArrayBuffer(type: Node): boolean {
  return type.type === "TSTypeReference" && type.typeName.type === "Identifier" && type.typeName.name === "ArrayBuffer";
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Let `Buffer` write hex, base64 and base64url in server code.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      bytes: '`Buffer` writes {{encoding}} itself. Use `Buffer.from({{bytes}}).toString("{{encoding}}")` instead of converting the bytes by hand.',
      text: '`Buffer` writes base64url itself. Use `Buffer.from(text).toString("base64url")`. It encodes UTF-8, so it also accepts characters that `btoa` refuses, and a reader that uses `atob` must decode UTF-8 too.',
    },
  },
  createOnce(context) {
    let proven: boolean | undefined;
    const base64 = new Map<Node, Node>();

    function report(node: Node, encoding: string): void {
      if (!(proven ??= hasBuffer(context))) return;
      const bytes = mayBeArrayBuffer(node, context.sourceCode) ? "new Uint8Array(bytes)" : "bytes";
      context.report({ node, messageId: "bytes", data: { bytes, encoding } });
    }

    return {
      before() {
        proven = undefined;
        base64.clear();
        const { text } = context.sourceCode;
        return (text.includes("btoa") || text.includes("padStart")) &&
          !isTestFile(context) && !isScriptFile(context) && !isGeneratedFile(context, text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        if (joinsBytes(node, writesHex, source)) report(node, "hex");
        const direct = btoaCall(node, source);
        if (direct !== null && !base64.has(direct)) base64.set(direct, direct);
        const encoded = base64urlSource(node, source);
        const call = encoded === null ? null : btoaCall(encoded, source);
        if (call !== null) base64.set(call, node);
      },
      "Program:exit"() {
        const source = context.sourceCode;
        for (const [call, node] of base64) {
          const [input] = call.type === "CallExpression" ? call.arguments : [];
          if (holdsBytes(input, source)) report(node, node === call ? "base64" : "base64url");
          else if (node !== call && isText(input, source) && (proven ??= hasBuffer(context))) context.report({ node, messageId: "text" });
        }
      },
    };
  },
});
