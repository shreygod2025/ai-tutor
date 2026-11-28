import { describe, expect, it } from "vitest";
import { lessonMediaMime } from "@/lib/media/mediaMime";
import { assetResponse } from "@/lib/media/assetResponse";

const wav = Buffer.from("RIFF\x10\0\0\0WAVEfmt \x10\0\0\0", "binary");
const image = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

describe("lesson media types", () => {
  it("distinguishes an image from a listening container by its signature, never its name", () => {
    expect(lessonMediaMime(image)).toBe("image/png");
    expect(lessonMediaMime(wav)).toBe("audio/wav");
    expect(lessonMediaMime(Buffer.from("OggS\0\0\0\0"))).toBe("audio/ogg");
    expect(lessonMediaMime(Buffer.from("ID3\x04\0\0\0\0\0\0", "binary"))).toBe("audio/mpeg");
    expect(lessonMediaMime(Buffer.from("\0\0\0\x18ftypM4A \0\0\0\0", "binary"))).toBe("audio/mp4");
    expect(lessonMediaMime(Buffer.from("not audio"))).toBeNull();
    expect(lessonMediaMime(Buffer.from("<script>oops</script>"))).toBeNull();
  });
});

describe("private listening seek", () => {
  const object = { bytes: Buffer.from("0123456789"), contentType: "audio/wav" };
  it.each([["bytes=2-4", "234", "bytes 2-4/10"], ["bytes=-3", "789", "bytes 7-9/10"], ["bytes=7-", "789", "bytes 7-9/10"]])("serves %s", async (range, body, contentRange) => {
    const response = assetResponse(new Request("https://tutor.test", { headers: { range } }), object);
    expect(response.status).toBe(206);
    expect(response.headers.get("content-range")).toBe(contentRange);
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(await response.text()).toBe(body);
  });
  it.each(["bytes=90-", "bytes=4-2", "bytes=-0", "bytes=0-1,4-5", "nonsense"])("rejects invalid range %s", range => {
    expect(assetResponse(new Request("https://tutor.test", { headers: { range } }), object).status).toBe(416);
  });
});
