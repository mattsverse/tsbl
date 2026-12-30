import { type } from "arktype";

const params = type({
  name: "string",
  "tags?": "string[]",
  size: type("string").pipe(value => value.length),
});

type Input = typeof params.inferIn;
type Output = typeof params.infer;
const valid: Input = { name: "one", size: "lots" };
const parsed: Output = params.assert(valid);
const size: number = parsed.size;
const invalidInput: Input = { name: "two", size: 2 }; // TS2322
const invalidOutput: Output = { name: "two", size: "lots" }; // TS2322
const wrongTag: Input = { ...valid, tags: [123] }; // TS2322

const role = type("'owner' | 'guest'");
const owner: typeof role.infer = "owner";
const missing: typeof role.infer = "other"; // TS2322
