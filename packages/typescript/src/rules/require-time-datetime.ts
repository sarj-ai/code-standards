/**
 * @fileoverview require-time-datetime — Require a machine-readable dateTime attribute on <time> elements when their text is not a valid HTML datetime value.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSpread, intrinsicTag, staticText } from "../utils/jsx-accessibility.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "require-time-datetime";
const PREFILTER_RE = /<(?:(?:motion|m)\.)?time\b/u;

const VALID_YEAR_RE = /^0*[1-9]\d{3,}$/u;
const VALID_MONTH_RE = /^0*[1-9]\d{3,}-(?:0[1-9]|1[0-2])$/u;
const VALID_DATE_RE = /^0*[1-9]\d{3,}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])$/u;
const VALID_YEARLESS_DATE_RE = /^(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])$/u;
const VALID_TIME_RE = /^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{1,3})?)?$/u;
const VALID_DATETIME_RE =
  /^0*[1-9]\d{3,}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])[T ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{1,3})?)?(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?$/u;
const VALID_TZ_OFFSET_RE = /^(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)$/u;
const VALID_WEEK_RE = /^0*[1-9]\d{3,}-W(?:0[1-9]|[1-4]\d|5[0-3])$/u;
const VALID_DURATION_RE =
  /^P(?=\d|T\d)(?:\d+W|(?:\d+Y)?(?:\d+M)?(?:\d+D)?(?:T(?:\d+H)?(?:\d+M)?(?:\d+(?:\.\d+)?S)?)?)$/u;

const HTML_DATETIME_PATTERNS: readonly RegExp[] = [
  VALID_YEAR_RE,
  VALID_MONTH_RE,
  VALID_DATE_RE,
  VALID_YEARLESS_DATE_RE,
  VALID_TIME_RE,
  VALID_DATETIME_RE,
  VALID_TZ_OFFSET_RE,
  VALID_WEEK_RE,
  VALID_DURATION_RE,
];

type DateTimeAttrStatus = "present" | "empty" | "missing";

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Require a machine-readable dateTime attribute on <time> elements when their text is not a valid HTML datetime value.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      missingDateTime:
        "`<time>` without `dateTime` must contain a valid HTML machine-readable date, time, or duration string; add `dateTime={...}` (for example an ISO 8601 string) for human-readable or dynamic text.",
      emptyDateTime:
        "`<time>` has an empty `dateTime` attribute; provide a valid machine-readable date, time, or duration value (for example an ISO 8601 string).",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if (
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, text) ||
          !PREFILTER_RE.test(text)
        ) {
          return false;
        }
        return undefined;
      },
      JSXElement(node: ESTree.JSXElement): void {
        const opening = node.openingElement;
        if (
          intrinsicTag(opening) !== "time" ||
          hasSpread(node) ||
          hasAttribute(opening, "dangerouslySetInnerHTML")
        ) {
          return;
        }

        const status = dateTimeAttrStatus(opening);
        switch (status) {
          case "present":
            return;
          case "empty":
            context.report({ node: opening, messageId: "emptyDateTime" });
            return;
          case "missing": {
            const content = staticChildrenText(node.children);
            if (content !== null && isValidHtmlDateTime(content)) return;
            context.report({ node: opening, messageId: "missingDateTime" });
            return;
          }
          default:
            status satisfies never;
            return;
        }
      },
    };
  },
});

function hasAttribute(opening: ESTree.JSXOpeningElement, name: string): boolean {
  return opening.attributes.some(
    (attr) =>
      attr.type === "JSXAttribute" &&
      attr.name.type === "JSXIdentifier" &&
      attr.name.name === name,
  );
}

function dateTimeAttrStatus(opening: ESTree.JSXOpeningElement): DateTimeAttrStatus {
  const attribute = opening.attributes.findLast(
    (entry) =>
      entry.type === "JSXAttribute" &&
      entry.name.type === "JSXIdentifier" &&
      (entry.name.name === "dateTime" || entry.name.name === "datetime"),
  );
  if (attribute?.type !== "JSXAttribute") return "missing";
  if (attribute.value == null) return "empty";
  const text = staticText(attribute.value);
  if (text === null) return "present";
  return text.trim() === "" ? "empty" : "present";
}

function staticChildrenText(children: readonly ESTree.JSXChild[]): string | null {
  const parts: string[] = [];
  for (const child of children) {
    if (child.type === "JSXText") {
      parts.push(child.value);
      continue;
    }
    if (child.type === "JSXExpressionContainer") {
      const value = staticText(child.expression);
      if (value === null) return null;
      parts.push(value);
      continue;
    }
    return null;
  }
  return parts.join("").trim();
}

function isValidHtmlDateTime(value: string): boolean {
  return value !== "" && HTML_DATETIME_PATTERNS.some((pattern) => pattern.test(value));
}
