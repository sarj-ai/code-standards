/**
 * @fileoverview no-ambient-locale-format — an English page must not show dates and numbers in the viewer's own locale.
 *
 * Without a locale, `toLocaleString()` and the `Intl` formatters follow the runtime: 03/12 or 12/03, Latin or Arabic
 * digits, and a server render that differs from the browser's.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName, isIntl, neverFormats } from "../utils/intl.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-ambient-locale-format";
const LOCALE_METHODS: ReadonlySet<string> = new Set(["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]);
// `Collator`, `PluralRules` and `Segmenter` compare, select or split text; they never produce any.
const FORMATTERS: ReadonlySet<string> = new Set([
  "DateTimeFormat", "NumberFormat", "RelativeTimeFormat", "ListFormat", "DurationFormat", "DisplayNames",
]);
const AMBIENT_LOCALE_TEXT = /\.\s*toLocale(?:Date|Time)?String\b|\[\s*["'`]toLocale|\bIntl\b/u;

const UNDEFINED: ReadonlySet<string> = new Set(["undefined"]);

/** `[]` and `"default"` name no locale either: both resolve to the runtime's own. */
function namesNoLocale(source: SourceCode, argument: ESTree.Argument | undefined): boolean {
  if (argument === undefined) return true;
  const value = unwrapExpression(argument);
  return isGlobalName(source, value, UNDEFINED) || staticString(value) === "default" ||
    (value.type === "ArrayExpression" && value.elements.length === 0);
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
