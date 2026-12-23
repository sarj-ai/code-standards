/**
 * @fileoverview no-pass-through-wrapper-component — report React components that only forward props to a single JSX element.
 */

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isDesignSystemFile } from "../utils/tailwind.js";

const NAME = "no-pass-through-wrapper-component";
const COMPONENT_NAME_RE = /^[A-Z]/u;
const NATIVE_ELEMENT_NAME_RE = /^[a-z]/u;

type ComponentFunction =
  | ESTree.Function
  | ESTree.ArrowFunctionExpression;

interface ForwardedParams {
  readonly spreadName: string;
  readonly childrenName: string | null;
}

function inspectComponent(
  name: string,
  fn: ComponentFunction,
  filename: string,
): ESTree.JSXElement | null {
  if (
    !COMPONENT_NAME_RE.test(name) ||
    fn.async ||
    fn.generator ||
    (fn.typeParameters !== null && fn.typeParameters !== undefined)
  ) {
    return null;
  }
  const forwarded = forwardedParams(fn.params);
  if (forwarded === null || fn.body === null) return null;
  const element = singleReturnedJsxElement(fn.body);
  if (element === null || !isPureForwardElement(element, forwarded)) return null;
  return isNativeElement(element) && isDesignSystemFile(filename) ? null : element;
}

function isNativeElement({ openingElement: { name } }: ESTree.JSXElement): boolean {
  return name.type === "JSXIdentifier" && NATIVE_ELEMENT_NAME_RE.test(name.name);
}

function forwardedParams(params: readonly ESTree.ParamPattern[]): ForwardedParams | null {
  if (params.length !== 1) return null;
  const [param] = params;
  if (param === undefined) return null;
  if (param.type === "Identifier") return { spreadName: param.name, childrenName: null };
  if (param.type !== "ObjectPattern") return null;
  let spreadName: string | null = null;
  let childrenName: string | null = null;
  for (const property of param.properties) {
    if (property.type === "RestElement") {
      if (property.argument.type !== "Identifier" || spreadName !== null) return null;
      spreadName = property.argument.name;
      continue;
    }
    if (
      property.computed ||
      property.key.type !== "Identifier" ||
      property.key.name !== "children" ||
      property.value.type !== "Identifier" ||
      childrenName !== null
    ) {
      return null;
    }
    childrenName = property.value.name;
  }
  return spreadName === null ? null : { spreadName, childrenName };
}

function singleReturnedJsxElement(body: ESTree.BlockStatement | ESTree.Expression): ESTree.JSXElement | null {
  if (body.type !== "BlockStatement") {
    const unwrapped = unwrapExpression(body);
    return unwrapped.type === "JSXElement" ? unwrapped : null;
  }
  if (body.body.length !== 1) return null;
  const [statement] = body.body;
  if (statement?.type !== "ReturnStatement" || statement.argument === null) return null;
  const unwrapped = unwrapExpression(statement.argument);
  return unwrapped.type === "JSXElement" ? unwrapped : null;
}

function isPureForwardElement(element: ESTree.JSXElement, forwarded: ForwardedParams): boolean {
  const { openingElement } = element;
  if (
    (openingElement.typeArguments !== null && openingElement.typeArguments !== undefined) ||
    openingElement.attributes.length !== 1
  ) {
    return false;
  }
  const [attribute] = openingElement.attributes;
  if (attribute?.type !== "JSXSpreadAttribute") return false;
  const spreadArg = unwrapExpression(attribute.argument);
  if (spreadArg.type !== "Identifier" || spreadArg.name !== forwarded.spreadName) return false;
  return matchesForwardedChildren(element.children, forwarded.childrenName);
}

function matchesForwardedChildren(children: readonly ESTree.JSXChild[], childrenName: string | null): boolean {
  const meaningful = children.filter((child) => {
    if (child.type === "JSXText") return child.value.trim().length > 0;
    return !(child.type === "JSXExpressionContainer" && child.expression.type === "JSXEmptyExpression");
  });
  if (childrenName === null) return meaningful.length === 0;
  if (meaningful.length !== 1) return false;
  const [only] = meaningful;
  if (only?.type !== "JSXExpressionContainer" || only.expression.type === "JSXEmptyExpression") return false;
  const expr = unwrapExpression(only.expression);
  return expr.type === "Identifier" && expr.name === childrenName;
}

function jsxTargetName(name: ESTree.JSXOpeningElement["name"]): string {
  if (name.type === "JSXIdentifier") return name.name;
  if (name.type === "JSXMemberExpression") return `${jsxTargetName(name.object)}.${name.property.name}`;
  return `${name.namespace.name}:${name.name.name}`;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Avoid pass-through wrapper components that only forward props to a single element.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      passThroughComponent:
        "Component `{{name}}` only forwards props to `<{{target}} />` without adding logic, defaults, or styling. Use `<{{target}} />` directly or add the missing specialization.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      FunctionDeclaration(node: ESTree.Function) {
        if (node.id === null) return;
        const element = inspectComponent(node.id.name, node, context.filename);
        if (element !== null) {
          context.report({
            node,
            messageId: "passThroughComponent",
            data: { name: node.id.name, target: jsxTargetName(element.openingElement.name) },
          });
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.id.type !== "Identifier" || node.init === null) return;
        const init = unwrapExpression(node.init);
        if (init.type !== "ArrowFunctionExpression" && init.type !== "FunctionExpression") return;
        const element = inspectComponent(node.id.name, init, context.filename);
        if (element !== null) {
          context.report({
            node,
            messageId: "passThroughComponent",
            data: { name: node.id.name, target: jsxTargetName(element.openingElement.name) },
          });
        }
      },
    };
  },
});
