/**
 * @fileoverview require-analytics-position-context — a list position needs the page it is relative to.
 *
 * A `position`, `index` or `rank` property is only comparable across events when the page or
 * offset it counts from is also sent; otherwise position 3 on page 1 and on page 9 collapse
 * into one bucket.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { analyticsProps, compileAnalyticsCallees, DEFAULT_ANALYTICS_CALLEES, namedProps } from "./_analytics-props.js";

const NAME = "require-analytics-position-context";
const POSITION_KEY = /(?:^|_)(?:position|index|rank)$|[a-z](?:Position|Index|Rank)$/u;
const PAGE_CONTEXT_KEYS: ReadonlySet<string> = new Set(["page", "pagenumber", "pagenum", "pageindex", "currentpage", "offset", "pageoffset", "isfirstpage", "firstpage"]);

type Options = readonly [{ callees?: string }];

export default defineRule({
  meta: {
    defaultOptions: [{ callees: DEFAULT_ANALYTICS_CALLEES }],
    type: "problem",
    docs: { description: "Require a page, offset or first-page property beside an analytics position.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        callees: {
          description: "Regular expression matched against the callee name of an analytics call (a function name, or the property of a member call).",
          type: "string",
          minLength: 1,
        },
      },
    }],
    messages: {
      requirePageContext: "`{{key}}` is only comparable when the page it counts from is sent too. Add a page, offset or is_first_page property to this event.",
    },
  },
  createOnce(context) {
    let callees = compileAnalyticsCallees(undefined);

    return {
      before() {
        const [options] = context.options as unknown as Options;
        callees = compileAnalyticsCallees(options.callees);
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, context.sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        const props = analyticsProps(node, callees);
        if (props === null || props.properties.some((property) => property.type === "SpreadElement")) return;
        const entries = namedProps(props);
        if (entries.some(({ key }) => PAGE_CONTEXT_KEYS.has(key.replaceAll("_", "").toLowerCase()))) return;
        for (const { property, key } of entries) {
          if (POSITION_KEY.test(key)) context.report({ node: property, messageId: "requirePageContext", data: { key } });
        }
      },
    };
  },
});
