// Private helper of node_adapter.py. One serial writer and one fresh ledger per run.
"use strict";
const fs = require("node:fs");

function handle(file, message) {
  const rows = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : [];
  const { operation, policy, key, attempt } = message;
  if (operation === "count") return rows.filter(row => row.key === key).length;
  if (operation !== "commit" || !["keyed", "append"].includes(policy)) {
    throw new Error("unsupported operation");
  }
  if (policy === "append" || !rows.some(row => row.key === key)) {
    rows.push({ key, attempt });
    fs.writeFileSync(file + ".next", JSON.stringify(rows), { flag: "wx" });
    fs.renameSync(file + ".next", file);
  }
  return null;
}

try {
  const file = process.argv[2];
  if (!file) throw new Error("expected the temporary ledger path from node_adapter.py");
  const request = JSON.parse(fs.readFileSync(0, "utf8"));
  process.stdout.write(JSON.stringify(handle(file, request)) + "\n");
} catch (error) {
  process.stderr.write("synthetic ledger: " + error.message + "\n");
  process.exitCode = 2;
}
