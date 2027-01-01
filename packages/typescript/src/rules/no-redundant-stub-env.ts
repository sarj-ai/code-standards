/**
 * @fileoverview no-redundant-stub-env — report a file-wide `vi.stubEnv` of a made-up value when the Vitest config already sets the variable.
 *
 * Such a stub only keeps settings from failing to load, which `test.env` does once for every test file.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { contains, directArgumentCall, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isVitestTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { acceptedTestFrameworkName } from "../utils/test-mock-provenance.js";
import { configuredTestEnv } from "../utils/vitest-settings.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "no-redundant-stub-env";
const HOOKS: ReadonlySet<string> = new Set(["beforeAll", "beforeEach"]);
const BEHAVIOR_NAMES: ReadonlySet<string> = new Set(["APP_ENV", "MODE", "NODE_ENV", "TZ"]);
const FLAG = /^(?:true|false|on|off|yes|no)$/iu;
const ENV_ACCESS = /\b(?:process|import\.meta)\.env\b/u;
/** What may stand between a top-level call and the program. */
const TRANSPARENT: ReadonlySet<string> = new Set([
  "AwaitExpression", "ExportNamedDeclaration", "ExpressionStatement", "VariableDeclaration", "VariableDeclarator",
]);

interface Stub { readonly call: ESTree.CallExpression; readonly name: string; readonly word: string }
interface Text { readonly node: Node; readonly text: string }

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Leave out a file-wide `vi.stubEnv` when the Vitest config already sets the variable and the test does not use the value.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noRedundantStubEnv: "The Vitest config already sets `{{name}}`, and nothing in this file uses the value stubbed here. Delete this stub.",
    },
  },
  createOnce(context) {
    let configured: ReadonlyMap<string, string> = new Map();
    let stubs: Stub[] = [];
    let texts: Text[] = [];
    let stubbed: Node[] = [];
    return {
      before(): boolean | void {
        const { text } = context.sourceCode;
        if (!text.includes("stubEnv") || ENV_ACCESS.test(text) || !isVitestTestFile(context.filename) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
        configured = configuredTestEnv(context.filename);
        if (configured.size === 0) return false;
        stubs = [];
        texts = [];
        stubbed = [];
      },
      CallExpression(call: ESTree.CallExpression): void {
        if (testVitestMockMethod(context.sourceCode, call) !== "stubEnv") return;
        const [name, value] = call.arguments.map((argument) => staticString(argument));
        stubbed.push(...call.arguments.filter((argument) => staticString(argument) !== null));
        if (name == null || BEHAVIOR_NAMES.has(name) || !runsForWholeFile(context.sourceCode, call)) return;
        const placeholder = asPlaceholder(value);
        if (placeholder === null || placeholder.kind !== asPlaceholder(configured.get(name))?.kind) return;
        stubs.push({ call, name, word: placeholder.word });
      },
      Literal(node): void {
        if (typeof node.value === "string") texts.push({ node, text: node.value });
        else if ("regex" in node) texts.push({ node, text: node.regex.pattern.replaceAll("\\", "") });
      },
      TemplateElement(node): void {
        texts.push({ node, text: node.value.cooked ?? node.value.raw });
      },
      JSXText(node): void {
        texts.push({ node, text: node.value });
      },
      Property(node): void {
        if (!node.computed) texts.push({ node, text: getPropertyName(node) ?? "" });
      },
      "Program:exit"(): void {
        const uses = texts.filter(({ node }) => !stubbed.some((argument) => contains(argument, node)));
        for (const { call, name, word } of stubs) {
          const used = mention(word);
          if (context.sourceCode.text.split(name).length > 2 || uses.some(({ text }) => used.test(text))) continue;
          context.report({ node: call, messageId: "noRedundantStubEnv", data: { name } });
        }
      },
    };
  },
});

/** An origin or a plain word, the two kinds of value that tests make up; null for a flag and any richer value. */
function asPlaceholder(value: string | null | undefined): { readonly kind: string; readonly word: string } | null {
  const { scheme, host, word } = /^(?:(?<scheme>https?):\/\/(?<host>[a-z\d.-]+)\/?|(?<word>[a-z][\w-]*))$/iu.exec(value ?? "")?.groups ?? {};
  const found = host ?? word;
  return found === undefined || FLAG.test(found) ? null : { kind: scheme ?? "word", word: found };
}

/** The host or word, also next to a hyphen or below a subdomain, but not `test` in `vitest` or `api.test`. */
function mention(word: string): RegExp {
  const start = word.includes(".") ? "" : String.raw`(?<!\.)`;
  return new RegExp(String.raw`(?<![\p{L}\p{N}])${start}${word.replaceAll(".", String.raw`\.`)}(?![\p{L}\p{N}])`, "iu");
}

/** At module level, or directly in the callback of a top-level `vi.hoisted`, `beforeAll` or `beforeEach`. */
function runsForWholeFile(source: SourceCode, stub: Node): boolean {
  const expression = outerExpression(stub);
  const statement = parentOf(expression);
  const owner = statement?.type === "ExpressionStatement" ? parentOf(statement) : null;
  if (owner?.type === "Program") return true;
  const callback = owner?.type === "BlockStatement" ? parentOf(owner) : statement;
  if (callback === null || !isFunction(callback)) return false;
  const call = directArgumentCall(callback);
  if (call === null) return false;
  const callee = unwrapExpression(call.callee);
  const runsOnce = testVitestMockMethod(source, call) === "hoisted" ||
    callee.type === "Identifier" && acceptedTestFrameworkName(source, callee, "test", HOOKS) !== null;
  let parent = parentOf(outerExpression(call));
  while (parent !== null && TRANSPARENT.has(parent.type)) parent = parentOf(parent);
  return runsOnce && parent?.type === "Program";
}
