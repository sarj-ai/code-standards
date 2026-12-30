/**
 * @fileoverview no-filler-toast — report a toast title that is only a status word, and "successfully" in a success
 * message.
 *
 * "Success" and "Error" repeat what the toast's look already says and push the fact into the small print.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { type ComponentImport, importedComponent } from "../utils/jsx-accessibility.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-filler-toast";
const TOASTS: readonly ComponentImport[] = [
  { module: "sonner", export: "toast" },
  { module: "react-hot-toast", export: "default" },
];
const TOAST_METHODS: ReadonlySet<string> = new Set(["error", "info", "message", "success", "warning"]);
const STATUS_ONLY = /^(?:an error occurred|done|error|failed|failure|info|notice|ok|okay|oops|something went wrong|success|successful|warning)[.!]*$/iu;
const FILLER = /successfully/giu;
const FILLER_AFTER_VERB = /(\p{L}+)(?: (?:in|off|on|out|up))? successfully\b/iu;
const FILLER_BEFORE_VERB = /^(?:.*\b(?:are|been|is|was|were) )?successfully (\p{L}+)\b/iu;
const PARTICIPLE = /^(?:built|made|paid|sent|set|\p{L}+ed)$/iu;
// These say that something ended, not that it worked, so the adverb carries the outcome.
const OPEN_OUTCOME = /^(?:attempted|checked|closed|completed|ended|executed|exited|finished|processed|responded|returned|stopped|terminated|tested|tried)$/iu;
// A clause that contrasts or counts outcomes needs the adverb too.
const QUALIFIED = /[,;:—–]|n['’]t\b|\b(?:after|before|but|how|if|never|not|once|only|that|unless|until|when|whether|which|who)\b/iu;

type Text = Extract<Node, { type: "Literal" | "TemplateLiteral" }>;

export default defineRule({
  meta: {
    type: "suggestion",
    hasSuggestions: true,
    docs: {
      description: "Name what happened in a toast title, without a bare status word or \"successfully\".",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      statusOnlyTitle:
        "This toast title only repeats the toast's status. Make what happened the title, such as \"Variable deleted\" or \"Could not delete the variable\".",
      useDescription: "Use the description as the title.",
      successfully: "\"{{verb}}\" already says that it worked. Drop \"successfully\".",
      dropSuccessfully: "Drop \"successfully\".",
    },
  },
  createOnce(context) {
    const reportFiller = (value: Node): void => {
      for (const node of textLeaves(value)) {
        const verb = redundantlySuccessful(textOf(node));
        if (verb === null) continue;
        const raw = context.sourceCode.getText(node);
        const shorter = withoutFiller(raw);
        context.report({
          node,
          messageId: "successfully",
          data: { verb },
          suggest: shorter === null ? [] : [{ messageId: "dropSuccessfully", fix: (fixer) => fixer.replaceText(node, shorter) }],
        });
      }
    };
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (!isToast(node, context.sourceCode)) return;
        const [title, options] = node.arguments;
        if (title === undefined || title.type === "SpreadElement") return;
        const description = options?.type === "ObjectExpression" ? descriptionOf(options) : null;
        const titles = textLeaves(title);
        if (titles.length > 0 && titles.every((text) => STATUS_ONLY.test(textOf(text).trim()))) {
          const replacement = titles.length === 1 && options?.type === "ObjectExpression" && description !== null
            ? promotedDescription(options, description, context.sourceCode)
            : null;
          context.report({
            node: title,
            messageId: "statusOnlyTitle",
            suggest: replacement === null || options === undefined ? [] : [{
              messageId: "useDescription",
              fix: (fixer) => fixer.replaceTextRange([title.range[0], options.range[1]], replacement),
            }],
          });
        } else {
          reportFiller(title);
        }
        if (description !== null) reportFiller(description.value);
      },
      Property(node: ObjectPropertyNode): void {
        if (node.parent.type === "ObjectExpression" && /^success/iu.test(getPropertyName(node) ?? "")) reportFiller(node.value);
      },
    };
  },
});

function isToast(call: ESTree.CallExpression, source: SourceCode): boolean {
  const callee = unwrapExpression(call.callee);
  const receiver = callee.type === "MemberExpression" && TOAST_METHODS.has(getPropertyName(callee) ?? "")
    ? unwrapExpression(callee.object)
    : callee;
  if (receiver.type !== "Identifier") return false;
  const imported = importedComponent(receiver, source);
  return TOASTS.some((toast) => toast.module === imported?.module && toast.export === imported.export);
}

/** The texts an expression can show, or none when one of its branches is not a text. */
function textLeaves(value: Node): readonly Text[] {
  const node = unwrapExpression(value);
  if (node.type === "ConditionalExpression") {
    const [first, second] = [textLeaves(node.consequent), textLeaves(node.alternate)];
    return first.length > 0 && second.length > 0 ? [...first, ...second] : [];
  }
  return node.type === "TemplateLiteral" || node.type === "Literal" && typeof node.value === "string" ? [node] : [];
}

function textOf(node: Text): string {
  if (node.type === "Literal") return String(node.value);
  return node.quasis.map((quasi) => quasi.value.cooked ?? "").join("_");
}

function descriptionOf(options: ESTree.ObjectExpression): ObjectPropertyNode | null {
  if (options.properties.some((property) => property.type === "SpreadElement")) return null;
  const property = options.properties.find((entry) => getPropertyName(entry) === "description");
  return property?.type === "Property" ? property : null;
}

/** The arguments with the description as title, or null when it is not a fixed text or a comment would be lost. */
function promotedDescription(
  options: ESTree.ObjectExpression,
  description: ObjectPropertyNode,
  source: SourceCode,
): string | null {
  if (textLeaves(description.value).length === 0 || source.getCommentsInside(options).length > 0) return null;
  const rest = options.properties.filter((property) => property !== description).map((property) => source.getText(property));
  const title = source.getText(description.value);
  return rest.length === 0 ? title : `${title}, { ${rest.join(", ")} }`;
}

/** The verb whose success the adverb repeats, or null when the adverb adds something. */
function redundantlySuccessful(text: string): string | null {
  if (QUALIFIED.test(text)) return null;
  const verb = FILLER_BEFORE_VERB.exec(text)?.[1] ?? FILLER_AFTER_VERB.exec(text)?.[1];
  return verb !== undefined && PARTICIPLE.test(verb) && !OPEN_OUTCOME.test(verb) ? verb : null;
}

function withoutFiller(raw: string): string | null {
  if (raw.match(FILLER)?.length !== 1) return null;
  const leading = raw.replace(/^(.)successfully (\p{L})/iu, (_, quote: string, letter: string) => quote + letter.toUpperCase());
  const shorter = leading === raw ? raw.replace(/ successfully\b/iu, "") : leading;
  return shorter === raw ? null : shorter;
}
