/**
 * @fileoverview no-duplicate-module-constant — one list, table or text per package, imported where it is used.
 *
 * Two modules that declare the same constant with the same value keep one fact in two places. The rule looks up each
 * upper-case constant in the package's other modules and reports a copy, when the value is too particular for two
 * modules to have picked it by chance.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { isErasedExpression, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { type ModuleBindings, moduleBindings } from "./_module-bindings.js";
import { copiesInPackage, isPackageSource, modulesDeclaring, packageIndex, packageRootOf, placeOfCopy } from "./_package-modules.js";

const NAME = "no-duplicate-module-constant";
const CONSTANT_NAME = /^_*[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/u;
const DIGITS = /\d+/gu;
/** A pattern with these flags remembers where it stopped, so two modules cannot share it. */
const STATEFUL_FLAGS = /[gy]/u;
const MIN_ITEMS = 3;
const MIN_TEXT = 16;
/** With one term, a calculation is only a number with its unit, such as some minutes in milliseconds. */
const MIN_TERMS = 2;
/** Factors that turn one unit of time or size into another, so every module writes them alike. */
const UNIT_FACTORS: ReadonlySet<unknown> = new Set([7, 24, 60, 365, 1000, 1024]);

interface Constant {
  readonly name: string;
  readonly id: Node;
  readonly node: ESTree.Expression;
}

function constants(program: ESTree.Program): Constant[] {
  return program.body.flatMap((statement) => {
    const declaration = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
    if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return [];
    return declaration.declarations.flatMap(({ id, init }) =>
      id.type === "Identifier" && init !== null && CONSTANT_NAME.test(id.name) ? [{ name: id.name, id, node: init }] : []);
  });
}

function isUnlikelyByChance(init: ESTree.Expression): boolean {
  const node = frozenValue(unwrapExpression(init));
  switch (node.type) {
    case "Literal":
      if ("regex" in node) return node.regex.pattern.length >= MIN_TEXT && !STATEFUL_FLAGS.test(node.regex.flags);
      return typeof node.value === "string" && node.value.length >= MIN_TEXT;
    case "TemplateLiteral":
      return node.expressions.length === 0 && (node.quasis[0]?.value.raw.length ?? 0) >= MIN_TEXT;
    case "BinaryExpression":
      return (literalsOfPlainData(node) ?? []).filter((part) => !UNIT_FACTORS.has(part)).length >= MIN_TERMS;
    case "ArrayExpression":
    case "NewExpression":
    case "ObjectExpression": {
      const items = literalsOfPlainData(node);
      return items !== null && items.length >= MIN_ITEMS && !differOnlyInNumber(items);
    }
    default:
      return false;
  }
}

function frozenValue(node: Node): Node {
  if (node.type !== "CallExpression" || node.callee.type !== "MemberExpression") return node;
  const { object, property } = node.callee;
  const [value] = node.arguments;
  return object.type === "Identifier" && object.name === "Object" && property.type === "Identifier" && property.name === "freeze" && value !== undefined
    ? unwrapExpression(value)
    : node;
}

function literalsOfPlainData(node: Node): unknown[] | null {
  if (isErasedExpression(node)) return literalsOfPlainData(node.expression);
  switch (node.type) {
    case "Literal":
      return [node.value];
    case "TemplateLiteral":
      return node.expressions.length === 0 ? [node.quasis[0]?.value.raw] : null;
    case "Identifier":
      return [];
    case "MemberExpression":
      return node.computed ? null : literalsOfPlainData(node.object);
    case "UnaryExpression":
      return literalsOfPlainData(node.argument);
    case "BinaryExpression":
      return allLiterals([node.left, node.right]);
    case "ArrayExpression":
      return allLiterals(node.elements);
    case "ObjectExpression":
      return allLiterals(node.properties.map((property) => property.type === "Property" && !property.computed && !property.method ? property.value : null));
    case "NewExpression":
      return node.callee.type === "Identifier" && (node.callee.name === "Map" || node.callee.name === "Set") ? allLiterals(node.arguments) : null;
    default:
      return null;
  }
}

function allLiterals(nodes: readonly (Node | null)[]): unknown[] | null {
  const found: unknown[] = [];
  for (const node of nodes) {
    const inside = node === null ? null : literalsOfPlainData(node);
    if (inside === null) return null;
    found.push(...inside);
  }
  return found;
}

function differOnlyInNumber(items: readonly unknown[]): boolean {
  return items.every((item) => typeof item === "string") && new Set(items.map((item) => item.replace(DIGITS, ""))).size === 1;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Declare each list, table or long text once per package and import it, instead of repeating it in another module.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      copiedConstant: "`{{name}}` repeats the constant in {{other}}, so a change to one leaves the other as it was. Keep one, in a module both files can import.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return context.sourceCode.text.includes("const ") && isPackageSource(context) ? undefined : false;
      },
      Program(program: ESTree.Program) {
        const path = context.filename;
        const own = constants(program).filter(({ node }) => isUnlikelyByChance(node));
        const packageRoot = own.length === 0 ? null : packageRootOf(path);
        if (packageRoot === null) return;
        const index = packageIndex(packageRoot);
        let module: ModuleBindings | undefined;
        for (const constant of own) {
          const { id, name } = constant;
          const paths = modulesDeclaring(index, name, path);
          if (paths.length === 0) continue;
          module ??= moduleBindings({ path, text: context.sourceCode.text, packageRoot, program });
          const copies = copiesInPackage(constant, {
            module,
            index,
            paths,
            mayContain: (text) => text.includes(name),
            declared: (peer) => constants(peer.program).find((other) => other.name === name),
            isCalledByFramework: () => false,
          });
          const other = placeOfCopy(copies, context.cwd);
          if (other !== null) context.report({ node: id, messageId: "copiedConstant", data: { name, other } });
        }
      },
    };
  },
});
