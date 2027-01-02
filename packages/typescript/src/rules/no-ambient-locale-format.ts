/**
 * @fileoverview no-ambient-locale-format — an English page must not show dates, numbers or case changes in the viewer's own locale.
 *
 * Without a locale, `toLocaleString()`, `toLocaleLowerCase()`, `toLocaleUpperCase()` and the `Intl` formatters follow the
 * runtime: date order, digits, dotted or dotless `I`/`i`, and a server render that differs from the browser's. `ar-SA`
 * names a locale but not a calendar: CLDR 46 changed its default from Hijri to Gregorian, so the calendar follows the
 * runtime's version.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName, isIntl, neverFormats } from "../utils/intl.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { constantValue, isCollectionMutated, isNarrowedBefore, LOCALE_METHODS, localeMatchesPattern } from "../utils/locale-match.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isChangedLater, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-ambient-locale-format";
const CASE_METHODS: ReadonlySet<string> = new Set(["toLocaleLowerCase", "toLocaleUpperCase"]);
// `Collator`, `PluralRules` and `Segmenter` compare, select or split text; they never produce any.
const FORMATTERS: ReadonlySet<string> = new Set([
  "DateTimeFormat", "NumberFormat", "RelativeTimeFormat", "ListFormat", "DurationFormat", "DisplayNames",
]);
const AMBIENT_LOCALE_TEXT = /\.\s*toLocale(?:(?:Date|Time)?String|(?:Lower|Upper)Case)\b|\[\s*["'`]toLocale|\bIntl\b/u;

const SAUDI_WITHOUT_CALENDAR = /^ar-SA(?![a-z\d])(?!.*-u-(?:.*-)?ca-)/iu;
const CALENDAR_PARTS: readonly string[] = ["dateStyle", "era", "year", "month", "day"];
const CLOCK_PARTS: readonly string[] = ["timeStyle", "dayPeriod", "hour", "minute", "second", "fractionalSecondDigits"];
const DATE_ONLY_OPTIONS: readonly string[] = ["timeZone", "timeZoneName", "hour12", "hourCycle"];
const DATE: ReadonlySet<string> = new Set(["Date"]);
const UNDEFINED: ReadonlySet<string> = new Set(["undefined"]);

type MessageId = "noAmbientLocaleFormat" | "ambientCalendar" | "ambientLocaleCase";
type Format = ESTree.CallExpression | ESTree.NewExpression;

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
  if (locale === undefined || !localeMatchesPattern(source, locale, node, SAUDI_WITHOUT_CALENDAR)) return false;
  const given = optionNames(source, options, node, new Set());
  if (given === null || given.names.has("calendar")) return false;
  const shows = (parts: readonly string[]): boolean => parts.some((part) => given.names.has(part));
  if (shows(CALENDAR_PARTS)) return true;
  if (given.hasOptionalSpread || name === "toLocaleTimeString" || given.names.has("weekday")) return false;
  return name === "toLocaleDateString" || (!shows(CLOCK_PARTS) && (name === "DateTimeFormat" || shows(DATE_ONLY_OPTIONS) || isNewDate(source, receiver)));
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

function isNewDate(source: SourceCode, node: Node): boolean {
  const value = constantValue(source, node);
  return value.type === "NewExpression" && isGlobalName(source, value.callee, DATE);
}
