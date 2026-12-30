import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..", "..");
const tscBin = path.join(frontendRoot, "node_modules", "typescript", "bin", "tsc");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "ckpa-fe-unit-"));

function assertOfflineFontAndCspPrefetchGuards() {
  const layoutSource = fs.readFileSync(
    path.join(frontendRoot, "src", "app", "layout.tsx"),
    "utf8"
  );
  assert.doesNotMatch(
    layoutSource,
    /next\/font\/google/,
    "layout.tsx must not import next/font/google (breaks offline/air-gapped Docker builds)"
  );
  assert.match(
    layoutSource,
    /from\s+["']next\/font\/local["']/,
    "layout.tsx must import localFont from next/font/local for offline self-hosted typography"
  );
  assert.match(
    layoutSource,
    /variable:\s*["']--font-be-vietnam-pro["']/,
    "layout.tsx must bind --font-be-vietnam-pro via next/font/local"
  );
  assert.match(
    layoutSource,
    /variable:\s*["']--font-jetbrains-mono["']/,
    "layout.tsx must bind --font-jetbrains-mono via next/font/local"
  );

  const globalsCssSource = fs.readFileSync(
    path.join(frontendRoot, "src", "app", "globals.css"),
    "utf8"
  );
  assert.doesNotMatch(
    globalsCssSource,
    /Figtree/i,
    "globals.css must not reference Figtree (use self-hosted --font-be-vietnam-pro)"
  );

  const middlewareSource = fs.readFileSync(
    path.join(frontendRoot, "src", "middleware.ts"),
    "utf8"
  );
  assert.match(
    middlewareSource,
    /source:\s*"\/\(\(\?!api\(\?:\/\|\$\)\|_next\/static\|_next\/image\|favicon\.ico\|icon\.svg\)\.\*\)"/,
    "middleware.ts must keep the static-asset exclusion matcher intact"
  );
  assert.doesNotMatch(
    middlewareSource,
    /next-router-prefetch/,
    "middleware.ts must not exclude next-router-prefetch from CSP middleware matching"
  );
  assert.doesNotMatch(
    middlewareSource,
    /["']prefetch["']/,
    "middleware.ts must not exclude purpose: prefetch from CSP middleware matching"
  );
  assert.doesNotMatch(
    middlewareSource,
    /\bmissing\s*:/,
    "middleware.ts config.matcher must not define a missing header bypass block"
  );
}

try {
  assertOfflineFontAndCspPrefetchGuards();
  console.log("ok - M-04 offline font build & CSP prefetch matcher guards");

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
      path.join(frontendRoot, "src", "lib", "latestLoader.ts"),
      path.join(frontendRoot, "src", "hooks", "useEffortTimer.ts"),
      path.join(frontendRoot, "src", "middleware.ts"),
    ],
    {
      cwd: frontendRoot,
      stdio: "inherit",
    }
  );
  if (compile.status !== 0) {
    process.exit(compile.status ?? 1);
  }

  const nodeModulesPath = path.join(frontendRoot, "node_modules");
  const nodePath = process.env.NODE_PATH
    ? `${nodeModulesPath}${path.delimiter}${process.env.NODE_PATH}`
    : nodeModulesPath;

  const middlewareCheck = spawnSync(
    process.execPath,
    [
      "-e",
      [
        'const assert = require("node:assert/strict");',
        'const path = require("node:path");',
        'const { buildConnectSrc, config } = require(path.join(process.env.CKPA_UNIT_DIST, "middleware.js"));',
        'assert.equal(buildConnectSrc(undefined, true), "connect-src \'self\'");',
        'assert.equal(buildConnectSrc("", true), "connect-src \'self\'");',
        'assert.equal(buildConnectSrc("https://api.songnhat.vn/v1", true), "connect-src \'self\' https://api.songnhat.vn");',
        'assert.equal(buildConnectSrc("not-a-url", true), "connect-src \'self\'");',
        'assert.equal(buildConnectSrc(undefined, false), "connect-src \'self\' http://127.0.0.1:8000 http://localhost:8000");',
        'assert.equal(buildConnectSrc("", false), "connect-src \'self\'");',
        'assert.equal(buildConnectSrc("https://api.songnhat.vn/v1", false), "connect-src \'self\' https://api.songnhat.vn");',
        'assert.equal(Array.isArray(config.matcher), true);',
        'assert.equal(config.matcher.length, 1);',
        'assert.equal("missing" in config.matcher[0], false);',
        'console.log("ok - middleware buildConnectSrc fail-closed prod & CSP matcher runtime checks");',
      ].join("\n"),
    ],
    {
      cwd: frontendRoot,
      env: { ...process.env, CKPA_UNIT_DIST: tmpDir, NODE_PATH: nodePath },
      stdio: "inherit",
    }
  );
  if (middlewareCheck.status !== 0) {
    process.exit(middlewareCheck.status ?? 1);
  }

  const run = spawnSync(
    process.execPath,
    ["--test", path.join(__dirname, "format-and-api.test.mjs")],
    {
      cwd: frontendRoot,
      env: { ...process.env, CKPA_UNIT_DIST: tmpDir, NODE_PATH: nodePath },
      stdio: "inherit",
    }
  );
  process.exit(run.status ?? 1);
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
