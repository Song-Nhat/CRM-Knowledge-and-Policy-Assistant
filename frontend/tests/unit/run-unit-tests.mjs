import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..", "..");
const tscBin = path.join(frontendRoot, "node_modules", "typescript", "bin", "tsc");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "ckpa-fe-unit-"));

try {
  const compile = spawnSync(
    process.execPath,
    [
      tscBin,
      "--module",
      "commonjs",
      "--moduleResolution",
      "node",
      "--target",
      "es2022",
      "--jsx",
      "react-jsx",
      "--esModuleInterop",
      "--skipLibCheck",
      "--outDir",
      tmpDir,
      path.join(frontendRoot, "src", "types", "answer.ts"),
      path.join(frontendRoot, "src", "lib", "format.ts"),
      path.join(frontendRoot, "src", "lib", "api.ts"),
      path.join(frontendRoot, "src", "hooks", "useStaleRevalidation.ts"),
    ],
    {
      cwd: frontendRoot,
      stdio: "inherit",
    }
  );
  if (compile.status !== 0) {
    process.exit(compile.status ?? 1);
  }

  const run = spawnSync(
    process.execPath,
    [
      "--test",
      path.join(__dirname, "format-and-api.test.mjs"),
      path.join(__dirname, "wave0-foundations.test.mjs"),
    ],
    {
      cwd: frontendRoot,
      env: {
        ...process.env,
        CKPA_UNIT_DIST: tmpDir,
        NODE_PATH: path.join(frontendRoot, "node_modules"),
      },
      stdio: "inherit",
    }
  );
  process.exit(run.status ?? 1);
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
