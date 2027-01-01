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
import { configuredTestEnvNames } from "../utils/vitest-settings.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "no-redundant-stub-env";
const HOOKS: ReadonlySet<string> = new Set(["beforeAll", "beforeEach"]);
const BEHAVIOR_NAMES: ReadonlySet<string> = new Set(["APP_ENV", "MODE", "NODE_ENV", "TZ"]);
const BEHAVIOR_VALUE = /^(?:true|false)$/iu;
/** What may stand between a top-level call and the program. */
const TRANSPARENT: ReadonlySet<string> = new Set([
  "AwaitExpression", "ExportNamedDeclaration", "ExpressionStatement", "VariableDeclaration", "VariableDeclarator",
]);

interface Stub { readonly call: ESTree.CallExpression; readonly name: string; readonly value: string }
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
    let configured: ReadonlySet<string> = new Set();
    let stubs: Stub[] = [];
    let texts: Text[] = [];
    let stubbed: Node[] = [];
    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!context.sourceCode.text.includes("stubEnv") || !isVitestTestFile(context.filename) || isGeneratedFile(file, context.sourceCode.text)) return false;
        configured = configuredTestEnvNames(context.filename);
        if (configured.size === 0) return false;
        stubs = [];
        texts = [];
        stubbed = [];
      },
      CallExpression(call: ESTree.CallExpression): void {
        if (testVitestMockMethod(context.sourceCode, call) !== "stubEnv") return;
        const [name, value] = call.arguments.map((argument) => staticString(argument));
        stubbed.push(...call.arguments.filter((argument) => staticString(argument) !== null));
        if (name == null || value == null || !configured.has(name) || changesBehavior(name, value) || !runsForWholeFile(context.sourceCode, call)) return;
        stubs.push({ call, name, value });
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
        const uses = texts.filter(({ node }) => !stubbed.some((argument) => contains(argument, node))).map(({ text }) => decoded(text));
        for (const { call, name, value } of stubs) {
          const used = mention(value);
          if (context.sourceCode.text.split(name).length > 2 || uses.some((text) => used.test(text))) continue;
          context.report({ node: call, messageId: "noRedundantStubEnv", data: { name } });
        }
      },
    };
  },
});

function changesBehavior(name: string, value: string): boolean {
  return BEHAVIOR_NAMES.has(name) || BEHAVIOR_VALUE.test(value) || !Number.isNaN(Number(value));
}

/** An item of the value, or the host or path of a URL, but not `test` in `vitest` or `api.test`. */
function mention(value: string): RegExp {
  const parts = decoded(value).split(/[\s,]+/u).flatMap((item) => {
    const url = URL.parse(item);
    return url === null || url.hostname === "" ? [item] : [url.hostname, url.pathname.replaceAll(/^\/|\/$/gu, "")];
  });
  const words = parts.filter((part) => part !== "").map((part) =>
    (part.includes(".") ? "" : String.raw`(?<!\.)`) + part.replaceAll(/[$()*+./?[\\\]^{|}]/gu, String.raw`\$&`));
  return new RegExp(String.raw`(?<![\p{L}\p{N}])(?:${words.join("|")})(?![\p{L}\p{N}])`, "iu");
}

function decoded(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    // A lone percent sign means that the text is not encoded.
    return text;
  }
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
