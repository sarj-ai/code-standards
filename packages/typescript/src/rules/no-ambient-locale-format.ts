/**
 * @fileoverview no-ambient-locale-format — an English page must not show dates and numbers in the viewer's own locale.
 *
 * Without a locale, `toLocaleString()` and the `Intl` formatters follow the runtime: 03/12 or 12/03, Latin or Arabic
 * digits, and a server render that differs from the browser's.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-ambient-locale-format";
const LOCALE_METHODS: ReadonlySet<string> = new Set(["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]);
// `Collator`, `PluralRules` and `Segmenter` compare, select or split text; they never produce any.
const FORMATTERS: ReadonlySet<string> = new Set([
  "DateTimeFormat", "NumberFormat", "RelativeTimeFormat", "ListFormat", "DurationFormat", "DisplayNames",
]);
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const AMBIENT_LOCALE_TEXT = /\.\s*toLocale(?:Date|Time)?String\b|\[\s*["'`]toLocale|\bIntl\b/u;

function isGlobal(source: SourceCode, node: Node, names: ReadonlySet<string>): boolean {
  return node.type === "Identifier" && names.has(node.name) && !hasLocalValueBinding(source, node);
}

const UNDEFINED: ReadonlySet<string> = new Set(["undefined"]);
const INTL: ReadonlySet<string> = new Set(["Intl"]);

/** `[]` and `"default"` name no locale either: both resolve to the runtime's own. */
function namesNoLocale(source: SourceCode, argument: ESTree.Argument | undefined): boolean {
  if (argument === undefined) return true;
  const value = unwrapExpression(argument);
  return isGlobal(source, value, UNDEFINED) || staticString(value) === "default" ||
    (value.type === "ArrayExpression" && value.elements.length === 0);
}

function isIntl(source: SourceCode, node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "MemberExpression") return isGlobal(source, value, INTL);
  return getPropertyName(value) === "Intl" && isGlobal(source, unwrapExpression(value.object), GLOBAL_RECEIVERS);
}

function readsOptionsOnly(node: Node): boolean {
  const value = outerExpression(node);
  const parent = parentOf(value);
  return parent?.type === "MemberExpression" && parent.object === value && getPropertyName(parent) === "resolvedOptions";
}

/** Whether a formatter only reports its resolved time zone or validates its options, so its locale never shows. */
function neverFormats(source: SourceCode, formatter: Node): boolean {
  if (readsOptionsOnly(formatter)) return true;
  const owner = parentOf(outerExpression(formatter));
  if (owner?.type === "ExpressionStatement") return true;
  if (owner?.type !== "VariableDeclarator" || owner.id.type !== "Identifier" ||
    parentOf(owner)?.parent?.type === "ExportNamedDeclaration") return false;
  return source.getDeclaredVariables(owner).every((variable) =>
    variable.references.every((reference) => reference.init === true || readsOptionsOnly(reference.identifier)));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Name the locale when frontend code formats dates and numbers.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noAmbientLocaleFormat: "`{{name}}` without a locale follows each viewer's browser, so dates, digits and separators change per viewer and can differ from the server render. Pass the interface's locale, or use the app's shared formatter.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    let calls: { readonly node: ESTree.CallExpression; readonly name: string }[] = [];
    const ownMethods = new Set<string>();

    function checkFormatter(node: ESTree.CallExpression | ESTree.NewExpression): void {
      const callee = unwrapExpression(node.callee);
      if (callee.type !== "MemberExpression" || !isIntl(source, callee.object)) return;
      const name = getPropertyName(callee);
      if (name === null || !FORMATTERS.has(name) || !namesNoLocale(source, node.arguments[0]) || neverFormats(source, node)) return;
      context.report({ node, messageId: "noAmbientLocaleFormat", data: { name: `Intl.${name}` } });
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
        if (name !== null && LOCALE_METHODS.has(name) && namesNoLocale(source, node.arguments[0])) calls.push({ node, name });
      },
      "Program:exit"() {
        // A file that defines the method itself gives it another meaning.
        for (const { node, name } of calls) {
          if (!ownMethods.has(name)) context.report({ node, messageId: "noAmbientLocaleFormat", data: { name } });
        }
      },
    };
  },
});
