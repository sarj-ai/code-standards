// vitest: shared-module-graph
import rule from "../../src/rules/prefer-logical-tailwind-utilities.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester({ lang: "tsx" });

RULE_TESTER.run("prefer-logical-tailwind-utilities", rule, {
  valid: [
    '<div className="constructor toString __proto__ hasOwnProperty" />',
    '<div className="ms-2 pe-4 text-start border-e rounded-ss-lg scroll-ms-2 scroll-pe-4" />',
    '<div className="left-(--coordinate) right-0" />',
    '<div title="ml-2" />',
    "<div className={classes} />",
    '<div className="rtl:ml-2 ltr:mr-4" />',
    '<div className="bg-[url(https://example.com/ml-2)]" />',
    'const btn = cva("ms-2 pe-4", { variants: { align: { start: "text-start" } }, defaultVariants: { align: "start" } });',
    'const cls = cn("ps-3", active && "me-2", { "border-s": bordered });',
    { code: '<div className="ml-2" />', options: [{ enabled: false }] },
    {
      code: '<div className="ml-2" />',
      options: [{ allowUtilities: ["ml-2"] }],
    },
    {
      code: '<div className="ml-2" />',
      filename: "/repo/src/generated/layout.tsx",
    },
    '<div className="ml-2" {...props} />',
    '<div className="ml-2" className="ms-2" />',
    '<div className="[margin-inline-start:1rem] [text-align:start]" />',
    ...[
      "left-1/2 -translate-x-1/2",
      "left-1/2 -translate-1/2",
      "left-[50%] translate-x-[-50%]",
      "right-1/2 translate-x-1/2",
      "sm:left-1/2 sm:-translate-x-1/2",
    ].map((classes) => ({
      name: `keeps an element centered in both directions: ${classes}`,
      code: `<div className="fixed ${classes}" />`,
      options: [{ checkInsets: true }],
    })),
    ...[
      "data-[side=left]:-right-1 data-[side=right]:-left-1!",
      "group-data-[side=left]:border-r",
      "[[data-side=left][data-collapsible=offcanvas]_&]:-right-2",
      "data-[side=left]:-right-4 after:left-full",
      "left-(--highlight-left)",
      "right-[var(--right)]",
      "left-0 translate-x-(--active-tab-left)",
      "sm:left-0 sm:translate-x-[var(--active-tab-left)]",
    ].map((classes) => ({
      name: `keeps an inset tied to a physical side or measurement: ${classes}`,
      code: `<div className="absolute ${classes}" />`,
      options: [{ checkInsets: true }],
    })),
    ...[
      'cn(side === "left" && ["left-0 border-r", size])',
      'cn(side === "left" ? "left-0" : "right-0")',
    ].map((classes) => ({
      name: `keeps the classes of a physical side prop: ${classes}`,
      code: `<div className={${classes}} />`,
      options: [{ checkInsets: true }],
    })),
    'const Cell = (props) => <td className="text-left" {...props} />;',
    'const Cell = ({ title, ...props }) => <td className="text-left" {...props} />;',
    'const Cell = ({ className, ...props }) => <td className="text-left" {...other} />;',
  ],
  invalid: [
    {
      name: "reports a class name that a rest spread without className cannot override",
      code: 'function Cell({ className, ...props }) { return <td className={cn("text-left", className)} {...props} />; }',
      errors: [
        {
          messageId: "physicalUtility",
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output:
                'function Cell({ className, ...props }) { return <td className={cn("text-start", className)} {...props} />; }',
            },
          ],
        },
      ],
    },
    {
      name: "reports a class name chosen by something other than a side",
      code: '<div className={cn(align === "left" && "text-left")} />',
      errors: [
        {
          messageId: "physicalUtility",
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: '<div className={cn(align === "left" && "text-start")} />',
            },
          ],
        },
      ],
    },
    ...[
      ["data-[side=left]:-right-4 ml-2", "data-[side=left]:-right-4 ms-2"],
      ["data-[side=top]:left-1", "data-[side=top]:start-1"],
      ["left-(--at)", "start-(--at)"],
      ["left-(--gap-right)", "start-(--gap-right)"],
      ["left-0 translate-x-(--offset)", "start-0 translate-x-(--offset)"],
      ["right-0 translate-x-(--tab-left)", "end-0 translate-x-(--tab-left)"],
      ["left-0 sm:translate-x-(--tab-left)", "start-0 sm:translate-x-(--tab-left)"],
      [
        "left-0 translate-x-(--tab-left) rtl:translate-x-0",
        "start-0 translate-x-(--tab-left) rtl:translate-x-0",
      ],
      ["left-1/2 translate-x-1/2", "start-1/2 translate-x-1/2"],
      ["right-1/2 -translate-x-1/2", "end-1/2 -translate-x-1/2"],
      ["left-1/2 sm:-translate-x-1/2", "start-1/2 sm:-translate-x-1/2"],
      ["left-1/3 -translate-x-1/2", "start-1/3 -translate-x-1/2"],
      [
        "left-1/2 -translate-x-1/2 rtl:translate-x-1/2",
        "start-1/2 -translate-x-1/2 rtl:translate-x-1/2",
      ],
      ["ml-2 left-1/2 -translate-x-1/2", "ms-2 left-1/2 -translate-x-1/2"],
    ].map(([classes, logical]) => ({
      name: `reports a physical utility without a physical reason: ${classes}`,
      code: `<div className="${classes}" />`,
      options: [{ checkInsets: true }],
      errors: [
        {
          messageId: "physicalUtility" as const,
          suggestions: [
            { messageId: "replaceWithLogical" as const, output: `<div className="${logical}" />` },
          ],
        },
      ],
    })),
    {
      code: '<div className="[margin-left:1rem] [text-align:right]" />',
      errors: [
        {
          messageId: "physicalUtility",
          data: {
            utility: "[margin-left:1rem] [text-align:right]",
            replacement: "[margin-inline-start:1rem] [text-align:end]",
          },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: '<div className="[margin-inline-start:1rem] [text-align:end]" />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className="ml-2" />',
      errors: [
        {
          messageId: "physicalUtility",
          data: { utility: "ml-2", replacement: "ms-2" },
          suggestions: [{ messageId: "replaceWithLogical", output: '<div className="ms-2" />' }],
        },
      ],
    },
    {
      code: '<div className="hover:!mr-2" />',
      errors: [
        {
          messageId: "physicalUtility",
          data: { utility: "hover:!mr-2", replacement: "hover:!me-2" },
          suggestions: [{ messageId: "replaceWithLogical", output: '<div className="hover:!me-2" />' }],
        },
      ],
    },
    {
      code: '<div className="md:-ml-2!" />',
      errors: [
        {
          messageId: "physicalUtility",
          data: { utility: "md:-ml-2!", replacement: "md:-ms-2!" },
          suggestions: [{ messageId: "replaceWithLogical", output: '<div className="md:-ms-2!" />' }],
        },
      ],
    },
    {
      code: '<div className="[&:hover]:border-l-2" />',
      errors: [
        {
          messageId: "physicalUtility",
          data: {
            utility: "[&:hover]:border-l-2",
            replacement: "[&:hover]:border-s-2",
          },
          suggestions: [{ messageId: "replaceWithLogical", output: '<div className="[&:hover]:border-s-2" />' }],
        },
      ],
    },
    {
      code: '<div className="rounded-tl-lg text-right" />',
      errors: [
        {
          messageId: "physicalUtility",
          data: {
            utility: "rounded-tl-lg text-right",
            replacement: "rounded-ss-lg text-end",
          },
          suggestions: [{ messageId: "replaceWithLogical", output: '<div className="rounded-ss-lg text-end" />' }],
        },
      ],
    },
    {
      code: '<div className="scroll-ml-4 scroll-pr-2" />',
      errors: [
        {
          messageId: "physicalUtility",
          data: {
            utility: "scroll-ml-4 scroll-pr-2",
            replacement: "scroll-ms-4 scroll-pe-2",
          },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: '<div className="scroll-ms-4 scroll-pe-2" />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className={cn("pl-4", active && "text-right")} />',
      errors: [
        {
          messageId: "physicalUtility",
          data: { utility: "pl-4", replacement: "ps-4" },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: '<div className={cn("ps-4", active && "text-right")} />',
            },
          ],
        },
        {
          messageId: "physicalUtility",
          data: { utility: "text-right", replacement: "text-end" },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: '<div className={cn("pl-4", active && "text-end")} />',
            },
          ],
        },
      ],
    },
    {
      code: 'const cls = clsx({ "mr-2": active });',
      errors: [
        {
          messageId: "physicalUtility",
          data: { utility: "mr-2", replacement: "me-2" },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: 'const cls = clsx({ "me-2": active });',
            },
          ],
        },
      ],
    },
    {
      code: 'const card = cva("pl-3", { variants: { tone: { muted: "border-r-2" } } });',
      errors: [
        {
          messageId: "physicalUtility",
          data: { utility: "pl-3", replacement: "ps-3" },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: 'const card = cva("ps-3", { variants: { tone: { muted: "border-r-2" } } });',
            },
          ],
        },
        {
          messageId: "physicalUtility",
          data: { utility: "border-r-2", replacement: "border-e-2" },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: 'const card = cva("pl-3", { variants: { tone: { muted: "border-e-2" } } });',
            },
          ],
        },
      ],
    },
    {
      code: 'const panel = tv({ base: "right-2", slots: { body: "rounded-br-md" } });',
      options: [{ checkInsets: true }],
      errors: [
        {
          messageId: "physicalUtility",
          data: { utility: "right-2", replacement: "end-2" },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: 'const panel = tv({ base: "end-2", slots: { body: "rounded-br-md" } });',
            },
          ],
        },
        {
          messageId: "physicalUtility",
          data: { utility: "rounded-br-md", replacement: "rounded-ee-md" },
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: 'const panel = tv({ base: "right-2", slots: { body: "rounded-ee-md" } });',
            },
          ],
        },
      ],
    },
    {
      code: '<div className="left-0" />',
      options: [{ checkInsets: true }],
      errors: [
        {
          messageId: "physicalUtility",
          suggestions: [{ messageId: "replaceWithLogical", output: '<div className="start-0" />' }],
        },
      ],
    },
    {
      code: '<div {...props} className={"pl-2"} />',
      errors: [
        {
          messageId: "physicalUtility",
          suggestions: [
            { messageId: "replaceWithLogical", output: '<div {...props} className={"ps-2"} />' },
          ],
        },
      ],
    },
    {
      code: "<div className={`mr-2`} />",
      errors: [
        {
          messageId: "physicalUtility",
          suggestions: [
            { messageId: "replaceWithLogical", output: "<div className={`me-2`} />" },
          ],
        },
      ],
    },
    {
      name: "preserves whitespace, duplicate utilities, and explicit allow entries",
      code: '<div className=" ml-2  ml-2 text-right\tpr-4 " />',
      options: [{ allowUtilities: ["text-right"] }],
      errors: [
        {
          messageId: "physicalUtility",
          suggestions: [
            {
              messageId: "replaceWithLogical",
              output: '<div className=" ms-2  ms-2 text-right\tpe-4 " />',
            },
          ],
        },
      ],
    },
    {
      name: "preserves JSX entity spellings without guessing raw offsets",
      code: '<div className="ml-2&#32;mr-4" />',
      errors: [{ messageId: "physicalUtility", suggestions: [] }],
    },
    {
      name: "preserves JavaScript escape spellings without guessing raw offsets",
      code: '<div className={"ml-2\\tpr-4"} />',
      errors: [{ messageId: "physicalUtility", suggestions: [] }],
    },
  ],
});
