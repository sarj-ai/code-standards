/** @fileoverview no-success-status-for-missing-configuration — a route whose server lacks a database or a setting answers with an error status, not as a success. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { isNullish, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { behindConstants } from "../utils/stable-value-binding.js";
import { getPropertyName, staticValue } from "../utils/static-string.js";
import { hasBodyOnlyCaller, isContext, isFailureSentAsSuccess } from "./_success-status-answer.js";

const NAME = "no-success-status-for-missing-configuration";
/** A function without arguments with such a name reads the server's setup: `hasDB()`, `platformApiKey()`, `isGeminiConfigured()`. */
const SETUP_READER = /^(?:credentials|(?!can|check|exists|hasvalid|may|require|should|validate|verify)\w*(?:api_?key|bindings?|config(?:ured|uration)?|d1|database|db|env|secrets?))$/iu;
/** A function that reads one variable by its name: `env("API_KEY")` or `getEnvVar(name)`. */
const VARIABLE_READER = /^(?:get|load|read)?env(?:ironment)?(?:value|var|variable)?$/iu;
const READER_OBJECT = /env$/iu;
const READ_METHODS: ReadonlySet<string | null> = new Set(["get", "read"]);
/** A switch that is off on purpose, not a setting that is missing. */
const SWITCH = /^(?:allow|disable|enable|feature)_|_(?:allowed|disabled|enabled|flag)$|^(?:is_)?dev$/iu;
/** Constants that repeat each other, such as `a || a`, double the work at each step. */
const MAX_DEPTH = 10;
const EQUALITY: ReadonlySet<string> = new Set(["==", "==="]);

function absentValues(test: Node, isNegated = false): readonly Node[] {
  // The values whose absence lets the condition hold: `database` in `!database || id === null`, and `id`.
  const node = unwrapChain(test);
  if (node.type === "LogicalExpression") return [...absentValues(node.left, isNegated), ...absentValues(node.right, isNegated)];
  if (node.type === "UnaryExpression" && node.operator === "!") return absentValues(node.argument, !isNegated);
  if (isNegated) return [node];
  if (node.type !== "BinaryExpression" || !EQUALITY.has(node.operator)) return [];
  const isAbsent = isNullish(node.right) || ["", false].some((empty) => staticValue(node.right)?.value === empty);
  return isAbsent ? [node.left] : [];
}

function isServerSetup(input: Node, source: SourceCode, depth = 0): boolean {
  // Whether the value comes from the server's environment alone, so that no request can change it.
  const node = behindConstants(input, source);
  if (depth > MAX_DEPTH) return false;
  const isSetup = (part: Node): boolean => isServerSetup(part, source, depth + 1);
  switch (node.type) {
    case "AwaitExpression": {
      const call = unwrapChain(node.argument);
      return call.type === "CallExpression" && isSetupRead(call);
    }
    case "MemberExpression": return isEnvironment(node.object, source) ? !SWITCH.test(getPropertyName(node) ?? "") : isSetup(node.object);
    case "LogicalExpression": return node.operator !== "&&" && isSetup(node.left) && (staticValue(node.right) !== null || isSetup(node.right));
    case "CallExpression": return isSetupRead(node) || isCheckOfSetup(node, isSetup);
    default: return false;
  }
}

function isEnvironment(input: Node, source: SourceCode): boolean {
  // `env`, `process.env`, `import.meta.env`, `this.env`, `c.env` or `getCloudflareContext().env`.
  const node = behindConstants(input, source);
  if (node.type === "Identifier") return node.name === "env";
  if (node.type !== "MemberExpression" || getPropertyName(node) !== "env") return false;
  const owner = behindConstants(node.object, source);
  if (owner.type === "Identifier") return owner.name === "process" || isContext(owner, source);
  const call = owner.type === "AwaitExpression" ? unwrapChain(owner.argument) : owner;
  return owner.type === "MetaProperty" || owner.type === "ThisExpression" ||
    call.type === "CallExpression" && call.callee.type === "Identifier" && call.callee.name === "getCloudflareContext";
}

function isSetupRead(call: ESTree.CallExpression): boolean {
  const callee = unwrapChain(call.callee);
  const name = staticValue(call.arguments[0])?.value;
  if (typeof name === "string" && SWITCH.test(name)) return false;
  if (callee.type === "Identifier") return (call.arguments.length === 0 ? SETUP_READER : VARIABLE_READER).test(callee.name);
  // `serverEnv.read("API_KEY")`, but not `env.SESSIONS.get(id)`, which looks up a record.
  if (callee.type !== "MemberExpression" || !READ_METHODS.has(getPropertyName(callee))) return false;
  const object = unwrapChain(callee.object);
  return READER_OBJECT.test((object.type === "Identifier" ? object.name : getPropertyName(object)) ?? "");
}

function isCheckOfSetup(call: ESTree.CallExpression, isSetup: (part: Node) => boolean): boolean {
  // `isReal(apiKey)`, `KeySchema.safeParse(process.env.API_KEY)` or `process.env.API_KEY.trim()`.
  const callee = unwrapChain(call.callee);
  if (call.arguments.length > 0) return call.arguments.every(isSetup);
  return callee.type === "MemberExpression" && getPropertyName(callee) === "trim" && isSetup(callee.object);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Answer with an error status when the server lacks a database or a setting that the request needs.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      successStatus:
        "The server lacks a database or a setting here, but the status of this answer is a success, 200 by default, so `response.ok`, logs and alerts miss a broken deployment. Pass 503, and answer a wrong request on its own with 400.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return text.includes(".json(") && !hasBodyOnlyCaller(file) && !isTestFile(file) && !isGeneratedFile(file, text);
      },
      ReturnStatement(node) {
        const source = context.sourceCode;
        const answer = node.argument === null ? null : unwrapChain(node.argument);
        const parent = parentOf(node);
        const branch = parent?.type === "BlockStatement" ? parent : node;
        const condition = parentOf(branch);
        if (answer?.type !== "CallExpression" || condition?.type !== "IfStatement" || condition.consequent !== branch ||
          !isFailureSentAsSuccess(answer, source) || !absentValues(condition.test).some((value) => isServerSetup(value, source))) return;
        context.report({ node: answer, messageId: "successStatus" });
      },
    };
  },
});
