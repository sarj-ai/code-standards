import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-error-boundary-reset.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "error-boundary-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, manifest: string): string {
  const directory = join(TEMP, name);
  mkdirSync(directory);
  writeFileSync(join(directory, "package.json"), manifest);
  return directory;
}

const NEXT_APP = project("next-app", '{ "dependencies": { "next": "16.5.3" } }');
const OTHER_APP = project("other-app", '{ "dependencies": { "react": "19.2.0" } }');
const ERROR_PAGE = join(NEXT_APP, "src/app/orders/error.tsx");
const RESET = "export default function Failed({ reset }) { return <button onClick={reset} />; }";

const silent = (name: string, code: string, filename = ERROR_PAGE) => ({ name, code, filename });
const stuck = (name: string, code: string, filename = ERROR_PAGE) => ({ name, code, filename, errors: [{ messageId: "resetOnly" }] });

ruleTester().run("no-error-boundary-reset", rule, {
  valid: [
    silent("retry", "export default function Failed({ retry }) { return <button onClick={retry} />; }"),
    silent(
      "handler with a nested function of several steps",
      "export default function Failed({ reset }) { return <button onClick={() => startTransition(() => { router.refresh(); reset(); })} />; }",
    ),
    silent(
      "handler of several steps around a transition",
      "export default function Failed({ reset }) { return <button onClick={() => { router.refresh(); startTransition(() => reset()); }} />; }",
    ),
    silent("reset after another step", "export default function Failed({ reset }) { return <button onClick={() => { location.reload(); reset(); }} />; }"),
    silent("reset handed to a component that may refresh", "export default function Failed({ reset }) { return <Failure reset={reset} />; }"),
    silent("reset of something else", "export default function Failed({ retry }) { const { reset } = useForm(); return <button onClick={reset} />; }"),
    silent("shadowed reset", "export default function Failed({ reset }) { return items.map(({ reset }) => <button onClick={reset} />); }"),
    silent("component that is not the default export", `function Panel({ reset }) { return <button onClick={reset} />; } export default function Failed() { return <Panel />; }`),
    silent("page without props", "export default function Failed() { return <p>Failed</p>; }"),
    silent("other member of the props", "export default function Failed(props) { return <button onClick={props.retry} />; }"),
    silent("page that offers retry and reset", "export default function Failed({ reset, retry }) { return <><button onClick={retry} /><button onClick={reset} /></>; }"),
    silent("page that reads retry and reset from its props", "export default function Failed(props) { return <><button onClick={props.retry} /><button onClick={props.reset} /></>; }"),
    silent("wrapped component", "export default withReport(({ reset }) => <button onClick={reset} />);"),
    silent("app without Next.js", RESET, join(OTHER_APP, "src/app/orders/error.tsx")),
    silent("component with another file name", RESET, join(NEXT_APP, "src/app/orders/load-error.tsx")),
    silent("error file outside the app folder", RESET, join(NEXT_APP, "src/components/error.tsx")),
    silent("private folder", RESET, join(NEXT_APP, "src/app/_parts/error.tsx")),
  ],
  invalid: [
    stuck("reset as the click handler", RESET),
    stuck("global error page", RESET, join(NEXT_APP, "app/global-error.jsx")),
    stuck("route group and dynamic folder", RESET, join(NEXT_APP, "app/(shop)/[id]/error.jsx")),
    stuck("renamed prop", "export default function Failed({ reset: again }) { return <button onClick={again} />; }"),
    stuck("props kept together", "export default function Failed(props) { return <Failure onRetry={props.reset} />; }"),
    stuck("arrow that calls reset", "export default function Failed({ reset }) { return <button onClick={() => reset()} />; }"),
    stuck("arrow that discards the result", "export default function Failed({ reset }) { return <button onClick={() => void reset()} />; }"),
    stuck("handler block that only calls reset", "export default function Failed({ reset }) { return <button onClick={() => { reset(); }} />; }"),
    stuck("default value", "export default function Failed({ reset = noop }) { return <button onClick={reset} />; }"),
    stuck("optional call", "export default function Failed({ reset }) { return <button onClick={() => reset?.()} />; }"),
    stuck("optional member", "export default function Failed(props) { return <button onClick={props?.reset} />; }"),
    stuck("typed props", "export default function Failed({ reset }: { readonly error: Error; readonly reset: () => void }) { return <button onClick={reset} />; }"),
    stuck("exported by name", "const Failed = ({ reset }) => <button onClick={reset} />; export default Failed;"),
    stuck("declared before the export", "function Failed({ reset }) { return <button onClick={reset} />; } export default Failed;"),
  ],
});
