import { createHash } from "node:crypto";
const digest = text => createHash("sha256").update(text).digest("hex");
/**
 * Checksums a migration may be recorded under. The schema is the SQL, not its comments:
 * a comment-only edit (a doc path moving) must never block a deploy, so the canonical
 * checksum covers the statements alone. Line-ending variants of the raw file are accepted
 * too, because Git may check out CRLF on Windows. `PRIOR` lists the raw checksums a
 * database recorded before comments were ignored, for files whose comments changed since.
 */
const PRIOR = {
  // 0001 as production applied it, before its doc citations moved (commit 1d7ddfb).
  "0001_session_records.sql": ["9914eb7b30590ae02af667b5b151681728d2fc057dff01b77b16d0b7d05b7e15"],
};
export function migrationChecksums(sql, name = "") {
  const normalized = sql.replace(/\r\n/g, "\n");
  const statements = normalized.split("\n").filter(line => !line.trim().startsWith("--")).join("\n");
  return {
    canonical: digest(statements),
    compatible: new Set([
      digest(statements),
      digest(sql),
      digest(normalized),
      digest(normalized.replace(/\n/g, "\r\n")),
      ...(PRIOR[name] ?? []),
    ]),
  };
}
