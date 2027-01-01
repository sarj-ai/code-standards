/**
 * @fileoverview prefer-union-from-list — derive a string union from the constant list that holds all its members.
 *
 * Syntactic, within one file. The list becomes a readonly tuple, so a read that often stops compiling or gets a
 * narrower type silences the rule. A call or a component that keeps the exact type, and reads in other files, are not
 * seen; the compiler shows those.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsReference, tsVariable } from "../types.js";
import { isErasedExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration, stableConstInitializer, writtenMember } from "../utils/stable-value-binding.js";
import { getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";
import { MUTATING_METHODS } from "./prefer-immutable-module-constant.js";

const NAME = "prefer-union-from-list";
/** Two members are mostly pairs such as `"ar" | "en"`, which nobody extends. */
const MIN_MEMBERS = 3;
/** Calls that remember the exact type of their first value. */
const STATE_CALLS: ReadonlySet<string> = new Set(["createContext", "useReducer", "useRef", "useState"]);
/** A cast that a tuple can still take, unlike `LIST as string[]`. */
const READONLY_CAST = /^[\w$]+\s+(?:as|satisfies)\s+(?:readonly|ReadonlyArray|unknown)\b/u;

type Alias = ESTree.TSTypeAliasDeclaration;

interface FullList {
  readonly node: ESTree.VariableDeclarator;
  readonly alias: Alias;
  readonly isReadonly: boolean;
}

/** The list of a declarator, when it holds each member of a union of this file exactly once. */
function fullList(node: ESTree.VariableDeclarator, aliases: readonly Alias[], source: SourceCode): FullList | null {
  const list = node.init === null ? null : unwrapExpression(node.init);
  if (list?.type !== "ArrayExpression" || node.id.type !== "Identifier") return null;
  const annotation = node.id.typeAnnotation?.typeAnnotation;
  const type = annotation ?? (node.init?.type === "TSSatisfiesExpression" ? node.init.typeAnnotation : null);
  const element = type === null ? null : elementOf(type, source);
  const name = element?.type === "TSTypeReference" && element.typeName.type === "Identifier" ? element.typeName.name : null;
  const entries = new Set(list.elements.map(textOf));
  if (entries.has(null) || entries.size !== list.elements.length || entries.size < MIN_MEMBERS) return null;
  const alias = aliases.find(({ id, typeAnnotation }) => {
    const members = new Set(membersOf(typeAnnotation));
    return id.name === name && entries.size === members.size && entries.isSubsetOf(members);
  });
  const isReadonly = annotation === undefined
    ? /^[\s)]*as const\b/u.test(source.text.slice(list.range[1]))
    : /^readonly/iu.test(source.getText(annotation));
  return alias === undefined ? null : { node, alias, isReadonly };
}

/** `U` in `U[]`, `readonly U[]`, `Array<U>`, `ReadonlyArray<U>` and `Readonly<U[]>`. */
function elementOf(type: Node, source: SourceCode): Node | null {
  if (type.type === "TSArrayType") return type.elementType;
  if (type.type === "TSTypeOperator") return elementOf(type.typeAnnotation, source);
  const argument = type.type === "TSTypeReference" ? type.typeArguments?.params[0] : undefined;
  if (type.type !== "TSTypeReference" || argument === undefined || type.typeName.type !== "Identifier" ||
    !isUnshadowedGlobal(source, type.typeName)) return null;
  if (type.typeName.name === "Readonly") return elementOf(argument, source);
  return type.typeName.name === "Array" || type.typeName.name === "ReadonlyArray" ? argument : null;
}

function textOf(node: Node | null): string | null {
  return node?.type === "Literal" && typeof node.value === "string" ? node.value : null;
}

/** The texts of a union, with `null` for a member that is not a text. */
function membersOf(type: Node): readonly (string | null)[] {
  if (type.type === "TSUnionType") return type.types.flatMap(membersOf);
  return [type.type === "TSLiteralType" ? textOf(type.literal) : null];
}

/** A comment on a member, which has no place left when the union is derived. */
function hasMemberComment({ id, loc, range }: Alias, source: SourceCode): boolean {
  return source.getAllComments().some((comment) => comment.range[0] > id.range[1] &&
    (comment.range[0] < range[1] || loc.start.line < loc.end.line && comment.loc.start.line === loc.end.line));
}

/**
 * Whether a read of the list normally works the same when the list becomes a readonly tuple. `typeof LIST` is not a
 * safe read: it may be a check that the list is complete.
 */
function isSafeRead(reference: TsReference, isReadonly: boolean, source: SourceCode): boolean {
  if (reference.init === true || !reference.isValueReference) return true;
  const parent = parentOf(reference.identifier);
  if (parent === null) return true;
  if (isErasedExpression(parent)) return READONLY_CAST.test(source.getText(parent));
  switch (parent.type) {
    case "ForOfStatement":
    case "SpreadElement":
      return true;
    case "MemberExpression":
      return isSafeMember(parent, source);
    case "NewExpression":
      return parent.callee.type === "Identifier" && parent.callee.name === "Set";
    case "ExportSpecifier":
    case "JSXExpressionContainer":
      return isReadonly;
    case "VariableDeclarator":
      return isReadonly && parent.id.typeAnnotation != null;
    case "CallExpression": {
      const { callee } = parent;
      return isReadonly && !STATE_CALLS.has(callee.type === "Identifier" ? callee.name : getPropertyName(callee) ?? "");
    }
    default:
      return false;
  }
}

/** `LIST.map(...)`, `LIST[index]` and `LIST.length > 1`, but not `LIST[0]`, whose type is one member. */
function isSafeMember(member: ESTree.MemberExpression, source: SourceCode): boolean {
  const name = getPropertyName(member) ?? "";
  const { parent, property } = member;
  if (name === "length") return parent.type === "BinaryExpression" && !/^[!=]/u.test(parent.operator);
  const constant = member.computed && property.type === "Identifier" ? stableConstInitializer(source, property)?.value : null;
  return !MUTATING_METHODS.has(name) && !/^\d+$/u.test(name) && constant?.type !== "Literal" && !writtenMember(member);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Derive a string union from the constant list that holds all its members.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      derive:
        "`{{list}}` and `{{union}}` repeat the same members by hand, and the type of `{{list}}` does not say when a member of `{{union}}` is missing from it. " +
        "Write the list without a type or `satisfies`, and derive the union from it: `const {{list}} = [...] as const; type {{union}} = (typeof {{list}})[number];`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(path) && !isStoryFile(path) && !isGeneratedFile(path, context.sourceCode.text);
      },
      Program({ body }) {
        const source = context.sourceCode;
        const statements = body.map((statement) => statement.type === "ExportNamedDeclaration" ? statement.declaration : statement);
        const aliases = statements.flatMap((statement) => statement?.type === "TSTypeAliasDeclaration" && statement.typeParameters == null ? [statement] : []);
        const lists = statements
          .flatMap((statement) => statement?.type === "VariableDeclaration" && isConstDeclaration(statement) ? statement.declarations : [])
          .map((node) => fullList(node, aliases, source)).filter((list) => list !== null);
        for (const { node, alias, isReadonly } of lists) {
          const variable = source.getDeclaredVariables(node)[0];
          // Another file may change or cast a list that is exported without `readonly`.
          const isOpen = !isReadonly && parentOf(node.parent)?.type === "ExportNamedDeclaration";
          if (variable === undefined || isOpen || lists.some((other) => other.node !== node && other.alias === alias) || hasMemberComment(alias, source) ||
            !tsVariable(variable).references.every((reference) => isSafeRead(reference, isReadonly, source))) continue;
          context.report({ node, messageId: "derive", data: { list: variable.name, union: alias.id.name } });
        }
      },
    };
  },
});
