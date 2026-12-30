import * as v from "valibot";

const params = v.object({
  name: v.string(),
  tags: v.optional(v.array(v.string())),
  size: v.pipe(v.string(), v.transform(value => value.length)),
});

type Input = v.InferInput<typeof params>;
type Output = v.InferOutput<typeof params>;
const valid: Input = { name: "one", size: "lots" };
const parsed: Output = v.parse(params, valid);
const size: number = parsed.size;
const invalidInput: Input = { name: "two", size: 2 }; // TS2322
const invalidOutput: Output = { name: "two", size: "lots" }; // TS2322
const wrongTag: Input = { ...valid, tags: [123] }; // TS2322

const keys = v.keyof(params);
const key: v.InferOutput<typeof keys> = "size";
const missing: v.InferOutput<typeof keys> = "unknown"; // TS2322
