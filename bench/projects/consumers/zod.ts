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
