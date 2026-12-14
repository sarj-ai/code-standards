import rule from "../../src/rules/inline-single-use-local.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("inline-single-use-local", rule, {
  valid: [
    "function read() {\n  const item = fetchReport();\n  return cached;\n}",
    "function read() {\n  type Report = typeof item;\n  const item = fetchReport();\n  return item;\n}",
    "function read() {\n  const item = register(() => item);\n  return item;\n}",
    "function read() {\n  const item = fetchReport();\n  return (item, cached);\n}",
    "function read() {\n  return fetchReport();\n}",
    "function read() {\n  const item = fetchReport();\n  return { item };\n}",
    "function read() {\n  const item: Precise = fetchReport();\n  return item;\n}",
    "function read() {\n  const item = fetchReport();\n\n  return item;\n}",
    "function read() {\n  const item = fetchReport();\n  // Inspect before returning.\n  return item;\n}",
    "function read() {\n  const item = fetchReport();\n  record(item);\n  return item;\n}",
    "function read() {\n  const item = fetchReport();\n  return () => item;\n}",
    "function read(a, b) {\n  const item = a * b;\n  return item;\n}",
  ],
  invalid: [
    {
      code: "export const list = async (): Promise<Report> => {\n  const item = await fetchReport();\n  return item;\n};",
      output: null,
      errors: [{ messageId: "inline" }],
    },
    {
      code: "export {};\nfunction read() {\n  const item = fetchReport();\n  return item;\n}",
      output: "export {};\nfunction read() {\n\n  return fetchReport();\n}",
      errors: [{ messageId: "inline" }],
    },
    {
      code: "export {};\nasync function read() {\n  const item = await fetchReport();\n  return item;\n}",
      output: "export {};\nasync function read() {\n\n  return await fetchReport();\n}",
      errors: [{ messageId: "inline" }],
    },
    {
      code: "export {};\nfunction read() {\n  const item = fetchReport();\n  return item;\n}\ninspect(read);",
      output: null,
      errors: [{ messageId: "inline" }],
    },
    {
      code: "export {};\nfunction read(): Report {\n  const item = fetchReport();\n  return item;\n}",
      output: null,
      errors: [{ messageId: "inline" }],
    },
  ],
});
