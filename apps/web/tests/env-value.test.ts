/**
 * The repo-root `.env` is read by the web (`lib/env.ts`) and by the worker
 * (python-dotenv). They must agree on a value, or the two sides disagree on a
 * secret, a URL or a driver name: `STORAGE_DRIVER='s3'` once reached storage as
 * `'s3'`, quotes included, and every lesson upload was refused.
 */
import { describe, expect, it } from "vitest";

import { parseEnvValue } from "@/lib/env";

describe("parseEnvValue reads a value the way python-dotenv does", () => {
  it("drops matching quotes", () => {
    expect(parseEnvValue("'s3'")).toBe("s3");
    expect(parseEnvValue('"ws://127.0.0.1:7880"')).toBe("ws://127.0.0.1:7880");
    expect(parseEnvValue("  'spaced'  ")).toBe("spaced");
  });

  it("keeps a lone or mismatched quote, which is part of the value", () => {
    expect(parseEnvValue("'")).toBe("'");
    expect(parseEnvValue("'open")).toBe("'open");
    expect(parseEnvValue("it's")).toBe("it's");
  });

  it("drops a trailing comment from an unquoted value only", () => {
    expect(parseEnvValue("fs # local disk")).toBe("fs");
    expect(parseEnvValue("'a # b'")).toBe("a # b");
    expect(parseEnvValue("value#notacomment")).toBe("value#notacomment");
  });

  it("leaves a plain value alone", () => {
    expect(parseEnvValue("postgres://tutor:tutor@127.0.0.1:5433/tutor")).toBe(
      "postgres://tutor:tutor@127.0.0.1:5433/tutor",
    );
    expect(parseEnvValue("")).toBe("");
  });
});
