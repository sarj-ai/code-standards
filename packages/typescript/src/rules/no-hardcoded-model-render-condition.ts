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
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-hardcoded-model-render-condition";
const DEFAULT_NAMES = String.raw`^(?:[a-z]\w*)?(?:[Mm]odel)(?:Id|Name|Slug)?$|^model_(?:id|name|slug)$`;
const DEFAULT_ATTRIBUTES = ["disabled", "hidden", "readOnly"] as const;
const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);

type Options = readonly [{ names?: string; attributes?: readonly string[] }];

function compile(pattern: string | undefined): RegExp {
  try {
    return new RegExp(pattern ?? DEFAULT_NAMES, "u");
  } catch {
    return new RegExp(DEFAULT_NAMES, "u");
  }
}

/** Whether `node` compares a model-named value with a string literal, or a literal list holding it. */
function comparesModel(input: Node, names: RegExp): ESTree.Node | null {
  const node = unwrapExpression(input);
  if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression") return null;
  if (node.type === "BinaryExpression" && EQUALITY.has(node.operator)) {
    const pairs: readonly (readonly [Node, Node])[] = [[node.left, node.right], [node.right, node.left]];
    for (const [value, literal] of pairs) {
      const name = lastName(value);
      if (name !== null && names.test(name) && staticString(literal) !== null) return node;
    }
  }
  if (node.type === "CallExpression") {
    const callee = unwrapExpression(node.callee);
    const [argument] = node.arguments;
    if (callee.type === "MemberExpression" && getPropertyName(callee) === "includes" && argument !== undefined &&
      isLiteralList(callee.object) && names.test(lastName(argument) ?? "")) return node;
  }
  let found: ESTree.Node | null = null;
  forEachOwnAstChild(node, (child) => {
    found = comparesModel(child, names);
    return found !== null;
  });
  return found;
}

function lastName(input: Node): string | null {
  const node = unwrapExpression(input);
  if (node.type === "Identifier") return node.name;
  return node.type === "MemberExpression" ? getPropertyName(node) : null;
}

function isLiteralList(input: Node): boolean {
  const node = unwrapExpression(input);
  return node.type === "ArrayExpression" && node.elements.length > 0 &&
    node.elements.every((element) => element !== null && element.type !== "SpreadElement" && staticString(element) !== null);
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
    let attributes: ReadonlySet<string> = new Set(DEFAULT_ATTRIBUTES);

    return {
      before() {
        const [options] = context.options as unknown as Options;
        names = compile(options.names);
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
          const hit = comparesModel(test, names);
          if (hit !== null) {
            context.report({ node: hit, messageId: "noHardcodedModel" });
            return;
          }
        }
      },
    };
  },
});
