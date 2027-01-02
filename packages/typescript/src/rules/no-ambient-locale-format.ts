/**
 * @fileoverview no-ambient-locale-format — an English page must not show dates, numbers or case changes in the viewer's own locale.
 *
 * Without a locale, `toLocaleString()`, `toLocaleLowerCase()`, `toLocaleUpperCase()` and the `Intl` formatters follow the
 * runtime: date order, digits, dotted or dotless `I`/`i`, and a server render that differs from the browser's. `ar-SA`
 * names a locale but not a calendar: CLDR 46 changed its default from Hijri to Gregorian, so the calendar follows the
 * runtime's version.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName, isIntl, neverFormats } from "../utils/intl.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isChangedLater, stableConstInitializer, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-ambient-locale-format";
const LOCALE_METHODS: ReadonlySet<string> = new Set(["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]);
const CASE_METHODS: ReadonlySet<string> = new Set(["toLocaleLowerCase", "toLocaleUpperCase"]);
// `Collator`, `PluralRules` and `Segmenter` compare, select or split text; they never produce any.
const FORMATTERS: ReadonlySet<string> = new Set([
  "DateTimeFormat", "NumberFormat", "RelativeTimeFormat", "ListFormat", "DurationFormat", "DisplayNames",
]);
const AMBIENT_LOCALE_TEXT = /\.\s*toLocale(?:(?:Date|Time)?String|(?:Lower|Upper)Case)\b|\[\s*["'`]toLocale|\bIntl\b/u;

const SAUDI_WITHOUT_CALENDAR = /^ar-SA(?![a-z\d])(?!.*-u-(?:.*-)?ca-)/iu;
const NON_NEGATIVE_INT_STRING = /^(?:0|[1-9]\d*)$/u;
const CALENDAR_PARTS: readonly string[] = ["dateStyle", "era", "year", "month", "day"];
const CLOCK_PARTS: readonly string[] = ["timeStyle", "dayPeriod", "hour", "minute", "second", "fractionalSecondDigits"];
const DATE_ONLY_OPTIONS: readonly string[] = ["timeZone", "timeZoneName", "hour12", "hourCycle"];
const ARRAY_MUTATORS: ReadonlySet<string> = new Set(["copyWithin", "fill", "pop", "push", "reverse", "shift", "sort", "splice", "unshift"]);
const READONLY_OBJECT_METHODS: ReadonlySet<string> = new Set([
  "entries", "freeze", "getOwnPropertyDescriptor", "getOwnPropertyDescriptors",
  "getOwnPropertyNames", "getOwnPropertySymbols", "getPrototypeOf", "hasOwn", "isFrozen", "isSealed", "keys", "values",
]);
const DATE: ReadonlySet<string> = new Set(["Date"]);
const OBJECT: ReadonlySet<string> = new Set(["Object"]);
const UNDEFINED: ReadonlySet<string> = new Set(["undefined"]);

type MessageId = "noAmbientLocaleFormat" | "ambientCalendar" | "ambientLocaleCase";
type Format = ESTree.CallExpression | ESTree.NewExpression;
type TypeVerdict = "never" | "sometimes" | "always";
type LookupVerdict = "saudi" | "safe" | "missing";

interface OptionScan {
  readonly names: ReadonlySet<string>;
  readonly hasOptionalSpread: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Name the locale when frontend code formats dates, numbers or letter case.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noAmbientLocaleFormat: "`{{name}}` without a locale follows each viewer's browser, so dates, digits and separators change per viewer and can differ from the server render. Pass the interface's locale, or use the app's shared formatter.",
      ambientCalendar: "`{{name}}` in `ar-SA` without a calendar shows Hijri dates in older browsers and Node.js versions and Gregorian dates in newer ones. Pass `calendar: \"gregory\"`, or `calendar: \"islamic-umalqura\"` if you mean Hijri.",
      ambientLocaleCase: "`{{name}}()` without a locale follows the viewer's browser, so locales such as Turkish map `I` and `i` to `ı` and `İ` and break English matching and casing. Use `{{replacement}}()` for locale-independent matching or keys, or pass an explicit locale.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    let calls: { readonly node: ESTree.CallExpression; readonly name: string; readonly messageId: MessageId }[] = [];
    const ownMethods = new Set<string>();

    function checkFormatter(node: Format): void {
      const callee = unwrapExpression(node.callee);
      if (callee.type !== "MemberExpression" || !isIntl(source, callee.object)) return;
      const name = getPropertyName(callee);
      if (name === null || !FORMATTERS.has(name)) return;
      const messageId = messageFor(node, name, callee.object);
      if (messageId !== null && !neverFormats(source, node)) context.report({ node, messageId, data: { name: `Intl.${name}` } });
    }

    function messageFor(node: Format, name: string, receiver: Node): MessageId | null {
      if (namesNoLocale(source, node.arguments[0])) return "noAmbientLocaleFormat";
      const formatsDates = name === "DateTimeFormat" || LOCALE_METHODS.has(name);
      return formatsDates && followsRuntimeCalendar(source, node, name, receiver) ? "ambientCalendar" : null;
    }

    function recordOwnMethod(node: Node): void {
      const name = getPropertyName(node);
      if (name !== null) ownMethods.add(name);
    }

    return {
      before() {
        source = context.sourceCode;
        calls = [];
        ownMethods.clear();
        if (!AMBIENT_LOCALE_TEXT.test(source.text)) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) && !isGeneratedFile(file, source.text) && isFrontendSource(context);
      },
      MethodDefinition: recordOwnMethod,
      PropertyDefinition: recordOwnMethod,
      Property(node) {
        if (parentOf(node)?.type === "ObjectExpression") recordOwnMethod(node);
      },
      NewExpression: checkFormatter,
      CallExpression(node) {
        checkFormatter(node);
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const name = getPropertyName(callee);
        if (name === null) return;
        if (LOCALE_METHODS.has(name)) {
          const messageId = messageFor(node, name, callee.object);
          if (messageId !== null) calls.push({ node, name, messageId });
        } else if (CASE_METHODS.has(name) && namesNoLocale(source, node.arguments[0])) {
          calls.push({ node, name, messageId: "ambientLocaleCase" });
        }
      },
      "Program:exit"() {
        // A file that defines the method itself gives it another meaning.
        for (const { node, name, messageId } of calls) {
          if (ownMethods.has(name)) continue;
          const data = messageId === "ambientLocaleCase"
            ? { name, replacement: name === "toLocaleLowerCase" ? "toLowerCase" : "toUpperCase" }
            : { name };
          context.report({ node, messageId, data });
        }
      },
    };
  },
});

function namesNoLocale(source: SourceCode, argument: ESTree.Argument | undefined): boolean {
  if (argument === undefined) return true;
  const value = unwrapExpression(argument);
  return isGlobalName(source, value, UNDEFINED) || staticString(value) === "default" ||
    (value.type === "ArrayExpression" && value.elements.length === 0);
}

function followsRuntimeCalendar(source: SourceCode, node: Format, name: string, receiver: Node): boolean {
  const [locale, options] = node.arguments;
  if (locale === undefined || !canBeSaudi(source, locale, node, new Set())) return false;
  const given = optionNames(source, options, node, new Set());
  if (given === null || given.names.has("calendar")) return false;
  const shows = (parts: readonly string[]): boolean => parts.some((part) => given.names.has(part));
  if (shows(CALENDAR_PARTS)) return true;
  if (given.hasOptionalSpread || name === "toLocaleTimeString" || given.names.has("weekday")) return false;
  return name === "toLocaleDateString" || (!shows(CLOCK_PARTS) && (name === "DateTimeFormat" || shows(DATE_ONLY_OPTIONS) || isNewDate(source, receiver)));
}

function canBeSaudi(source: SourceCode, locale: Node, callSite: Node, seen: Set<Node>): boolean {
  const raw = unwrapExpression(locale);
  const initial = raw.type === "Identifier" ? stableConstInitializer(source, raw) : null;
  if (raw.type === "Identifier" && initial !== null && isIdentifierNarrowed(source, raw, callSite)) return false;
  const value = constantValue(source, raw);
  if (seen.has(value)) return false;
  seen.add(value);
  try {
    return evaluateSaudiValue(source, value, callSite, seen);
  } finally {
    seen.delete(value);
  }
}

function evaluateSaudiValue(source: SourceCode, value: Node, callSite: Node, seen: Set<Node>): boolean {
  if (value.type === "ConditionalExpression") return canBeSaudi(source, value.consequent, callSite, seen) || canBeSaudi(source, value.alternate, callSite, seen);
  if (value.type === "LogicalExpression") {
    return value.operator === "&&"
      ? canBeSaudi(source, value.right, callSite, seen)
      : canBeSaudi(source, value.left, callSite, seen) || canBeSaudi(source, value.right, callSite, seen);
  }
  if (value.type === "ArrayExpression") {
    const [first] = value.elements;
    return first != null && first.type !== "SpreadElement" && canBeSaudi(source, first, callSite, seen);
  }
  if (value.type === "MemberExpression") return memberCanBeSaudi(source, value, callSite, seen);
  if (value.type === "Identifier") return typedBindingCanBeSaudi(source, value, callSite, seen);
  return SAUDI_WITHOUT_CALENDAR.test(staticString(value) ?? "");
}

function memberCanBeSaudi(source: SourceCode, member: ESTree.MemberExpression, callSite: Node, seen: Set<Node>): boolean {
  const object = constantValue(source, member.object);
  if (isCollectionMutated(source, member.object)) return false;
  if (object.type === "ObjectExpression") {
    const key = member.computed
      ? staticObjectKey(constantValue(source, member.property))
      : (member.property.type === "Identifier" ? member.property.name : null);
    if (key !== null) return namedObjectPropertyCanBeSaudi(source, object, key, callSite, seen) === "saudi";
    if (isDynamicKeyNarrowed(source, member.property, callSite)) return false;
    return anyObjectPropertyCanBeSaudi(source, object, callSite, new Set(), seen) === "saudi";
  }
  if (object.type === "ArrayExpression" && member.computed) return arrayElementCanBeSaudi(source, object, member.property, callSite, seen);
  return false;
}

function namedObjectPropertyCanBeSaudi(
  source: SourceCode,
  object: ESTree.ObjectExpression,
  key: string,
  callSite: Node,
  seen: Set<Node>,
): LookupVerdict {
  for (let index = object.properties.length - 1; index >= 0; index -= 1) {
    const property = object.properties[index];
    if (property === undefined) continue;
    if (property.type === "Property") {
      const name = getPropertyName(property);
      if (name === null) return "safe";
      if (name === key) return canBeSaudi(source, property.value, callSite, seen) ? "saudi" : "safe";
      continue;
    }
    const spread = staticSpreadObject(source, property.argument);
    if (spread === null) return "safe";
    const verdict = namedObjectPropertyCanBeSaudi(source, spread, key, callSite, seen);
    if (verdict !== "missing") return verdict;
  }
  return "missing";
}

function anyObjectPropertyCanBeSaudi(
  source: SourceCode,
  object: ESTree.ObjectExpression,
  callSite: Node,
  shadowed: Set<string>,
  seen: Set<Node>,
): LookupVerdict {
  for (let index = object.properties.length - 1; index >= 0; index -= 1) {
    const property = object.properties[index];
    if (property === undefined) continue;
    if (property.type === "SpreadElement") {
      const spread = staticSpreadObject(source, property.argument);
      if (spread === null) return "safe";
      const verdict = anyObjectPropertyCanBeSaudi(source, spread, callSite, shadowed, seen);
      if (verdict !== "missing") return verdict;
      continue;
    }
    const name = getPropertyName(property);
    if (name === null) return "safe";
    if (shadowed.has(name)) continue;
    shadowed.add(name);
    if (canBeSaudi(source, property.value, callSite, seen)) return "saudi";
  }
  return "missing";
}

function staticSpreadObject(source: SourceCode, argument: Node): ESTree.ObjectExpression | null {
  const spread = constantValue(source, argument);
  return spread.type === "ObjectExpression" && !isCollectionMutated(source, argument) ? spread : null;
}

function arrayElementCanBeSaudi(
  source: SourceCode,
  array: ESTree.ArrayExpression,
  property: Node,
  callSite: Node,
  seen: Set<Node>,
): boolean {
  const index = staticArrayIndex(constantValue(source, property));
  if (index !== null) {
    const hasSpreadBefore = array.elements.slice(0, index + 1).some((element) => element?.type === "SpreadElement");
    if (hasSpreadBefore) return false;
    const element = array.elements[index];
    return element != null && element.type !== "SpreadElement" && canBeSaudi(source, element, callSite, seen);
  }
  if (isDynamicKeyNarrowed(source, property, callSite)) return false;
  return array.elements.some((element) => element != null && element.type !== "SpreadElement" && canBeSaudi(source, element, callSite, seen));
}

function typedBindingCanBeSaudi(source: SourceCode, identifier: Identifier, callSite: Node, seen: Set<Node>): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return false;
  const [definition] = variable.defs;
  if (definition === undefined || definition.name.type !== "Identifier") return false;
  if (definition.type === "Variable" && definition.node.type === "VariableDeclarator" && definition.node.init !== null) {
    return !isNarrowedBefore(callSite, variable) && canBeSaudi(source, definition.node.init, callSite, seen);
  }
  if (definition.type !== "Parameter") return false;
  const typeNode = definition.name.typeAnnotation?.typeAnnotation ?? null;
  if (typeNode !== null) {
    const verdict = saudiTypeVerdict(source, typeNode, new Set());
    if (verdict === "always") return true;
    if (verdict === "sometimes") return !isNarrowedBefore(callSite, variable);
  }
  const parent = parentOf(definition.name);
  if (parent?.type === "AssignmentPattern" && parent.left === definition.name && !isNarrowedBefore(callSite, variable)) {
    return canBeSaudi(source, parent.right, callSite, seen);
  }
  return false;
}

function saudiTypeVerdict(source: SourceCode, typeNode: Node, seenTypes: Set<string>): TypeVerdict {
  if (typeNode.type === "TSParenthesizedType") return saudiTypeVerdict(source, typeNode.typeAnnotation, seenTypes);
  if (typeNode.type === "TSLiteralType") {
    const text = typeNode.literal.type === "Literal" && typeof typeNode.literal.value === "string" ? typeNode.literal.value : "";
    return SAUDI_WITHOUT_CALENDAR.test(text) ? "always" : "never";
  }
  if (typeNode.type === "TSUnionType") {
    const verdicts = typeNode.types.map((member) => saudiTypeVerdict(source, member, seenTypes));
    if (verdicts.length > 0 && verdicts.every((verdict) => verdict === "always")) return "always";
    return verdicts.some((verdict) => verdict !== "never") ? "sometimes" : "never";
  }
  if (typeNode.type === "TSTypeReference" && typeNode.typeName.type === "Identifier") {
    const aliasName = typeNode.typeName.name;
    if (seenTypes.has(aliasName)) return "never";
    const alias = resolveScopedTypeAlias(source, typeNode, aliasName);
    if (alias === null) return "never";
    seenTypes.add(aliasName);
    try {
      return saudiTypeVerdict(source, alias.typeAnnotation, seenTypes);
    } finally {
      seenTypes.delete(aliasName);
    }
  }
  return "never";
}

function resolveScopedTypeAlias(source: SourceCode, fromNode: Node, name: string): ESTree.TSTypeAliasDeclaration | null {
  for (let current: Node | null = fromNode; current !== null; current = parentOf(current)) {
    if (declaresTypeParameter(current, name)) return null;
    if (current.type === "BlockStatement") {
      const local = findTypeAliasInStatements(current.body, name);
      if (local !== null) return local;
    }
  }
  return findTypeAliasInStatements(source.ast.body, name);
}

function declaresTypeParameter(node: Node, name: string): boolean {
  if (node.type !== "FunctionDeclaration" && node.type !== "FunctionExpression" &&
    node.type !== "ArrowFunctionExpression" && node.type !== "ClassDeclaration" &&
    node.type !== "ClassExpression" && node.type !== "TSTypeAliasDeclaration" &&
    node.type !== "TSInterfaceDeclaration") return false;
  return node.typeParameters?.params.some((param) => param.name.name === name) === true;
}

function findTypeAliasInStatements(statements: readonly ESTree.Statement[], name: string): ESTree.TSTypeAliasDeclaration | null {
  for (const statement of statements) {
    if (statement.type === "TSTypeAliasDeclaration" && statement.id.name === name) return statement;
    if (statement.type === "ExportNamedDeclaration" && statement.declaration?.type === "TSTypeAliasDeclaration" &&
      statement.declaration.id.name === name) return statement.declaration;
  }
  return null;
}

function optionNames(source: SourceCode, options: Node | undefined, callSite: Node, seen: Set<Node>): OptionScan | null {
  const value = options === undefined ? null : constantValue(source, options);
  if (value === null || isGlobalName(source, value, UNDEFINED)) return { names: new Set(), hasOptionalSpread: false };
  if (value.type !== "ObjectExpression" || (options !== undefined && isChangedLater(source, options)) || seen.has(value)) return null;
  seen.add(value);
  try {
    return collectObjectOptions(source, value, callSite, seen);
  } finally {
    seen.delete(value);
  }
}

function collectObjectOptions(source: SourceCode, object: ESTree.ObjectExpression, callSite: Node, seen: Set<Node>): OptionScan | null {
  const names = new Set<string>();
  let hasOptionalSpread = false;
  for (const property of object.properties) {
    if (property.type === "Property") {
      const name = getPropertyName(property);
      if (name === null) return null;
      names.add(name);
      continue;
    }
    const spread = mergeSpreadOptions(source, property.argument, callSite, names, seen);
    if (spread === "unknown") return null;
    if (spread === "optional") hasOptionalSpread = true;
  }
  return { names, hasOptionalSpread };
}

function mergeSpreadOptions(
  source: SourceCode,
  argument: Node,
  callSite: Node,
  names: Set<string>,
  seen: Set<Node>,
): "merged" | "optional" | "unknown" {
  const spread = optionNames(source, argument, callSite, seen);
  if (spread !== null) {
    for (const name of spread.names) names.add(name);
    return spread.hasOptionalSpread ? "optional" : "merged";
  }
  return isOptionalOptionsParam(source, argument, callSite) ? "optional" : "unknown";
}

function isOptionalOptionsParam(source: SourceCode, argument: Node, callSite: Node): boolean {
  const node = unwrapExpression(argument);
  if (node.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(node), node.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return false;
  const [definition] = variable.defs;
  if (definition?.type !== "Parameter" || isCollectionMutated(source, node) || isNarrowedBefore(callSite, variable)) return false;
  const param = definition.name;
  if (param.type !== "Identifier") return false;
  if (param.optional) return true;
  const parent = parentOf(param);
  if (parent?.type === "AssignmentPattern" && parent.left === param) {
    const fallback = unwrapExpression(parent.right);
    return isGlobalName(source, fallback, UNDEFINED) || (fallback.type === "ObjectExpression" && fallback.properties.length === 0);
  }
  const annotation = param.typeAnnotation?.typeAnnotation;
  return annotation?.type === "TSUnionType" && annotation.types.some((member) => member.type === "TSUndefinedKeyword");
}

function isDynamicKeyNarrowed(source: SourceCode, property: Node, callSite: Node): boolean {
  const key = unwrapExpression(property);
  return key.type === "Identifier" && isIdentifierNarrowed(source, key, callSite);
}

function isIdentifierNarrowed(source: SourceCode, identifier: Identifier, callSite: Node): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable !== null && isNarrowedBefore(callSite, variable);
}

function isNarrowedBefore(callSite: Node, variable: TsVariable): boolean {
  const ranges = narrowingTestRanges(callSite, variable.scope.block);
  if (ranges.length === 0) return false;
  return variable.references.some(({ identifier }) =>
    ranges.some(([start, end]) => identifier.range[0] >= start && identifier.range[1] <= end));
}

function narrowingTestRanges(node: Node, scopeBlock: Node): [number, number][] {
  const ranges: [number, number][] = [];
  let current: Node = node;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if ((parent.type === "IfStatement" || parent.type === "ConditionalExpression") && parent.test !== current) ranges.push(parent.test.range);
    else if (parent.type === "SwitchStatement" && parent.discriminant !== current) ranges.push(parent.discriminant.range);
    else if (parent.type === "LogicalExpression" && parent.right === current) ranges.push(parent.left.range);
    else if (parent.type === "BlockStatement" || parent.type === "Program") collectEarlyGuardRanges(parent.body, current, ranges);
    else if (parent.type === "SwitchCase") collectEarlyGuardRanges(parent.consequent, current, ranges);
    if (parent === scopeBlock) break;
  }
  return ranges;
}

function collectEarlyGuardRanges(statements: readonly ESTree.Statement[], target: Node, ranges: [number, number][]): void {
  for (const statement of statements) {
    if (statement === target) break;
    if (statement.type === "IfStatement" && (terminates(statement.consequent) || (statement.alternate !== null && terminates(statement.alternate)))) {
      ranges.push(statement.test.range);
    }
  }
}

function terminates(statement: ESTree.Statement): boolean {
  if (statement.type === "ReturnStatement" || statement.type === "ThrowStatement" ||
    statement.type === "ContinueStatement" || statement.type === "BreakStatement") return true;
  if (statement.type === "IfStatement") return statement.alternate !== null && terminates(statement.consequent) && terminates(statement.alternate);
  if (statement.type !== "BlockStatement") return false;
  const last = statement.body.at(-1);
  return last !== undefined && terminates(last);
}

function isCollectionMutated(source: SourceCode, object: Node): boolean {
  const name = unwrapExpression(object);
  const variable = name.type === "Identifier" ? findVariable(source.getScope(name), name.name) : null;
  return variable?.references.some(({ identifier }) => {
    const use = outerExpression(identifier);
    const parent = parentOf(use);
    if (parent?.type === "MemberExpression" && parent.object === use) {
      if (writtenMember(parent)) return true;
      const grandParent = parentOf(outerExpression(parent));
      const method = getPropertyName(parent);
      return grandParent?.type === "CallExpression" && grandParent.callee === outerExpression(parent) && method !== null && ARRAY_MUTATORS.has(method);
    }
    return parent?.type === "CallExpression" && parent.arguments[0] === use && !isReadonlyObjectCall(source, parent);
  }) === true;
}

function isReadonlyObjectCall(source: SourceCode, call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || !isGlobalName(source, unwrapExpression(callee.object), OBJECT)) return false;
  const method = getPropertyName(callee);
  return method !== null && READONLY_OBJECT_METHODS.has(method);
}

function staticObjectKey(node: Node): string | null {
  const text = staticString(node);
  if (text !== null) return text;
  return node.type === "Literal" && typeof node.value === "number" ? String(node.value) : null;
}

function staticArrayIndex(node: Node): number | null {
  if (node.type !== "Literal") return null;
  if (typeof node.value === "number" && Number.isInteger(node.value) && node.value >= 0) return node.value;
  return typeof node.value === "string" && NON_NEGATIVE_INT_STRING.test(node.value) ? Number(node.value) : null;
}

function isNewDate(source: SourceCode, node: Node): boolean {
  const value = constantValue(source, node);
  return value.type === "NewExpression" && isGlobalName(source, value.callee, DATE);
}

function constantValue(source: SourceCode, node: Node): Node {
  let value = unwrapExpression(node);
  for (let depth = 0; depth < 8; depth += 1) {
    if (value.type === "Identifier") {
      const initial = stableConstInitializer(source, value);
      if (initial === null) return value;
      value = unwrapExpression(initial.value);
      continue;
    }
    if (value.type === "CallExpression" && value.arguments.length === 1 && isObjectFreeze(source, value)) {
      const [frozen] = value.arguments;
      if (frozen !== undefined && frozen.type !== "SpreadElement") {
        value = unwrapExpression(frozen);
        continue;
      }
    }
    return value;
  }
  return value;
}

function isObjectFreeze(source: SourceCode, call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" &&
    isGlobalName(source, unwrapExpression(callee.object), OBJECT) &&
    getPropertyName(callee) === "freeze";
}
