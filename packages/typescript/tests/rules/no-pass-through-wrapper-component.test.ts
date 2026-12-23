// vitest: shared-module-graph
import { NO_PASS_THROUGH_WRAPPER_COMPONENT_DOCUMENTATION as DOCS } from "../../src/docs/no-pass-through-wrapper-component.js";
import rule from "../../src/rules/no-pass-through-wrapper-component.js";
import { ruleTester } from "./_tester.js";

const [addsDefaults, purePassThrough] = DOCS.examples;

ruleTester().run("no-pass-through-wrapper-component", rule, {
  valid: [
    { filename: "src/user-button.tsx", code: addsDefaults.files[0].source },
    {
      filename: "src/user-button.tsx",
      code: "export function UserButton(props: ButtonProps) { const [open] = useState(false); return <Button {...props} data-open={open} />; }",
    },
    {
      filename: "src/user-button.tsx",
      code: "export const StyledButton = (props: ButtonProps) => <Button className='w-full' {...props} />;",
    },
    {
      filename: "src/user-button.tsx",
      code: "export function TypedList<T>(props: ListProps<T>) { return <List<T> {...props} />; }",
    },
    {
      filename: "src/user-button.tsx",
      code: "export const UserList = (props: ListProps<User>) => <List<User> {...props} />;",
    },
    {
      filename: "src/user-button.tsx",
      code: "export const Wrapper = ({ children, ...rest }: Props) => <Card {...rest}><span>{children}</span></Card>;",
    },
    {
      filename: "src/user-button.tsx",
      code: "export const helper = (props: ButtonProps) => <Button {...props} />;",
    },
    {
      filename: "src/user-button.test.tsx",
      code: purePassThrough.files[0].source,
    },
    {
      filename: "src/components/ui/table.tsx",
      code: 'export function Table(props: ComponentProps<"table">) { return <table {...props} />; }',
    },
    {
      filename: "src/components/design-system/table.tsx",
      code: "export const TableHeader = ({ children, ...rest }: Props) => <thead {...rest}>{children}</thead>;",
    },
  ],
  invalid: [
    {
      filename: "src/user-button.tsx",
      code: purePassThrough.files[0].source,
      errors: [{ messageId: "passThroughComponent" }],
    },
    {
      filename: "src/user-button.tsx",
      code: "export const MyBtn = (p: ButtonProps) => <Button {...p} />;",
      errors: [{ messageId: "passThroughComponent" }],
    },
    {
      filename: "src/user-card.tsx",
      code: "export const UserCard = ({ children, ...rest }: CardProps) => <Card {...rest}>{children}</Card>;",
      errors: [{ messageId: "passThroughComponent" }],
    },
    {
      filename: "src/components/ui/dialog.tsx",
      code: "export function DialogRoot(props: DialogProps) { return <DialogPrimitive.Root {...props} />; }",
      errors: [{ messageId: "passThroughComponent" }],
    },
    {
      filename: "src/components/ui/user-button.tsx",
      code: "export function UserButton(props: ButtonProps) { return <Button {...props} />; }",
      errors: [{ messageId: "passThroughComponent" }],
    },
    {
      filename: "src/reports/table.tsx",
      code: 'export function ReportTable(props: ComponentProps<"table">) { return <table {...props} />; }',
      errors: [{ messageId: "passThroughComponent" }],
    },
    {
      filename: "src/user-dialog.tsx",
      code: "const MyDialog = ({ ...props }: DialogProps) => { return <UI.Dialog {...props} />; };",
      errors: [{ messageId: "passThroughComponent" }],
    },
  ],
});
