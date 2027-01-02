// vitest: shared-module-graph
import rule from "../../src/rules/prefer-logical-tailwind-utilities.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester({ lang: "tsx" });

function physicalUtility(utility: string, replacement: string, output: string) {
  return {
    messageId: "physicalUtility",
    data: { utility, replacement },
    suggestions: [{ messageId: "replaceWithLogical", output }],
  };
}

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
    {
      name: "keeps a centered left-1/2 when -translate-x-1/2 sits in a sibling cn argument",
      code: '<div className={cn("absolute top-0 left-1/2", active && "-translate-x-1/2 z-10")} />',
      options: [{ checkInsets: true }],
    },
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
      '<div className="left-1/2" style={{ transform: `translateX(-50%) scale(${scale})` }} />',
      '<div className={cn("sm:left-[50%]", size)} style={{ transform: "translate(-50%, -50%)" }} />',
      '<div className="left-1/2" style={{ transform: "translate3d( -50%, 0, 0)" }} />',
      '<div className="left-1/2" style={{ translate: "-50% 0" }} />',
      '<div className="right-1/2" style={{ transform: "translateX(50%)" }} />',
      '<div className="right-1/2" style={{ translate: "50%" }} />',
      '<div className="sm:left-1/2 sm:[transform:translateX(-50%)_scale(2)]" />',
      '<div className="left-1/2 [translate:-50%_0]" />',
    ].map((code) => ({
      name: `keeps a half offset that a transform centers: ${code}`,
      code,
      options: [{ checkInsets: true }],
    })),
    ...[
      "left-(--dock-x)",
      "-right-[var(--dock-x)]",
      "sm:left-[--dock-x]!",
      "left-0 right-0",
      "-left-2 -right-2",
      "sm:left-0! sm:right-0!",
      "ml-auto mr-auto scroll-pl-2 scroll-pr-2",
      "border-l border-r",
      "rounded-l-md rounded-r-md rounded-tl-lg rounded-tr-lg",
      "pr-title pr pl-kb-1 pr-px-row scroll-ml-title",
    ].map((classes) => ({
      name: `keeps a coordinate, a symmetric pair, and an application class: ${classes}`,
      code: `<div className="${classes}" />`,
      options: [{ checkInsets: true }],
    })),
    ...[
      'isAr ? "text-right pl-2" : "text-start"',
      'ar ? "text-right" : ""',
      'isArabic ? "text-right" : ""',
      'props.isRTL ? "right-0" : "start-0"',
      '!isRTL ? "text-start" : "text-right"',
      'isAr && "text-right"',
      '!isAr || "text-right"',
      '(open && isAr) ? "text-right" : ""',
      '(isAr && open) ? "text-right" : ""',
      '(open || !isAr) ? "" : "text-right"',
      'isAr ? (open ? "right-0" : "right-4") : ""',
      'lang === "ar" ? "text-right" : "text-start"',
      'i18n.language !== "ar-SA" ? "text-start" : "text-right"',
      'activeLang == "AR" ? "text-right" : ""',
      'dir === "rtl" ? "text-right" : ""',
    ].map((value) => ({
      name: `keeps a class chosen for right-to-left: ${value}`,
      code: `<div className={cn("flex", ${value})} />`,
      options: [{ checkInsets: true }],
    })),
    ...[
      '<div className="ml-2 text-left" dir="ltr" />',
      '<div dir={"rtl"}><p><b className={cn("right-0")} /></p></div>',
      '<ul dir="ltr">{rows.map((row) => <li className="left-0">{row}</li>)}</ul>',
      '<div dir={dir}><p dir="ltr"><b className="left-0" /></p></div>',
      '<p className="truncate text-right" dir="auto" />',
      '<p className={cn("!text-left")} dir="auto" />',
    ].map((code) => ({
      name: `keeps physical placement under a fixed or automatic direction: ${code}`,
      code,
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
      ['isAr ? "text-right" : "text-left"', "text-left", "text-start"],
      ['!isAr ? "text-left" : "text-right"', "text-left", "text-start"],
      ['lang === "ar" ? "text-right" : "text-left"', "text-left", "text-start"],
      ['isEn ? "text-left" : "text-right"', "text-left", "text-start"],
      ['en ? "text-left px-2" : "text-right px-2"', "text-left", "text-start"],
      ['english ? "text-left px-2" : "px-2 text-right"', "text-left", "text-start"],
      ['!isEn ? "sm:-right-2 border-l" : "border-r sm:-left-2"', "border-r sm:-left-2", "border-e sm:-start-2"],
      ['lang === "en" ? "float-left" : "float-right"', "float-left", "float-start"],
      ['locale !== "en-US" ? "clear-right" : "clear-left"', "clear-left", "clear-start"],
      ['(open || isEn) ? "text-left" : "text-right"', "text-left", "text-start"],
      ['isEn ? "" : "text-right"', "text-right", "text-end"],
      ['isEn ? "text-start" : "text-right"', "text-right", "text-end"],
      ['isEn ? size : "text-right"', "text-right", "text-end"],
      ['isEn ? size : (open ? "text-right" : "")', "text-right", "text-end"],
      ['dir === "ltr" ? "" : "text-right"', "text-right", "text-end"],
      ['dir !== "ltr" ? "text-right" : ""', "text-right", "text-end"],
      ['isAr || "text-left"', "text-left", "text-start"],
      ['(open || isAr) ? "text-right" : ""', "text-right", "text-end"],
      ['(open && isAr) ? "" : "text-right"', "text-right", "text-end"],
      ['tab === "ar" ? "text-right" : ""', "text-right", "text-end"],
      ['lang === "en" ? "" : "text-right"', "text-right", "text-end"],
      ['lang === value ? "text-right" : ""', "text-right", "text-end"],
      ['-isAr ? "" : "text-right"', "text-right", "text-end"],
      ['isArchived ? "text-right" : ""', "text-right", "text-end"],
      ['line.length ? "text-right" : ""', "text-right", "text-end"],
    ].map(([value, physical, logical]) => ({
      name: `reports the branch that is not proven right-to-left: ${value}`,
      code: `<div className={${value}} />`,
      options: [{ checkInsets: true }],
      errors: [
        {
          messageId: "physicalUtility" as const,
          data: { utility: physical, replacement: logical },
          suggestions: [
            {
              messageId: "replaceWithLogical" as const,
              output: `<div className={${value?.replace(physical ?? "", logical ?? "")}} />`,
            },
          ],
        },
      ],
    })),
    ...[
      ["isEn", "pl-2 mt-1", "pr-2 mt-2"],
      ["isEn", "pl-2", "pr-3"],
      ["isEn", "pl-2", "sm:pr-2"],
      ['dir === "ltr"', "pl-2", "pr-2"],
      ['lang > "en"', "pr-2", "pl-2"],
      ['lang === "fr"', "pl-2", "pr-2"],
      ['lang === "xen"', "pl-2", "pr-2"],
      ["isEnabled", "pl-2", "pr-2"],
      ["-isEn", "pr-2", "pl-2"],
    ].map(([test = "", first = "", second = ""]) => {
      const code = `<div className={${test} ? "${first}" : "${second}"} />`;
      return {
        name: `reports both branches without a proven direction: ${code}`,
        code,
        errors: [first, second].map((classes) => {
          const physical = classes.split(" ")[0] ?? "";
          const logical = physical.replace("pl-", "ps-").replace("pr-", "pe-");
          return physicalUtility(physical, logical, code.replace(`"${classes}"`, `"${classes.replace(physical, logical)}"`));
        }),
      };
    }),
    ...[
      ['<div className="left-1/2" style={{ transform: "translateX(50%)" }} />', "left-1/2", "start-1/2"],
      ['<div className="right-1/2" style={{ transform: "translateX(-50%)" }} />', "right-1/2", "end-1/2"],
      ['<div className="left-1/2" style={{ transform: "translateY(-50%)" }} />', "left-1/2", "start-1/2"],
      ['<div className="left-1/2" title="translateX(-50%)" />', "left-1/2", "start-1/2"],
      ['<div style={{ transform: "translateX(-50%)" }}><p className="left-1/2" /></div>', "left-1/2", "start-1/2"],
      ['<div className="left-1/3" style={{ transform: "translateX(-50%)" }} />', "left-1/3", "start-1/3"],
      ['<div className={active ? "left-1/2" : "-translate-x-1/2"} />', "left-1/2", "start-1/2"],
      ['<div className={(active && "left-1/2") || "-translate-x-1/2"} />', "left-1/2", "start-1/2"],
    ].map(([code = "", physical = "", logical = ""]) => ({
      name: `reports an inset that no transform centers: ${code}`,
      code,
      options: [{ checkInsets: true }],
      errors: [physicalUtility(physical, logical, code.replace(physical, logical))],
    })),
    {
      name: "reports conflicting alignment, which is not a symmetric pair",
      code: '<div className="text-left text-right" />',
      errors: [physicalUtility("text-left text-right", "text-start text-end", '<div className="text-start text-end" />')],
    },
    {
      name: "reports both branches of a condition about something else",
      code: '<div className={isUser ? "rounded-tr-sm" : "rounded-tl-sm"} />',
      errors: [
        physicalUtility("rounded-tr-sm", "rounded-se-sm", '<div className={isUser ? "rounded-se-sm" : "rounded-tl-sm"} />'),
        physicalUtility("rounded-tl-sm", "rounded-ss-sm", '<div className={isUser ? "rounded-tr-sm" : "rounded-ss-sm"} />'),
      ],
    },
    ...[
      ['<div dir="ltr"><p dir={dir}><b className="ml-2" /></p></div>', "ml-2", "ms-2"],
      ['<div dir="ltr"><p dir="auto"><b className="ml-2" /></p></div>', "ml-2", "ms-2"],
      ['<div dir="auto"><b className="text-left" /></div>', "text-left", "text-start"],
      ['<div dir="auto" className="ml-2" />', "ml-2", "ms-2"],
      ['<div><i dir="ltr" /><b className="ml-2" /></div>', "ml-2", "ms-2"],
    ].map(([code = "", physical = "", logical = ""]) => ({
      name: `reports a physical utility whose direction can change: ${code}`,
      code,
      errors: [physicalUtility(physical, logical, code.replace(physical, logical))],
    })),
    {
      name: "keeps reporting an interpolated spacing value",
      code: "<div className={`pl-${gap}`} />",
      errors: [{ messageId: "physicalUtility", data: { utility: "pl-", replacement: "ps-" }, suggestions: [] }],
    },
    ...[
      ["data-[side=left]:-right-4 ml-2", "data-[side=left]:-right-4 ms-2"],
      ["data-[side=top]:left-1", "data-[side=top]:start-1"],
      ["left-[calc(var(--at)+1px)]", "start-[calc(var(--at)+1px)]"],
      ["pl-(--gutter) left-0", "ps-(--gutter) start-0"],
      ["ml-auto", "ms-auto"],
      ["-ml-px scroll-ml-[3px] pr-1.5", "-ms-px scroll-ms-[3px] pe-1.5"],
      ["left-0 right-1", "start-0 end-1"],
      ["left-0 sm:right-0", "start-0 sm:end-0"],
      ["rounded-tl-md rounded-br-md", "rounded-ss-md rounded-ee-md"],
      ["rounded-tl-md rounded-tr-md rounded-bl-md", "rounded-tl-md rounded-tr-md rounded-es-md"],
      ["border-l border-r border-l-red-500", "border-l border-r border-s-red-500"],
      ["left-0 translate-x-(--offset)", "start-0 translate-x-(--offset)"],
      ["right-0 translate-x-(--tab-left)", "end-0 translate-x-(--tab-left)"],
      ["left-0 sm:translate-x-(--tab-left)", "start-0 sm:translate-x-(--tab-left)"],
      [
        "left-0 translate-x-(--tab-left) rtl:translate-x-0",
        "start-0 translate-x-(--tab-left) rtl:translate-x-0",
      ],
      ["left-1/2 sm:[transform:translateX(-50%)]", "start-1/2 sm:[transform:translateX(-50%)]"],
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
      errors: [physicalUtility("[margin-left:1rem] [text-align:right]", "[margin-inline-start:1rem] [text-align:end]", '<div className="[margin-inline-start:1rem] [text-align:end]" />')],
    },
    {
      code: '<div className="ml-2" />',
      errors: [physicalUtility("ml-2", "ms-2", '<div className="ms-2" />')],
    },
    {
      code: '<div className="hover:!mr-2" />',
      errors: [physicalUtility("hover:!mr-2", "hover:!me-2", '<div className="hover:!me-2" />')],
    },
    {
      code: '<div className="md:-ml-2!" />',
      errors: [physicalUtility("md:-ml-2!", "md:-ms-2!", '<div className="md:-ms-2!" />')],
    },
    {
      code: '<div className="[&:hover]:border-l-2" />',
      errors: [physicalUtility("[&:hover]:border-l-2", "[&:hover]:border-s-2", '<div className="[&:hover]:border-s-2" />')],
    },
    {
      code: '<div className="rounded-tl-lg text-right" />',
      errors: [physicalUtility("rounded-tl-lg text-right", "rounded-ss-lg text-end", '<div className="rounded-ss-lg text-end" />')],
    },
    {
      code: '<div className="scroll-ml-4 scroll-pr-2" />',
      errors: [physicalUtility("scroll-ml-4 scroll-pr-2", "scroll-ms-4 scroll-pe-2", '<div className="scroll-ms-4 scroll-pe-2" />')],
    },
    {
      code: '<div className={cn("pl-4", active && "text-right")} />',
      errors: [
        physicalUtility("pl-4", "ps-4", '<div className={cn("ps-4", active && "text-right")} />'),
        physicalUtility("text-right", "text-end", '<div className={cn("pl-4", active && "text-end")} />'),
      ],
    },
    {
      code: 'const cls = clsx({ "mr-2": active });',
      errors: [physicalUtility("mr-2", "me-2", 'const cls = clsx({ "me-2": active });')],
    },
    {
      code: 'const card = cva("pl-3", { variants: { tone: { muted: "border-r-2" } } });',
      errors: [
        physicalUtility("pl-3", "ps-3", 'const card = cva("ps-3", { variants: { tone: { muted: "border-r-2" } } });'),
        physicalUtility("border-r-2", "border-e-2", 'const card = cva("pl-3", { variants: { tone: { muted: "border-e-2" } } });'),
      ],
    },
    {
      code: 'const panel = tv({ base: "right-2", slots: { body: "rounded-br-md" } });',
      options: [{ checkInsets: true }],
      errors: [
        physicalUtility("right-2", "end-2", 'const panel = tv({ base: "end-2", slots: { body: "rounded-br-md" } });'),
        physicalUtility("rounded-br-md", "rounded-ee-md", 'const panel = tv({ base: "right-2", slots: { body: "rounded-ee-md" } });'),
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
