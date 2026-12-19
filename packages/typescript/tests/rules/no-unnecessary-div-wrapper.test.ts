// vitest: shared-module-graph
import { NO_UNNECESSARY_DIV_WRAPPER_DOCUMENTATION as DOCS } from "../../src/docs/no-unnecessary-div-wrapper.js";
import rule from "../../src/rules/no-unnecessary-div-wrapper.js";
import { ruleTester } from "./_tester.js";

const [styledOrDirect, bareDivWrapper] = DOCS.examples;

ruleTester().run("no-unnecessary-div-wrapper", rule, {
  valid: [
    { filename: "src/panel.tsx", code: styledOrDirect.files[0].source },
    { filename: "src/panel.tsx", code: "const el = <div className='p-4'><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div style={{ '--gap': '8px' }}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div className={cls}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div {...props}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div key={id}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div ref={boxRef}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div role='region'><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div><Header /><Body /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div>Hello</div>;" },
    { filename: "src/panel.tsx", code: "const el = <div>{content}</div>;" },
    { filename: "src/panel.tsx", code: "const el = <div />;" },
    { filename: "src/panel.test.tsx", code: bareDivWrapper.files[0].source },
  ],
  invalid: [
    {
      filename: "src/panel.tsx",
      code: bareDivWrapper.files[0].source,
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = (\n  <div>\n    <Card title='Overview' />\n  </div>\n);",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className=''><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className='   '><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className={``} style={{}}><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className={undefined}><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className={cn('', undefined, false)} style={null}><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
  ],
});
