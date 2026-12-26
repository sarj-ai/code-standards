import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-filler-toast.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/app/variables.tsx";
const SONNER = "import { toast } from \"sonner\";\n";
const sonner = (code: string): string => `${SONNER}${code}`;

const accepted = (name: string, code: string, path = filename) => ({ name, filename: path, code: sonner(code) });
const status = (name: string, code: string, output: string | null) => ({
  name,
  filename,
  code: sonner(code),
  errors: [{
    messageId: "statusOnlyTitle",
    suggestions: output === null ? [] : [{ messageId: "useDescription", output: sonner(output) }],
  }],
});
const filler = (name: string, code: string, verb: string, output: string | null) => ({
  name,
  filename,
  code: sonner(code),
  errors: [{
    messageId: "successfully",
    data: { verb },
    suggestions: output === null ? [] : [{ messageId: "dropSuccessfully", output: sonner(output) }],
  }],
});

ruleTester().run("no-filler-toast", rule, {
  valid: [
    accepted("a title that names the fact", "toast(\"Variable deleted\");"),
    accepted("a status word inside a fact", "toast.error(\"Error log could not be saved\");"),
    accepted("a title from a variable", "toast(title, { description: \"Variable deleted\" });"),
    accepted("a branch that names the fact", "toast(ok ? \"Variable deleted\" : \"Failed\");"),
    accepted("a branch that is not a text", "toast(ok ? \"Success\" : reason);"),
    accepted("a verb that leaves the outcome open", "toast(\"The import completed successfully\");"),
    accepted("a check that can fail", "toast(\"Connection tested successfully\");"),
    accepted("a verb from a variable", "toast(`Successfully ${action}ed`);"),
    accepted("an adverb in a contrast", "toast(\"Saved successfully, but not published\");"),
    accepted("an adverb in a condition", "toast(\"Shown once the file is uploaded successfully\");"),
    accepted("an adverb without a verb", "toast(\"Successfully\");"),
    accepted("a property of another name", "export const COPY = { tooltip: \"Sessions created successfully\" };"),
    accepted("a destructured property", "export const f = ({ success = \"Saved successfully\" }) => success;"),
    accepted("a dismissal", "toast.dismiss(\"error\");"),
    accepted("a call without arguments", "toast();"),
    accepted("spread arguments", "toast(...parts);"),
    accepted("a test file", "toast(\"Success\");", "src/app/variables.test.tsx"),
    { name: "a local function named toast", filename, code: "const toast = (text) => text; toast(\"Success\");" },
    { name: "a toast of another module", filename, code: "import { toast } from \"./bread\"; toast(\"Success\");" },
  ],
  invalid: [
    status("a description that holds the fact", "toast(\"Success\", { description: \"Variable deleted\" });", "toast(\"Variable deleted\");"),
    status("a method call with punctuation", "toast.error(\"Error!\", { description: \"The variable is in use\" });", "toast.error(\"The variable is in use\");"),
    status("other options stay", "toast(\"Success\", { id, description: `${name} saved`, duration: 3000 });", "toast(`${name} saved`, { id, duration: 3000 });"),
    status("a shorthand description", "toast(\"Success\", { description });", null),
    status("a failure with an unknown reason", "toast.error(\"Something went wrong\", { description: reason });", null),
    status("a method as description", "toast(\"Success\", { description() { return text; } });", null),
    status("a description that can be missing", "toast(\"Success\", { description: name ? \"Saved\" : undefined });", null),
    status("no description", "toast.success(\"Done\");", null),
    status("spread options", "toast(\"Success\", { ...options });", null),
    status("a comment that would be lost", "toast(\"Success\", { description: \"Saved\" /* from the server */ });", null),
    status("two status words", "toast(ok ? \"Success\" : \"Error\", { description: text });", null),
    {
      name: "react-hot-toast",
      filename,
      code: "import notify from \"react-hot-toast\"; notify.success(\"Success\");",
      errors: [{ messageId: "statusOnlyTitle", suggestions: [] }],
    },
    filler("an adverb at the end", "toast.success(\"User updated successfully.\");", "updated", "toast.success(\"User updated.\");"),
    filler("a verb with a particle", "toast.success(\"Logged out successfully\");", "Logged", "toast.success(\"Logged out\");"),
    filler("an adverb at the start", "toast(\"Template created\", { description: \"Successfully created use case template\" });", "created", "toast(\"Template created\", { description: \"Created use case template\" });"),
    filler("an adverb before the verb", "toast(\"Deleted\", { description: \"The webhook has been successfully removed.\" });", "removed", "toast(\"Deleted\", { description: \"The webhook has been removed.\" });"),
    filler("a template", "toast(`Voice ${name} saved successfully`);", "saved", "toast(`Voice ${name} saved`);"),
    filler("one branch of a choice", "toast(ok ? \"Saved successfully\" : \"Not saved\");", "Saved", "toast(ok ? \"Saved\" : \"Not saved\");"),
    filler("the message of a mutation hook", "export const useSave = () => useToastMutation({ success: \"Role sent successfully\" });", "sent", "export const useSave = () => useToastMutation({ success: \"Role sent\" });"),
    filler("the adverb twice", "toast(\"Saved successfully and sent successfully\");", "Saved", null),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-filler-toast"])).resolves.toBeGreaterThan(0);
});
