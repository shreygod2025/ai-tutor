import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { GetObjectCommand, HeadObjectCommand, PutObjectCommand, DeleteObjectCommand, DeleteObjectsCommand, ListObjectsV2Command, S3Client } from "@aws-sdk/client-s3";
import type { StoragePort, StoredObject, StoredObjectHead } from "./StoragePort";
import { metadataKey } from "./assetKey";
import { storageEnv } from "./storageConfig";

type Metadata = { contentType: string; byteLength: number };

/** The longest file name a filesystem takes; a longer key is stored under its hash. */
const FS_NAME_MAX = 255;

function safeFsPath(root: string, key: string): string {
  const encoded = Buffer.from(key, "utf8").toString("base64url");
  const name =
    encoded.length > FS_NAME_MAX ? createHash("sha256").update(key).digest("hex") : encoded;
  return path.join(root, name);
}

class FsStorage implements StoragePort {
  readonly driver = "fs";
  constructor(private readonly root: string) {}
  async put(key: string, bytes: Uint8Array, contentType: string) {
    await fs.mkdir(this.root, { recursive: true });
    await fs.writeFile(safeFsPath(this.root, key), bytes);
    await fs.writeFile(safeFsPath(this.root, metadataKey(key)), JSON.stringify({ contentType, byteLength: bytes.length }));
  }
  async get(key: string): Promise<StoredObject | null> {
    try {
      const [bytes, raw] = await Promise.all([
        fs.readFile(safeFsPath(this.root, key)),
        fs.readFile(safeFsPath(this.root, metadataKey(key)), "utf8"),
      ]);
      const meta = JSON.parse(raw) as Metadata;
      return { key, bytes, contentType: meta.contentType };
    } catch (error: any) {
      if (error?.code === "ENOENT") return null;
      throw error;
    }
  }
  async head(key: string): Promise<StoredObjectHead | null> {
    const value = await this.get(key);
    return value ? { key, contentType: value.contentType, byteLength: value.bytes.length } : null;
  }
  async delete(key: string) {
    await Promise.allSettled([
      fs.unlink(safeFsPath(this.root, key)),
      fs.unlink(safeFsPath(this.root, metadataKey(key))),
    ]);
  }
  async deletePrefix(prefix: string) {
    let names: string[];
    try {
      names = await fs.readdir(this.root);
    } catch (error: any) {
      if (error?.code === "ENOENT") return 0;
      throw error;
    }
    // A file is named by its key; a key too long for a file name is stored under its hash
    // and is never a session upload.
    const matching = names.filter((name) =>
      Buffer.from(name, "base64url").toString("utf8").startsWith(prefix),
    );
    await Promise.all(matching.map((name) => fs.unlink(path.join(this.root, name))));
    return matching.length;
  }
}

class S3Storage implements StoragePort {
  readonly driver = "s3";
  private readonly client: S3Client;
  constructor(private readonly bucket: string, config: ReturnType<typeof storageEnv>) {
    this.client = new S3Client({
      region: config.STORAGE_REGION,
      endpoint: config.STORAGE_ENDPOINT,
      forcePathStyle: config.STORAGE_FORCE_PATH_STYLE,
      credentials: config.STORAGE_ACCESS_KEY_ID && config.STORAGE_SECRET_ACCESS_KEY ? {
        accessKeyId: config.STORAGE_ACCESS_KEY_ID,
        secretAccessKey: config.STORAGE_SECRET_ACCESS_KEY,
      } : undefined,
    });
  }
  async put(key: string, bytes: Uint8Array, contentType: string) {
    await this.client.send(new PutObjectCommand({ Bucket: this.bucket, Key: key, Body: bytes, ContentType: contentType }));
  }
  async get(key: string): Promise<StoredObject | null> {
    try {
      const out = await this.client.send(new GetObjectCommand({ Bucket: this.bucket, Key: key }));
      if (!out.Body) return null;
      return { key, bytes: await out.Body.transformToByteArray(), contentType: out.ContentType ?? "application/octet-stream" };
    } catch (error: any) {
      if (error?.name === "NoSuchKey" || error?.$metadata?.httpStatusCode === 404) return null;
      throw error;
    }
  }
  async head(key: string): Promise<StoredObjectHead | null> {
    try {
      const out = await this.client.send(new HeadObjectCommand({ Bucket: this.bucket, Key: key }));
      return { key, contentType: out.ContentType ?? "application/octet-stream", byteLength: out.ContentLength ?? 0 };
    } catch (error: any) {
      if (error?.$metadata?.httpStatusCode === 404) return null;
      throw error;
    }
  }
  async delete(key: string) {
    await this.client.send(new DeleteObjectCommand({ Bucket: this.bucket, Key: key }));
  }
  async deletePrefix(prefix: string) {
    let deleted = 0;
    let token: string | undefined;
    do {
      const page = await this.client.send(
        new ListObjectsV2Command({ Bucket: this.bucket, Prefix: prefix, ContinuationToken: token }),
      );
      const keys = (page.Contents ?? []).flatMap((object) => (object.Key ? [{ Key: object.Key }] : []));
      if (keys.length) {
        const result = await this.client.send(
          new DeleteObjectsCommand({ Bucket: this.bucket, Delete: { Objects: keys, Quiet: true } }),
        );
        if (result.Errors?.length) throw new Error("object store refused a delete");
        deleted += keys.length;
      }
      token = page.IsTruncated ? page.NextContinuationToken : undefined;
    } while (token);
    return deleted;
  }
}

let cached: StoragePort | undefined;
export function getStorage(): StoragePort {
  if (cached) return cached;
  const config = storageEnv();
  cached = config.STORAGE_DRIVER === "s3"
    ? new S3Storage(config.STORAGE_BUCKET, config)
    : new FsStorage(config.UPLOAD_FS_ROOT);
  return cached;
}

export function resetStorageForTests(): void { cached = undefined; }
