/** @fileoverview no-single-value-search-params — report a Next.js page that types a query value as one value, though a repeated parameter makes it a list. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { scopedFilename } from "../utils/paths.js";
import { stableFunction } from "../utils/stable-value-binding.js";
import { staticString } from "../utils/static-string.js";
import { typeBinding } from "../utils/type-binding.js";

const NAME = "no-single-value-search-params";
/** Next.js makes no App Router pages from `pages/app`, or from folders under `app` that start with an underscore. */
const PAGE_FILE = /(?<!(?:^|\/)pages\/|(?:^|\/)app\/(?:.*\/)?_.*\/)(?<=^|\/)app\/(?:[^_/][^/]*\/)*page\.tsx?$/u;
const NEXT: ReadonlySet<string> = new Set(["next"]);
/** Besides the page itself, Next.js passes `searchParams` to these exports. */
const METADATA_EXPORTS: ReadonlySet<string> = new Set(["generateMetadata", "generateViewport"]);
/** Built-in types that keep the keys and the value types of their argument. */
const WRAPPERS: ReadonlySet<string> = new Set(["Awaited", "NonNullable", "Partial", "Promise", "Readonly", "Required"]);
/** Aliases that refer to themselves are a type error. The limit keeps them from looping here. */
const MAX_DEPTH = 10;

type Values = "one" | "maybe-list" | "none";

interface SingleValues {
  readonly node: Node;
  readonly names: readonly string[];
}

interface NamedValue {
  readonly node: Node;
  readonly name: string;
  readonly type: Node;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Type the search parameters of a Next.js page as one value or a list.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      singleValue:
        "A URL that repeats a parameter (`?q=a&q=b`) makes Next.js pass a list, but this type promises one value for {{names}}. Type it as `string | string[]`, and choose one value before you use it.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        if (!PAGE_FILE.test(scopedFilename(context)) || !declaresPackage(context.filename, NEXT)) return false;
      },
      Program(program): void {
        if (program.body.some(isForceStatic)) return;
        const source = context.sourceCode;
        const reported = new Set<Node>();
        for (const type of entryPoints(program, source).flatMap((props) => memberTypes(props, "searchParams", source))) {
          const found = singleValues(type, source);
          if (found === null || reported.has(found.node)) continue;
          reported.add(found.node);
          context.report({ node: found.node, messageId: "singleValue", data: { names: found.names.join(", ") } });
        }
      },
    };
  },
});

// On a page with `export const dynamic = "force-static"`, `searchParams` is always empty.
function isForceStatic(statement: Node): boolean {
  if (statement.type !== "ExportNamedDeclaration" || statement.declaration?.type !== "VariableDeclaration") return false;
  return statement.declaration.declarations.some(({ id, init }) =>
    id.type === "Identifier" && id.name === "dynamic" && init && staticString(unwrapExpression(init)) === "force-static");
}

// The props types of the functions that Next.js calls with `searchParams`.
function entryPoints(program: ESTree.Program, source: SourceCode): readonly Node[] {
  return program.body.flatMap((statement) => exportedFunctions(statement)).flatMap((exported) => {
    const parameter = stableFunction(source, exported)?.params[0];
    const type = parameter?.type === "Identifier" || parameter?.type === "ObjectPattern" ? parameter.typeAnnotation?.typeAnnotation : null;
    return type ? [type] : [];
  });
}

function exportedFunctions(statement: Node): readonly Node[] {
  if (statement.type === "ExportDefaultDeclaration") return [statement.declaration];
  if (statement.type !== "ExportNamedDeclaration") return [];
  const { declaration } = statement;
  if (declaration?.type === "FunctionDeclaration") return METADATA_EXPORTS.has(declaration.id?.name ?? "") ? [declaration] : [];
  if (declaration?.type !== "VariableDeclaration") return [];
  return declaration.declarations.flatMap(({ id, init }) => id.type === "Identifier" && METADATA_EXPORTS.has(id.name) && init ? [init] : []);
}

function memberTypes(type: Node, name: string, source: SourceCode): readonly Node[] {
  return objectTypes(type, source).flatMap((shape) =>
    membersOf(shape).flatMap((member) =>
      member.type === "TSPropertySignature" && propertyName(member) === name && member.typeAnnotation ? [member.typeAnnotation.typeAnnotation] : []));
}

// The first value that can't be a list, with the names of all such values.
function singleValues(type: Node, source: SourceCode): SingleValues | null {
  const values = objectTypes(type, source).flatMap((shape) => valuesIn(shape))
    .map((value) => ({ ...value, kind: valuesOf(value.type, source) }));
  // In a union, another part may allow the list.
  const lists = new Set(values.filter(({ kind }) => kind === "maybe-list").map(({ name }) => name));
  const single = values.filter(({ kind, name }) => kind === "one" && !lists.has(name));
  const [first] = single;
  return first === undefined ? null : { node: first.node, names: [...new Set(single.map(({ name }) => name))] };
}

function valuesIn(shape: Node): readonly NamedValue[] {
  if (shape.type === "TSTypeReference") {
    const [key, type] = shape.typeArguments?.params ?? [];
    return type ? [{ node: type, name: key?.type === "TSStringKeyword" ? "every parameter" : "some parameters", type }] : [];
  }
  return membersOf(shape).flatMap((member) => {
    if (member.type !== "TSPropertySignature" && member.type !== "TSIndexSignature") return [];
    const type = member.typeAnnotation?.typeAnnotation;
    return type ? [{ node: member, name: describe(member), type }] : [];
  });
}

function describe(member: ESTree.TSPropertySignature | ESTree.TSIndexSignature): string {
  if (member.type === "TSIndexSignature") return "every parameter";
  const name = propertyName(member);
  return name === null ? "some parameters" : `\`${name}\``;
}

// The object types a type is made of: type literals, interfaces and `Record`. Types from other files are left out.
function objectTypes(type: Node, source: SourceCode, depth = 0): readonly Node[] {
  if (depth > MAX_DEPTH) return [];
  switch (type.type) {
    case "TSTypeLiteral":
    case "TSInterfaceDeclaration":
      return [type];
    case "TSUnionType":
    case "TSIntersectionType":
      return type.types.flatMap((part) => objectTypes(part, source, depth + 1));
    case "TSParenthesizedType":
      return objectTypes(type.typeAnnotation, source, depth + 1);
    case "TSTypeReference": {
      const name = globalTypeName(type, source);
      if (name === "Record") return [type];
      const inner = name === null ? localType(type, source) : WRAPPERS.has(name) ? type.typeArguments?.params[0] : null;
      return inner ? objectTypes(inner, source, depth + 1) : [];
    }
    default:
      return [];
  }
}

// Whether a value of this type can be a list. A type that can't be read here counts as `maybe-list`.
function valuesOf(type: Node, source: SourceCode, depth = 0): Values {
  if (depth > MAX_DEPTH) return "maybe-list";
  switch (type.type) {
    case "TSStringKeyword":
    case "TSNumberKeyword":
    case "TSBooleanKeyword":
    case "TSLiteralType":
    case "TSTemplateLiteralType":
      return "one";
    case "TSUndefinedKeyword":
    case "TSNullKeyword":
    case "TSNeverKeyword":
      return "none";
    case "TSParenthesizedType":
      return valuesOf(type.typeAnnotation, source, depth + 1);
    case "TSUnionType": {
      const parts = new Set(type.types.map((part) => valuesOf(part, source, depth + 1)));
      if (parts.has("maybe-list")) return "maybe-list";
      return parts.has("one") ? "one" : "none";
    }
    case "TSTypeReference": {
      const local = localType(type, source);
      return local === null ? "maybe-list" : valuesOf(local, source, depth + 1);
    }
    default:
      return "maybe-list";
  }
}

// The declaration in this file behind a type name: an interface, or what an alias without type parameters stands for.
function localType(reference: ESTree.TSTypeReference, source: SourceCode): Node | null {
  if (reference.typeName.type !== "Identifier") return null;
  const definitions = typeBinding(source, reference.typeName)?.defs ?? [];
  const declaration = definitions.length === 1 ? definitions[0]?.node : null;
  if (declaration?.type === "TSInterfaceDeclaration") return declaration;
  return declaration?.type === "TSTypeAliasDeclaration" && !declaration.typeParameters ? declaration.typeAnnotation : null;
}

// The name of a type that this file neither declares nor imports.
function globalTypeName(reference: ESTree.TSTypeReference, source: SourceCode): string | null {
  if (reference.typeName.type !== "Identifier") return null;
  return (typeBinding(source, reference.typeName)?.defs.length ?? 0) === 0 ? reference.typeName.name : null;
}

function membersOf(shape: Node): readonly Node[] {
  if (shape.type === "TSTypeLiteral") return shape.members;
  return shape.type === "TSInterfaceDeclaration" ? shape.body.body : [];
}

function propertyName(member: ESTree.TSPropertySignature): string | null {
  const { computed, key } = member;
  if (key.type === "Literal") return String(key.value);
  return key.type === "Identifier" && !computed ? key.name : null;
}
