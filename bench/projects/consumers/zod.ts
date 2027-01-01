import { z } from "zod";

const params = z.object({
  name: z.string(),
  tags: z.array(z.string()).optional(),
  size: z.string().transform(value => value.length),
});

type Input = z.input<typeof params>;
type Output = z.output<typeof params>;
const valid: Input = { name: "one", size: "lots" };
const parsed: Output = params.parse(valid);
const size: number = parsed.size;
const invalidInput: Input = { name: "two", size: 2 }; // TS2322
const invalidOutput: Output = { name: "two", size: "lots" }; // TS2322
const wrongTag: Input = { ...valid, tags: [123] }; // TS2322

const action = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("save"), id: z.number() }),
  z.object({ kind: z.literal("reset") }),
]);
function narrow(value: z.infer<typeof action>) {
  if (value.kind === "save") return value.id.toFixed();
  return value.id; // TS2339
}

// Both getters refer to the other schema before its output has settled.
const left = z.object({
  name: z.string(),
  get right() { return right; },
}).readonly().meta({ id: "left" }).optional();
const right = z.object({
  name: z.string(),
  get left() { return left; },
}).readonly().meta({ id: "right" });

type Leaf = z.output<typeof left>;
type Branch = z.output<typeof right>;
function readBranch(branch: Branch) {
  const name: string = branch.left!.right.name;
  const wrong: number = branch.left!.right.name; // TS2322
  const second: number = branch.left!.right.left!.right.name; // TS2322
  branch.left!.right.left!.right.name = "x"; // TS2540
}

type ExpectedLeaf = Readonly<{ name: string; right: ExpectedBranch }> | undefined;
type ExpectedBranch = Readonly<{ name: string; left?: ExpectedLeaf }>;
type Equal<L, R> = (<T>() => T extends (L & T) | T ? true : false) extends
  <T>() => T extends (R & T) | T ? true : false ? true : false;
const sameLeaf: true = null! as Equal<Leaf, ExpectedLeaf>;
const sameBranch: true = null! as Equal<Branch, ExpectedBranch>;
