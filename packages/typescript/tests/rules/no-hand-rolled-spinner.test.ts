// vitest: shared-module-graph
import rule from "../../src/rules/no-hand-rolled-spinner.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester({ lang: "tsx" });

const COMPONENT = "/repo/src/components/loading-state.tsx";

RULE_TESTER.run("no-hand-rolled-spinner", rule, {
  valid: [
    { name: "Spinner can supply its own animation classes", code: '<UI.Spinner className="animate-spin" />', filename: COMPONENT },
    { name: "hover animation is not an unconditional spinner", code: '<Cog className="hover:animate-spin" />', filename: COMPONENT },
    { name: "later spread can replace spinner classes", code: '<div className="animate-spin rounded-full border-2 border-t-transparent" {...props} />', filename: COMPONENT },
    { name: "last className wins", code: '<div className="animate-spin rounded-full border-2 border-t-transparent" className="static" />', filename: COMPONENT },
    { name: "accepts the documented shared spinner", code: '<Spinner className="size-4" />', filename: COMPONENT },
    {
      name: "accepts the design-system spinner (own filename: Oxlint dedupes by code)",
      code: `<Spinner className="size-4" />`,
      filename: "/repo/src/components/loading-state-2.tsx",
    },
    {
      name: "accepts a static bordered circle",
      code: `<span className="size-4 rounded-full border-2 border-t-transparent" />`,
      filename: COMPONENT,
    },
    {
      name: "leaves dynamic classes alone",
      code: `<div className={cn("rounded-full border-2", loading && "animate-spin border-t-transparent")} />`,
      filename: COMPONENT,
    },
    {
      name: "allows the design-system implementation",
      code: `<span className="size-4 animate-spin rounded-full border-2 border-t-transparent" />`,
      filename: "/repo/src/components/ui/spinner.tsx",
    },
    {
      name: "allows spinner examples in tests",
      code: `<span className="size-4 animate-spin rounded-full border-2 border-s-transparent" />`,
      filename: "/repo/src/components/loading-state.test.tsx",
    },
    {
      name: "allows spinner variants in stories",
      code: `<span className="size-4 animate-spin rounded-full border-2 border-e-primary" />`,
      filename: "/repo/src/components/loading-state.stories.tsx",
    },
    {
      name: "allows generated spinner markup",
      code: `<span className="size-4 animate-spin rounded-full border-2 border-x-transparent" />`,
      filename: "/repo/src/generated/loading-state.tsx",
    },
  ],
  invalid: [
    {
      name: "reports spin without combining mutually exclusive border-ring variants",
      code: `<div className="size-4 motion-safe:animate-spin motion-safe:rounded-full motion-safe:border-2 motion-reduce:border-t-transparent" />`,
      filename: COMPONENT,
      errors: [{ messageId: "spinningElement" }],
    },
    {
      name: "reports a spinning icon",
      code: `<Loader2 className="size-4 animate-spin" />`,
      filename: COMPONENT,
      errors: [{ messageId: "spinningElement" }],
    },
    {
      name: "reports a spin without a contrasting edge",
      code: `<div className="size-8 animate-spin rounded-full border-2" />`,
      filename: COMPONENT,
      errors: [{ messageId: "spinningElement" }],
    },
    {
      name: "reports spin despite the lack of a contrasting color",
      code: `<span className="size-4 animate-spin rounded-full border-2 border-t-2" />`,
      filename: COMPONENT,
      errors: [{ messageId: "spinningElement" }],
    },
    {
      name: "reports spin without treating logical and axis widths as colors",
      code: `<span className="size-4 animate-spin rounded-full border-[3px] border-s-[2px] border-x-2" />`,
      filename: COMPONENT,
      errors: [{ messageId: "spinningElement" }],
    },
    {
      name: "reports spin without treating a length variable as a color",
      code: `<span className="size-4 animate-spin rounded-full border-(length:--ring-width) border-e-(length:--edge-width)" />`,
      filename: COMPONENT,
      errors: [{ messageId: "spinningElement" }],
    },

    {
      name: "reports unconditional motion-safe spin in a class compositor on a member component",
      code: '<Icons.Loader className={cn("size-4 motion-safe:animate-spin", className)} />',
      filename: COMPONENT,
      errors: [{ messageId: "spinningElement" }],
    },
    {
      name: "reports a spinner whose animation uses a Tailwind variant",
      code: `<div className="size-4 motion-safe:animate-spin rounded-full border-2 border-t-transparent" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "reports a spinner behind an arbitrary Tailwind variant",
      code: `<div className="size-4 [&[data-loading]]:animate-spin rounded-full border-2 border-t-transparent" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    { name: "later explicit className overrides a spread", code: '<div {...props} className="animate-spin rounded-full border-2 border-t-transparent" />', filename: COMPONENT, errors: [{ messageId: "handRolledSpinner" }] },
    { name: "reports the documented border-ring spinner", code: '<div className="size-4 animate-spin rounded-full border-2 border-t-transparent" />', filename: COMPONENT, errors: [{ messageId: "handRolledSpinner" }] },
    {
      name: "rejects a div border-ring spinner",
      code: `<div className="border-border h-4 w-4 animate-spin rounded-full border-2 border-t-transparent" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects a span border-ring spinner",
      code: `<span className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects a string expression className",
      code: `<div className={"size-4 animate-spin rounded-full border border-l-transparent"} />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects a colored directional edge",
      code: `<div className="size-4 animate-spin rounded-full border-2 border-t-primary" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects a static template-literal className",
      code: "<div className={`size-4 animate-spin rounded-full border-2 border-r-[#fff]`} />",
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects an arbitrary-width spinner with logical start contrast",
      code: `<div className="size-4 animate-spin rounded-full border-[3px] border-s-transparent" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects a logical end contrast",
      code: `<div className="size-4 animate-spin rounded-full border-2 border-e-primary" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects an axis contrast",
      code: `<div className="size-4 animate-spin rounded-full border-2 border-x-transparent" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
    {
      name: "rejects an arbitrary axis color contrast",
      code: `<div className="size-4 animate-spin rounded-full border-2 border-y-[#fff]" />`,
      filename: COMPONENT,
      errors: [{ messageId: "handRolledSpinner" }],
    },
  ],
});
