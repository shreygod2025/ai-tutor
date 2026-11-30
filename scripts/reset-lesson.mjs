import pg from "pg";

if (!process.env.DATABASE_URL && !process.env.DATABASE_DIRECT_URL) {
  try {
    process.loadEnvFile?.(".env");
  } catch {
    /* fallback */
  }
}

const connectionString = process.env.DATABASE_DIRECT_URL || process.env.DATABASE_URL;
if (!connectionString) {
  console.error("DATABASE_URL is not set");
  process.exit(1);
}

const client = new pg.Client({ connectionString });

try {
  await client.connect();
  const dbInfo = await client.query("SELECT current_database() AS db, current_user AS user");
  console.log(`Connected to database "${dbInfo.rows[0].db}" as user "${dbInfo.rows[0].user}"`);

  // Check if lessons table exists
  const checkTable = await client.query(
    "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'lessons') AS exists"
  );

  if (!checkTable.rows[0].exists) {
    console.log("Table 'lessons' does not exist yet.");
  } else {
    const res = await client.query(
      "UPDATE lessons SET status = 'preparing', failures = 0, error = NULL WHERE status = 'failed'"
    );
    console.log(`Reset ${res.rowCount} failed lesson(s) to 'preparing'`);

    const list = await client.query(
      "SELECT lesson_id, status, error, title FROM lessons ORDER BY created_at DESC LIMIT 10"
    );
    console.log("Lessons in database:", list.rows);
  }
} catch (err) {
  console.error("Database operation failed:", err.message);
} finally {
  await client.end();
}
