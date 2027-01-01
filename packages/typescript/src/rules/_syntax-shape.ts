/** @fileoverview _syntax-shape — write code down so that two copies agree when only names of locals, types and formatting differ. */

import type { ESTree, Node } from "../types.js";
import { isErasedExpression, isFunction, isNode } from "../utils/ast.js";

const INTRINSIC_ELEMENT = /^[a-z]/u;
const RELATIVE_SPECIFIER = /^\.{1,2}(?:\/|$)/u;
const TYPE_STATEMENT = /^TS(?:TypeAlias|Interface)Declaration$/u;
const SKIPPED_KEYS: ReadonlySet<string> = new Set([
  "closingElement", "end", "loc", "parent", "range", "shorthand", "start", "type", "typeAnnotation", "typeArguments",
]);
/** Names whose value depends on the file or the call, so the code cannot move. */
const PLACE_NAMES: ReadonlySet<string> = new Set(["__dirname", "__filename", "arguments", "require"]);

export type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

export interface SyntaxShape {
  readonly text: string;
  /** The names the code takes from its module or the global scope. */
  readonly names: ReadonlySet<string>;
  /** Every identifier that is not a local, so every copy contains it. */
  readonly words: ReadonlySet<string>;
  /** Syntax nodes, without types; for a function, those of its body. */
  readonly size: number;
  /** Whether the code means the same in another file. */
  readonly movable: boolean;
}

const shapes = new WeakMap<Node, SyntaxShape>();

export function syntaxShape(node: Node): SyntaxShape {
  let shape = shapes.get(node);
  if (shape === undefined) {
    shape = new ShapeWriter().write(node);
    shapes.set(node, shape);
  }
  return shape;
}

class ShapeWriter {
  readonly #parts: string[] = [];
  readonly #names = new Set<string>();
  readonly #words = new Set<string>();
  readonly #scopes: Map<string, number>[] = [];
  #locals = 0;
  #size = 0;
  #movable = true;

  write(node: Node): SyntaxShape {
    if (isFunction(node)) this.#function(node, "outermost");
    else this.#visit(node);
    return { text: this.#parts.join(" "), names: this.#names, words: this.#words, size: this.#size, movable: this.#movable };
  }

  /** `function` and arrow forms agree here because code that reads `this` or `arguments` is not movable. */
  #function(node: FunctionNode, place: "nested" | "outermost"): void {
    this.#parts.push(`function${node.async ? " async" : ""}${node.generator ? " *" : ""}(`);
    this.#scoped(node.params.flatMap(patternNames), () => {
      for (const parameter of node.params) this.#visit(parameter);
      this.#parts.push(")");
      if (place === "outermost") this.#size = 0;
      const { body } = node;
      if (body === null) return;
      if (body.type === "BlockStatement") {
        this.#visit(body);
        return;
      }
      this.#size += 2;
      this.#parts.push("BlockStatement{", "body[", "ReturnStatement{", "argument");
      this.#visit(body);
      this.#parts.push("}", "]", "}");
    });
  }

  #scoped(names: readonly string[], inside: () => void): void {
    const scope = new Map<string, number>();
    for (const name of names) if (!scope.has(name)) scope.set(name, this.#locals++);
    this.#scopes.push(scope);
    inside();
    this.#scopes.pop();
  }

  #visit(node: Node): void {
    if (isErasedExpression(node) || node.type === "TSInstantiationExpression" || node.type === "ParenthesizedExpression") {
      this.#visit(node.expression);
      return;
    }
    if (TYPE_STATEMENT.test(node.type)) return;
    this.#size += 1;
    if (node.type === "Identifier" || node.type === "JSXIdentifier" && !INTRINSIC_ELEMENT.test(node.name)) this.#reference(node.name);
    else if (node.type === "JSXIdentifier") this.#word(node.name);
    else if (node.type === "Literal") this.#parts.push(literalText(node));
    else if (node.type === "TemplateElement") this.#parts.push(JSON.stringify(node.value.raw));
    else if (node.type === "JSXText") this.#parts.push(JSON.stringify(renderedText(node.value)));
    else if (isFunction(node)) {
      this.#parts.push(node.type);
      this.#function(node, "nested");
    } else {
      this.#movable &&= !dependsOnPlace(node);
      this.#scoped(blockNames(node), () => { this.#children(node); });
    }
  }

  #children(node: Node): void {
    this.#parts.push(`${node.type}{`);
    for (const key of Object.keys(node).toSorted()) {
      if (SKIPPED_KEYS.has(key)) continue;
      const value: unknown = (node as unknown as Record<string, unknown>)[key];
      if (Array.isArray(value)) this.#list(key, value);
      else if (isNode(value)) this.#child(node, key, value);
      else if (typeof value === "string" || value === true) this.#parts.push(`${key}=${JSON.stringify(value)}`);
    }
    this.#parts.push("}");
  }

  #list(key: string, items: readonly unknown[]): void {
    this.#parts.push(`${key}[`);
    for (const item of items) {
      if (!isNode(item)) this.#parts.push(",");
      else if (item.type !== "JSXText" || renderedText(item.value) !== "") this.#visit(item);
    }
    this.#parts.push("]");
  }

  #child(node: Node, key: string, child: Node): void {
    this.#parts.push(key);
    if (isPlainName(node, key) && (child.type === "Identifier" || child.type === "JSXIdentifier")) {
      this.#size += 1;
      this.#word(child.name);
    } else if (key === "object" && child.type === "JSXIdentifier") this.#reference(child.name);
    else this.#visit(child);
  }

  #word(name: string): void {
    this.#words.add(name);
    this.#parts.push(`.${name}`);
  }

  #reference(name: string): void {
    const local = this.#scopes.findLast((scope) => scope.has(name))?.get(name);
    if (local !== undefined) {
      this.#parts.push(`#${String(local)}`);
      return;
    }
    this.#names.add(name);
    this.#words.add(name);
    this.#parts.push(name);
    if (PLACE_NAMES.has(name)) this.#movable = false;
  }
}

/** Whether `key` holds a name that is part of the syntax and never refers to a variable. */
export function isPlainName(node: Node, key: string): boolean {
  if (key === "property" || key === "key") return !("computed" in node && node.computed);
  return key === "label" || key === "meta" || key === "name" && node.type === "JSXAttribute";
}

function literalText(node: Extract<Node, { type: "Literal" }>): string {
  if ("regex" in node) return `/${node.regex.pattern}/${node.regex.flags}`;
  return typeof node.value === "bigint" ? `${String(node.value)}n` : JSON.stringify(node.value);
}

/** JSX drops line breaks with the spaces around them, so indentation is formatting. */
function renderedText(raw: string): string {
  const lines = raw.split(/\r\n|[\r\n]/u);
  return lines
    .map((line, position) => {
      const start = position === 0 ? line : line.replace(/^[ \t]+/u, "");
      return position === lines.length - 1 ? start : start.replace(/[ \t]+$/u, "");
    })
    .filter((line) => line !== "")
    .join(" ");
}

function dependsOnPlace(node: Node): boolean {
  if (node.type === "ThisExpression") return true;
  if (node.type === "ImportExpression") {
    const { source } = node;
    const start = source.type === "TemplateLiteral" ? source.quasis[0]?.value.raw : source.type === "Literal" ? source.value : undefined;
    return typeof start === "string" && RELATIVE_SPECIFIER.test(start);
  }
  if (node.type === "MemberExpression") return isImportMeta(node.object) && !(node.property.type === "Identifier" && node.property.name === "env");
  return false;
}

function isImportMeta(node: Node): boolean {
  return node.type === "MetaProperty" && node.meta.name === "import";
}

/** The names a statement or a construct with its own scope declares for the code inside it. */
function blockNames(node: Node): string[] {
  switch (node.type) {
    case "BlockStatement":
    case "StaticBlock":
      return node.body.flatMap(declaredNames);
    case "SwitchStatement":
      return node.cases.flatMap((item) => item.consequent.flatMap(declaredNames));
    case "ForStatement":
      return node.init === null ? [] : declaredNames(node.init);
    case "ForInStatement":
    case "ForOfStatement":
      return declaredNames(node.left);
    case "CatchClause":
      return node.param === null ? [] : patternNames(node.param);
    case "ClassExpression":
      return node.id === null ? [] : [node.id.name];
    default:
      return [];
  }
}

function declaredNames(statement: Node): string[] {
  if (statement.type === "VariableDeclaration") return statement.declarations.flatMap((item) => patternNames(item.id));
  return (statement.type === "FunctionDeclaration" || statement.type === "ClassDeclaration") && statement.id !== null ? [statement.id.name] : [];
}

export function patternNames(pattern: Node): string[] {
  switch (pattern.type) {
    case "Identifier":
      return [pattern.name];
    case "AssignmentPattern":
      return patternNames(pattern.left);
    case "RestElement":
      return patternNames(pattern.argument);
    case "ObjectPattern":
      return pattern.properties.flatMap((property) => patternNames(property.type === "Property" ? property.value : property));
    case "ArrayPattern":
      return pattern.elements.flatMap((element) => element === null ? [] : patternNames(element));
    default:
      return [];
  }
}
