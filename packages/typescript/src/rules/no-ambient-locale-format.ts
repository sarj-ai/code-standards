/**
 * @fileoverview no-ambient-locale-format — an English page must not show dates and numbers in the viewer's own locale.
 *
 * Without a locale, `toLocaleString()` and the `Intl` formatters follow the runtime: 03/12 or 12/03, Latin or Arabic
 * digits, and a server render that differs from the browser's. `ar-SA` names a locale but not a calendar: CLDR 46 changed
 * its default from Hijri to Gregorian, so the calendar follows the runtime's version.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName, isIntl, neverFormats } from "../utils/intl.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-ambient-locale-format";
const LOCALE_METHODS: ReadonlySet<string> = new Set(["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]);
// `Collator`, `PluralRules` and `Segmenter` compare, select or split text; they never produce any.
const FORMATTERS: ReadonlySet<string> = new Set([
  "DateTimeFormat", "NumberFormat", "RelativeTimeFormat", "ListFormat", "DurationFormat", "DisplayNames",
]);
const AMBIENT_LOCALE_TEXT = /\.\s*toLocale(?:Date|Time)?String\b|\[\s*["'`]toLocale|\bIntl\b/u;

/** Saudi Arabic without `-u-ca-gregory` or another calendar. */
const SAUDI_WITHOUT_CALENDAR = /^ar-SA(?![a-z\d])(?!.*-u-(?:.*-)?ca-)/iu;
/** Parts that differ between calendars. A weekday and a clock time are the same in all of them. */
const CALENDAR_PARTS: readonly string[] = ["dateStyle", "era", "year", "month", "day"];
const CLOCK_PARTS: readonly string[] = ["timeStyle", "dayPeriod", "hour", "minute", "second", "fractionalSecondDigits"];
/** Options that only a date has, so they prove that `toLocaleString` does not format a number. */
const DATE_ONLY_OPTIONS: readonly string[] = ["timeZone", "timeZoneName", "hour12", "hourCycle"];
const DATE: ReadonlySet<string> = new Set(["Date"]);
const UNDEFINED: ReadonlySet<string> = new Set(["undefined"]);

/** `[]` and `"default"` name no locale either: both resolve to the runtime's own. */
function namesNoLocale(source: SourceCode, argument: ESTree.Argument | undefined): boolean {
  if (argument === undefined) return true;
  const value = unwrapExpression(argument);
  return isGlobalName(source, value, UNDEFINED) || staticString(value) === "default" ||
    (value.type === "ArrayExpression" && value.elements.length === 0);
}

type MessageId = "noAmbientLocaleFormat" | "ambientCalendar";
type Format = ESTree.CallExpression | ESTree.NewExpression;

/** Whether the text holds a date in the calendar that the runtime picks for `ar-SA`. */
function followsRuntimeCalendar(source: SourceCode, node: Format, name: string, receiver: Node): boolean {
  const [locale, options] = node.arguments;
  if (locale === undefined || !canBeSaudi(source, locale)) return false;
  const given = optionNames(source, options);
  if (given === null || given.has("calendar")) return false;
  const shows = (parts: readonly string[]): boolean => parts.some((part) => given.has(part));
  if (shows(CALENDAR_PARTS)) return true;
  // Without any part, all but `toLocaleTimeString` add the date themselves. `toLocaleString` also formats numbers.
  if (name === "toLocaleTimeString" || given.has("weekday")) return false;
  return name === "toLocaleDateString" || (!shows(CLOCK_PARTS) && (name === "DateTimeFormat" || shows(DATE_ONLY_OPTIONS) || isNewDate(source, receiver)));
}

/** Whether a locale, or a branch of it, is Saudi Arabic without a calendar. */
function canBeSaudi(source: SourceCode, locale: Node): boolean {
  const value = constantValue(source, locale);
  if (value.type === "ConditionalExpression") return canBeSaudi(source, value.consequent) || canBeSaudi(source, value.alternate);
  if (value.type === "LogicalExpression") return canBeSaudi(source, value.left) || canBeSaudi(source, value.right);
  // The first locale of a list decides.
  const [first] = value.type === "ArrayExpression" ? value.elements : [value];
  return SAUDI_WITHOUT_CALENDAR.test(staticString(first) ?? "");
}

/** The names of the given options, or `null` when some of them are out of sight. */
function optionNames(source: SourceCode, options: Node | undefined): ReadonlySet<string> | null {
  const value = options === undefined ? null : constantValue(source, options);
  if (value === null || isGlobalName(source, value, UNDEFINED)) return new Set();
  if (value.type !== "ObjectExpression" || (options !== undefined && isChangedLater(source, options))) return null;
  const names = value.properties.map((property) => property.type === "Property" ? getPropertyName(property) : null);
  return names.includes(null) ? null : new Set(names.filter((name) => name !== null));
}

/** `options.calendar = "gregory"` and `Object.assign(options, more)` add options out of sight. */
function isChangedLater(source: SourceCode, options: Node): boolean {
  const name = unwrapExpression(options);
  const variable = name.type === "Identifier" ? findVariable(source.getScope(name), name.name) : null;
  return variable?.references.some(({ identifier }) => {
    const use = outerExpression(identifier);
    const parent = parentOf(use);
    return parent?.type === "MemberExpression" || (parent?.type === "CallExpression" && parent.arguments[0] === use);
  }) === true;
}

function isNewDate(source: SourceCode, node: Node): boolean {
  const value = constantValue(source, node);
  return value.type === "NewExpression" && isGlobalName(source, value.callee, DATE);
}

function constantValue(source: SourceCode, node: Node): Node {
  const value = unwrapExpression(node);
  return value.type === "Identifier" ? unwrapExpression(stableConstInitializer(source, value)?.value ?? value) : value;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Name the locale when frontend code formats dates and numbers.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noAmbientLocaleFormat: "`{{name}}` without a locale follows each viewer's browser, so dates, digits and separators change per viewer and can differ from the server render. Pass the interface's locale, or use the app's shared formatter.",
      ambientCalendar: "`{{name}}` in `ar-SA` without a calendar shows Hijri dates in older browsers and Node.js versions and Gregorian dates in newer ones. Pass `calendar: \"gregory\"`, or `calendar: \"islamic-umalqura\"` if you mean Hijri.",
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
        const messageId = name !== null && LOCALE_METHODS.has(name) ? messageFor(node, name, callee.object) : null;
        if (name !== null && messageId !== null) calls.push({ node, name, messageId });
      },
      "Program:exit"() {
        // A file that defines the method itself gives it another meaning.
        for (const { node, name, messageId } of calls) {
          if (!ownMethods.has(name)) context.report({ node, messageId, data: { name } });
        }
      },
    };
  },
});
