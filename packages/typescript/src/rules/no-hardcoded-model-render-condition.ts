/**
 * @fileoverview no-hardcoded-model-render-condition — a model name literal must not decide what the UI shows or enables.
 *
 * A render or `disabled` condition such as `model === "x"` freezes a model's capabilities into
 * the component. When the backend adds or renames a model the control lies until someone edits
 * the literal. Read the capability from the model metadata the backend returns.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-hardcoded-model-render-condition";
const DEFAULT_NAMES = String.raw`^(?:(?:selected|current|active|chosen|picked|default|effective)Model|model)(?:Id|Name|Slug)?$|^model_(?:id|name|slug)$`;
const DEFAULT_ATTRIBUTES = ["disabled", "hidden", "readOnly"] as const;
const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
/** `model.id` and `model.name` carry the model's identity. */
const IDENTITY_PROPERTIES: ReadonlySet<string> = new Set(["id", "name", "slug", "value", "key"]);
const STRING_TESTS: ReadonlySet<string> = new Set(["startsWith", "endsWith", "includes"]);
/** A bare `x.model` is a model choice only when `x` holds settings, not a car or a view model. */
const SETTINGS_RECEIVER = /config|settings?$|options|props|params|state|form|values|agent|assistant|session|draft|selection|preset|chat|llm|prompt|voice|data$/iu;
const BARE_MODEL = /^model(?:Id|Name|Slug)?$|^model_(?:id|name|slug)$/u;
const MAX_DEPTH = 3;

type Options = readonly [{ names?: string; attributes?: readonly string[] }];

function compile(pattern: string | undefined): RegExp {
  try {
    return new RegExp(pattern ?? DEFAULT_NAMES, "u");
  } catch {
    return new RegExp(DEFAULT_NAMES, "u");
  }
}

function lastName(input: Node): string | null {
  const node = unwrapExpression(input);
  if (node.type === "Identifier") return node.name;
  return node.type === "MemberExpression" ? getPropertyName(node) : null;
}

function isLiteralList(input: Node): boolean {
  const node = unwrapExpression(input);
  if (node.type !== "ArrayExpression") return false;
  let hasName = false;
  for (const element of node.elements) {
    if (element === null || element.type === "SpreadElement") return false;
    const text = staticString(element);
    if (text === null) return false;
    if (text.trim() !== "") hasName = true;
  }
  return hasName;
}

/** A non-empty string literal: comparing with `""` only asks whether a model is chosen. */
function isModelLiteral(node: Node): boolean {
  const text = staticString(node);
  return text !== null && text.trim() !== "";
}

/** The condition parts of a render expression: an `&&` left side or a ternary test, through `!` and nesting. */
function conditions(input: Node): Node[] {
  const node = unwrapExpression(input);
  if (node.type === "LogicalExpression") return node.operator === "&&" ? [node.left, ...conditions(node.right)] : [];
  if (node.type === "ConditionalExpression") return [node.test, ...conditions(node.consequent), ...conditions(node.alternate)];
  return [];
}

export default defineRule({
  meta: {
    defaultOptions: [{ names: DEFAULT_NAMES, attributes: [...DEFAULT_ATTRIBUTES] }],
    type: "problem",
    docs: { description: "Do not decide JSX rendering or disabling by comparing a model name to a string literal.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        names: {
          description: "Regular expression matched against the last name of a compared value (for example `model`, `selectedModel`). Add `provider` to also check provider names.",
          type: "string",
          minLength: 1,
        },
        attributes: {
          description: "JSX attributes whose value is a condition.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noHardcodedModel: "This condition compares a model name to a literal, so the control drifts from the backend when models change. Read the capability from model metadata instead.",
    },
  },
  createOnce(context) {
    let names = compile(undefined);
    let defaultNames = true;
    let attributes: ReadonlySet<string> = new Set(DEFAULT_ATTRIBUTES);

    /** The node of a model-versus-literal comparison inside `input`, or null. */
    function comparesModel(input: Node, depth = 0): ESTree.Node | null {
      const node = unwrapExpression(input);
      if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression") return null;
      if (node.type === "Identifier") {
        const init = depth < MAX_DEPTH ? constInit(node) : null;
        return init !== null && comparesModel(init, depth + 1) !== null ? node : null;
      }
      const direct = (node.type === "BinaryExpression" && EQUALITY.has(node.operator) && equalsModelLiteral(node)) ||
        (node.type === "CallExpression" && callTestsModel(node));
      if (direct) return node;
      let found: ESTree.Node | null = null;
      forEachOwnAstChild(node, (child) => {
        found = comparesModel(child, depth);
        return found !== null;
      });
      return found;
    }
    function equalsModelLiteral(node: Extract<Node, { type: "BinaryExpression" }>): boolean {
      const pairs: readonly (readonly [Node, Node])[] = [[node.left, node.right], [node.right, node.left]];
      return pairs.some(([value, literal]) => isModelValue(value) && isModelLiteral(literal));
    }

    function callTestsModel(node: ESTree.CallExpression): boolean {
      const callee = unwrapExpression(node.callee);
      const [argument] = node.arguments;
      if (callee.type !== "MemberExpression" || argument === undefined || argument.type === "SpreadElement") return false;
      const method = getPropertyName(callee);
      if (method === "includes" && isModelList(callee.object) && isModelValue(argument)) return true;
      return method !== null && STRING_TESTS.has(method) && isModelValue(callee.object) && isModelLiteral(argument);
    }

    /** Whether `input` reads the selected model: `model`, `selectedModel`, `config.model`, `model.id`. */
    function isModelValue(input: Node): boolean {
      const node = unwrapExpression(input);
      if (node.type === "Identifier") return names.test(node.name);
      if (node.type !== "MemberExpression") return false;
      const property = getPropertyName(node);
      if (property === null) return false;
      if (IDENTITY_PROPERTIES.has(property)) return isModelValue(node.object);
      if (!names.test(property)) return false;
      const modelField = property === "model" && node.object.type === "Identifier" && node.object.name === "model";
      if (!defaultNames || !BARE_MODEL.test(property) || modelField) return true;
      const receiver = lastName(node.object);
      return receiver !== null && SETTINGS_RECEIVER.test(receiver);
    }

    /** A const array of string literals, written inline or reached through a binding. */
    function isModelList(input: Node): boolean {
      const node = unwrapExpression(input);
      if (node.type === "ArrayExpression") return isLiteralList(node);
      if (node.type !== "Identifier") return false;
      const init = constInit(node);
      return init !== null && isLiteralList(init);
    }

    function constInit(identifier: Extract<Node, { type: "Identifier" }>): Node | null {
      const definition = findVariable(context.sourceCode.getScope(identifier), identifier.name)?.defs[0]?.node;
      if (definition?.type !== "VariableDeclarator" || definition.parent?.type !== "VariableDeclaration" || definition.parent.kind !== "const") return null;
      return definition.id.type === "Identifier" ? definition.init ?? null : null;
    }

    return {
      before() {
        const [options] = context.options as unknown as Options;
        names = compile(options.names);
        defaultNames = options.names === undefined || options.names === DEFAULT_NAMES;
        attributes = new Set(options.attributes ?? DEFAULT_ATTRIBUTES);
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, context.sourceCode.text));
      },
      JSXExpressionContainer(node: ESTree.JSXExpressionContainer) {
        if (node.expression.type === "JSXEmptyExpression") return;
        const parent = node.parent;
        let tests: Node[];
        if (parent.type === "JSXAttribute") {
          if (parent.name.type !== "JSXIdentifier" || !attributes.has(parent.name.name)) return;
          tests = [node.expression];
        } else if (parent.type === "JSXElement" || parent.type === "JSXFragment") {
          tests = conditions(node.expression);
        } else {
          return;
        }
        for (const test of tests) {
          const hit = comparesModel(test);
          if (hit !== null) {
            context.report({ node: hit, messageId: "noHardcodedModel" });
            return;
          }
        }
      },
    };
  },
});
