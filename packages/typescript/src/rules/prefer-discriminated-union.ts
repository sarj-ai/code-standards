/**
 * @fileoverview prefer-discriminated-union — represent correlated tags and payloads as explicit variants.
 *
 * Require producer evidence before suggesting a more precise state contract.
 */

import type { Fix, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { retainsNamedTypeUses } from "../utils/type-binding.js";
import { hasIdentifierNamed, isUnusedPrivateBinding } from "../utils/unused-private-binding.js";
import { discriminatedUnionAccumulators } from "./_discriminated-union-accumulators.js";
import { projectedBooleanEvidence, projectedBooleanPairs, type ProjectedBooleanPair } from "./_discriminated-union-projections.js";
import { discriminatedUnionReturns, type DiscriminatedReturn } from "./_discriminated-union-returns.js";

import { typeShapesDeclaredUnion } from "./_type-shapes-declared-union.js";

const NAME = "prefer-discriminated-union";

type Producer = ESTree.ArrowFunctionExpression | ESTree.Function;
type ReportFix = (fixer: Fixer) => Fix;

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description:
        "Preserve produced state relationships and give declared record variants a literal tag.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferDeclaredTag: "Give the declared record variants one required property with disjoint literal values.",
      preferProducedVariants:
        "This producer returns tag-specific payloads for `{{tag}}`, but its flat return contract makes them optional. If these variants define the domain, use a discriminated union with each variant's required payload, or give this producer a precise return type separate from the broader contract.",
      preferAccumulatedVariants:
        "This producer collects rows with tag-specific payloads for `{{tag}}`, but its flat element type makes them optional. If these variants define the domain, use a discriminated union with each variant's required payload. Review other uses of a shared element type.",
      preferProducedState:
        "This producer returns a restricted set of literal combinations for `{{fields}}`, while its Boolean fields permit all four. Review a union preserving every returned combination, or a typed disposition if these are domain phases. Other writers and readers of a shared contract require review.",
      preferProjectedState:
        "This producer compares the same immutable primitive snapshot with distinct state values for `{{fields}}`, but its Boolean return contract also permits true/true. Review returning the authoritative state or preserving every produced combination in a union. Keep independent dimensions and unknown states; other writers and readers of a shared contract require review.",
    },
  },
  createOnce(context) {
    const reportedContracts = new Set<Node>();
    const producers: Producer[] = [];
    const returns = new Map<Producer, ESTree.ReturnStatement | null>();

    function rememberProducer(node: Producer): void {
      producers.push(node);
    }

    function checkProducer(node: Producer): void {
      const result = discriminatedUnionReturns(node, context.sourceCode);
      if (result === undefined || reportedContracts.has(result.reportNode)) return;
      reportedContracts.add(result.reportNode);
      const fix = privateVariantReturn(context.sourceCode, context.filename, node, result);
      const relationship = result.relationship;
      context.report({ node: result.reportNode,
        ...(fix !== null && { fix }),
        ...(relationship.kind === "presence"
          ? { messageId: "preferProducedVariants", data: { tag: relationship.tag } }
          : { messageId: "preferProducedState", data: { fields: [relationship.fields.left, relationship.fields.right].join("`, `") } }),
      });
    }

    function checkProjectedProducers(): void {
      const candidates: ProjectedBooleanPair[] = [];
      for (const producer of producers) {
        const returned = returns.get(producer);
        if (!isPresent(returned)) continue;
        candidates.push(...projectedBooleanPairs(producer, returned, context.sourceCode)
          .filter(({ reportNode }) => !reportedContracts.has(reportNode)));
        if (candidates.length > 128) return;
      }
      if (candidates.length === 0) return;
      const evidence = tsrsServices(context)?.run((file) => projectedBooleanEvidence(file, candidates));
      if (!isPresent(evidence)) return;
      candidates.forEach(({ reportNode, left, right }, index) => {
        if (evidence[index] !== true || reportedContracts.has(reportNode)) return;
        reportedContracts.add(reportNode);
        context.report({ node: reportNode, messageId: "preferProjectedState", data: { fields: [left.field, right.field].join("`, `") } });
      });
    }

    return {
      before() {
        reportedContracts.clear();
        producers.length = 0;
        returns.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      TSTypeAliasDeclaration(node) {
        if (typeShapesDeclaredUnion(node, context.sourceCode)) context.report({ node, messageId: "preferDeclaredTag" });
      },
      ArrowFunctionExpression: rememberProducer,
      FunctionDeclaration: rememberProducer,
      FunctionExpression: rememberProducer,
      ReturnStatement(node): void {
        const owner = enclosingFunction(node);
        if (owner !== null) returns.set(owner, returns.has(owner) ? null : node);
      },
      "Program:exit"(): void {
        for (const producer of producers) checkProducer(producer);
        if (hasIdentifierNamed(context.sourceCode, "eval")) return;
        checkProjectedProducers();
        for (const producer of producers) {
          const returned = returns.get(producer);
          if (!isPresent(returned)) continue;
          for (const { reportNode, tag } of discriminatedUnionAccumulators(producer, returned, context.sourceCode)) {
            if (reportedContracts.has(reportNode)) continue;
            reportedContracts.add(reportNode);
            context.report({ node: reportNode, messageId: "preferAccumulatedVariants", data: { tag } });
          }
        }
      },
    };
  },
});


function privateVariantReturn(sourceCode: SourceCode, filename: string, owner: Producer, result: DiscriminatedReturn): ReportFix | null {
  const annotation = owner.returnType?.typeAnnotation;
  if (owner.type !== "FunctionDeclaration" || owner.id === null || !returnsOnlyConditionalObject(owner) || annotation?.type !== "TSTypeLiteral" || result.reportNode !== owner.returnType || result.returned.length > 4 ||
    sourceCode.getCommentsInside(owner).length > 0 || !isUnusedPrivateBinding(sourceCode, owner, owner.id, filename) ||
    !retainsNamedTypeUses(sourceCode, annotation)) return null;
  const variants = result.returned.map((properties) => privateVariantType(properties, result, sourceCode));
  if (variants.some((variant) => variant === null)) return null;
  const text = `${variants.join(" | ")}${sourceCode.getText(annotation).replace(/[^\r\n\u2028\u2029]/gu, "")}`;
  return (fixer) => fixer.replaceText(annotation, text);
}

/** `function f() { return test ? { … } : { … }; }`, sync and non-generic. */
function returnsOnlyConditionalObject(fn: ESTree.Function): boolean {
  if (fn.async || fn.generator || isPresent(fn.typeParameters)) return false;
  const statements = fn.body?.body ?? [];
  const [returned] = statements;
  return statements.length === 1 && returned?.type === "ReturnStatement" &&
    returned.argument?.type === "ConditionalExpression" && bareConditionalObjects(returned.argument);
}

/** Assertions and local aliases can widen expression types; detecting them does not justify narrowing a function annotation. */
function bareConditionalObjects(expression: ESTree.Expression): boolean {
  return expression.type === "ObjectExpression" || (expression.type === "ConditionalExpression" &&
    bareConditionalObjects(expression.consequent) && bareConditionalObjects(expression.alternate));
}

function privateVariantType(properties: ReadonlyMap<string, Node>, result: DiscriminatedReturn, sourceCode: SourceCode): string | null {
  if ([...properties.values()].some((value) => value.type !== "Literal" ||
    (typeof value.value === "object" && value.value !== null) || (typeof value.value === "number" && !Number.isFinite(value.value)))) return null;
  const fields: string[] = [];
  for (const [name, member] of result.members) {
    const value = properties.get(name);
    if (value === undefined && result.relationship.kind === "presence") continue;
    const annotation = member.typeAnnotation?.typeAnnotation;
    if (annotation === undefined) return null;
    const narrow = result.relationship.kind === "presence"
      ? name === result.relationship.tag
      : name === result.relationship.fields.left || name === result.relationship.fields.right;
    let type = sourceCode.getText(annotation);
    if (narrow) {
      if (value === undefined) return null;
      type = sourceCode.getText(value);
    }
    const optional = result.relationship.kind === "boolean-pair" && !narrow && member.optional;
    fields.push(`${member.readonly ? "readonly " : ""}${sourceCode.getText(member.key)}${optional ? "?" : ""}: ${type}`);
  }
  return `{ ${fields.join("; ")} }`;
}
