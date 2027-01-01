/**
 * @fileoverview prefer-union-from-list — derive a string union from the constant list that holds all its members.
 *
 * Syntactic for a union that the list's file writes. Types find a union of another module, one that a field of a type
 * has, and one that is derived from another list or from a Zod enum; they are asked only about a list that passes every
 * other check. The list becomes a readonly tuple, so a read that often stops compiling or gets a narrower type silences
 * the rule. A call or a component that keeps the exact type, and reads in other files, are not seen; the compiler shows
 * those.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsReference, tsVariable } from "../types.js";
import { isConstAssertion, isErasedExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration, stableConstInitializer, writtenMember } from "../utils/stable-value-binding.js";
import { getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { findTypeBinding } from "../utils/type-binding.js";
import { type Advice, hasMemberComment, isSame, typedAdvice, unionOf } from "./_union-list-source.js";
import { MUTATING_METHODS } from "./prefer-immutable-module-constant.js";

const NAME = "prefer-union-from-list";
/** Two members are mostly pairs such as `"ar" | "en"`, which nobody extends. */
const MIN_MEMBERS = 3;
/** Calls that remember the exact type of their first value. */
const STATE_CALLS: ReadonlySet<string> = new Set(["createContext", "useReducer", "useRef", "useState"]);
/** A cast that a tuple can still take, unlike `LIST as string[]`. */
const READONLY_CAST = /^[\w$]+\s+(?:as|satisfies)\s+(?:readonly|ReadonlyArray|unknown)\b/u;

type Alias = ESTree.TSTypeAliasDeclaration;

interface List {
  readonly node: ESTree.VariableDeclarator;
  readonly name: string;
  readonly element: Node;
  /** `View` or `Claim["benefit"]`. */
  readonly union: string;
  /** The union, when this file writes its members. */
  readonly alias: Alias | undefined;
  readonly entries: ReadonlySet<string | null>;
  readonly isReadonly: boolean;
  readonly isFrozen: boolean;
  /** Comments may say why the list is written again. */
  readonly hasComment: boolean;
}

function typedList(node: ESTree.VariableDeclarator, aliases: readonly Alias[], source: SourceCode): List | null {
  if (node.init === null || node.id.type !== "Identifier") return null;
  const frozen = frozenArgument(node.init, source);
  const target = frozen ?? node.init;
  const list = unwrapExpression(target);
  if (list.type !== "ArrayExpression") return null;
  const annotation = node.id.typeAnnotation?.typeAnnotation;
  const satisfied = node.init.type === "TSSatisfiesExpression"
    ? node.init.typeAnnotation
    : target.type === "TSSatisfiesExpression" ? target.typeAnnotation : null;
  const matched = unionElementOf(annotation ?? satisfied, source);
  if (matched === null) return null;
  const entries = new Set(list.elements.map(textOf));
  if (entries.has(null) || entries.size !== list.elements.length || entries.size < MIN_MEMBERS) return null;
  const isReadonly = annotation === undefined
    ? frozen !== null || node.init.type === "TSSatisfiesExpression" && isConstAssertion(node.init.expression)
    : isReadonlyType(annotation, source);
  const hasComment = hasMemberComment(source.text, list.range[0], list.range[1]) || source.getCommentsBefore(statementOf(node)).length > 0;
  return {
    node,
    name: node.id.name,
    element: matched.element,
    union: matched.union,
    alias: aliases.find(({ id }) => id.name === matched.union),
    entries,
    isReadonly,
    isFrozen: frozen !== null,
    hasComment,
  };
}

function frozenArgument(node: Node, source: SourceCode): Node | null {
  const unwrapped = unwrapExpression(node);
  return unwrapped.type === "CallExpression" && unwrapped.callee.type === "MemberExpression" &&
    !unwrapped.callee.computed && unwrapped.callee.object.type === "Identifier" &&
    unwrapped.callee.object.name === "Object" && isUnshadowedGlobal(source, unwrapped.callee.object) &&
    unwrapped.callee.property.type === "Identifier" && unwrapped.callee.property.name === "freeze" &&
    unwrapped.arguments[0] !== undefined
    ? unwrapped.arguments[0] : null;
}

function unionElementOf(type: Node | null | undefined, source: SourceCode): { readonly element: Node; readonly union: string } | null {
  const element = type == null ? null : elementOf(type, source);
  const union = element === null ? null : unionNameOf(element);
  return element !== null && union !== null ? { element, union } : null;
}

function isReadonlyType(type: Node, source: SourceCode): boolean {
  if (type.type === "TSParenthesizedType") return isReadonlyType(type.typeAnnotation, source);
  if (type.type === "TSTypeOperator") return type.operator === "readonly";
  return type.type === "TSTypeReference" && type.typeName.type === "Identifier" &&
    (type.typeName.name === "Readonly" || type.typeName.name === "ReadonlyArray") &&
    isUnshadowedGlobal(source, type.typeName);
}

function statementOf({ parent }: ESTree.VariableDeclarator): Node {
  const outer = parentOf(parent);
  return outer?.type === "ExportNamedDeclaration" ? outer : parent;
}

function elementOf(type: Node, source: SourceCode): Node | null {
  if (type.type === "TSParenthesizedType") return elementOf(type.typeAnnotation, source);
  if (type.type === "TSArrayType") return type.elementType;
  if (type.type === "TSTypeOperator") return type.operator === "readonly" ? elementOf(type.typeAnnotation, source) : null;
  const argument = type.type === "TSTypeReference" ? type.typeArguments?.params[0] : undefined;
  if (type.type !== "TSTypeReference" || argument === undefined || type.typeName.type !== "Identifier" ||
    !isUnshadowedGlobal(source, type.typeName)) return null;
  if (type.typeName.name === "Readonly") return elementOf(argument, source);
  return type.typeName.name === "Array" || type.typeName.name === "ReadonlyArray" ? argument : null;
}

function unionNameOf(type: Node): string | null {
  if (type.type === "TSParenthesizedType") return unionNameOf(type.typeAnnotation);
  if (type.type === "TSTypeReference") {
    return type.typeName.type === "Identifier" && type.typeArguments == null ? type.typeName.name : null;
  }
  if (type.type !== "TSIndexedAccessType") return null;
  const key = literalTypeTextOf(type.indexType);
  const owner = key === null ? null : unionNameOf(type.objectType);
  return owner === null ? null : `${owner}[${JSON.stringify(key)}]`;
}

function literalTypeTextOf(type: Node): string | null {
  if (type.type === "TSParenthesizedType") return literalTypeTextOf(type.typeAnnotation);
  return type.type === "TSLiteralType" ? textOf(type.literal) : null;
}

function textOf(node: Node | null): string | null {
  return node?.type === "Literal" && typeof node.value === "string" ? node.value : null;
}

function membersOf(type: Node): readonly (string | null)[] {
  if (type.type === "TSParenthesizedType") return membersOf(type.typeAnnotation);
  if (type.type === "TSUnionType") return type.types.flatMap(membersOf);
  return [literalTypeTextOf(type)];
}

function fallbackAdvice(list: List): Advice | null {
  return list.alias ? { messageId: "derive", union: list.union } : null;
}

function isSafeRead(reference: TsReference, isReadonly: boolean, source: SourceCode): boolean {
  // `typeof LIST` is not a safe read: it may be a check that the list is complete.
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

function isSafeMember(member: ESTree.MemberExpression, source: SourceCode): boolean {
  // `LIST[0]` has the type of one member, unlike `LIST[index]`.
  const name = getPropertyName(member) ?? "";
  const { parent, property } = member;
  if (name === "length") return parent.type === "BinaryExpression" && !/^[!=]/u.test(parent.operator);
  const constant = member.computed && property.type === "Identifier" ? stableConstInitializer(source, property)?.value : null;
  return !MUTATING_METHODS.has(name) && !/^\d+$/u.test(name) && constant?.type !== "Literal" && !writtenMember(member);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Derive a string union from the constant list that holds all its members, and write that list once.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      derive:
        "`{{list}}` and `{{union}}` repeat the same members by hand, and the type of `{{list}}` does not say when a member of `{{union}}` is missing from it. " +
        "Write the list without a type or `satisfies`, and derive the union from it: `const {{list}} = [...] as const; type {{union}} = (typeof {{list}})[number];`.",
      field:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Beside the type that has this field, write `const {{list}} = [...] as const;`, and type the field `(typeof {{list}})[number]`. " +
        "If that type is in another file, export the list there, and import it here and wherever `{{list}}` is used. " +
        "If another file already has the list in a different order, this one may stay.",
      share:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Beside the union, write `export const {{list}} = [...] as const; export type {{union}} = (typeof {{list}})[number];`, and import it here and wherever `{{list}}` is used. " +
        "If another file already has the list in a different order, this one may stay.",
      reuse:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Use `{{source}}`, which has them in the same order, here and wherever `{{list}}` is used; export it if needed.",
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
        const aliases = statements.flatMap((statement) => statement?.type === "TSTypeAliasDeclaration" && statement.typeParameters == null &&
          !membersOf(statement.typeAnnotation).includes(null) ? [statement] : []);
        const all = statements
          .flatMap((statement) => statement?.type === "VariableDeclaration" && isConstDeclaration(statement) ? statement.declarations : [])
          .map((node) => typedList(node, aliases, source)).filter((list) => list !== null);
        const lists = all.filter((list) => {
          const { node, element, union, alias, entries, isReadonly, isFrozen } = list;
          const variable = source.getDeclaredVariables(node)[0];
          // Another file may change or cast a list that is exported without `readonly`.
          const isOpen = !isReadonly && statementOf(node).type === "ExportNamedDeclaration";
          if (isFrozen || variable === undefined || isOpen || all.some((other) => other !== list && other.union === union && isSame(other.entries, entries))) return false;
          const isCandidate = alias === undefined ? findTypeBinding(source.getScope(element), union.replace(/\[.*/u, "")) !== null
            : isSame(entries, new Set(membersOf(alias.typeAnnotation))) && !hasMemberComment(source.text, alias.id.range[1], alias.range[1]);
          return isCandidate && tsVariable(variable).references.every((reference) => isSafeRead(reference, isReadonly, source));
        });
        const needsTypes = lists.length > 0 && all.some(({ alias }) => alias === undefined);
        const typed = !needsTypes ? null : tsrsServices(context)?.run((file) => {
          const native = nativeTypes(file);
          const unions = new Map(all.map((list) => {
            const element = native.outerNode(list.element);
            return [list, element && unionOf(element, native)] as const;
          }));
          return lists.map((list) => {
            const union = unions.get(list);
            const isRepeated = union !== undefined &&
              all.some((other) => other !== list && unions.get(other)?.type === union.type && isSame(other.entries, list.entries));
            const found = isRepeated ? null : list.alias ? fallbackAdvice(list) : typedAdvice(list, union, native, context.cwd);
            return [list, found] as const;
          });
        });
        const advice = typed == null ? null : new Map(typed);
        for (const list of lists) {
          const found = advice === null ? fallbackAdvice(list) : advice.get(list);
          if (found) context.report({ node: list.node, messageId: found.messageId, data: { list: list.name, union: found.union, source: found.source ?? "" } });
        }
      },
    };
  },
});
