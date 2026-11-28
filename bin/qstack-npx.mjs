#!/usr/bin/env node
/**
 * Zero-dependency npx entrypoint for qstack.
 *
 * - Runs `qstack install` by default when invoked with no arguments or install flags
 *   (e.g. `npx @qinscode/qstack` or `npx @qinscode/qstack --dry-run`).
 * - Passes explicit subcommands (e.g. `doctor`, `init`, `reviewers`) directly to `bin/qstack`.
 * - Preserves full native TTY interactivity (`stdio: "inherit"`) and Python isolated mode (`-I`).
 * - When executed from an ephemeral npm `_npx` cache during real `install`, mirrors the lean
 *   runtime to a persistent directory (`~/.local/share/qstack`) so generated PATH shims stay valid.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PKG_ROOT = path.resolve(__dirname, "..");

const PERSIST_ENTRIES = [
  ".claude-plugin",
  ".codex-plugin",
  ".agents",
  "bin",
  "lib",
  "rules",
  "skills",
  "hooks",
  "defaults.json",
  "upstream-skills.json",
  "install.sh",
  "README.md",
  "LICENSE",
];

function readVersion(rootDir) {
  for (const rel of [
    path.join(".claude-plugin", "plugin.json"),
    "package.json",
  ]) {
    try {
      const parsed = JSON.parse(fs.readFileSync(path.join(rootDir, rel), "utf8"));
      if (parsed && typeof parsed.version === "string" && parsed.version.trim()) {
        return parsed.version.trim();
      }
    } catch {
      // try next manifest
    }
  }
  return "unknown";
}

function findPython312() {
  const candidates = [];
  if (process.env.QSTACK_PYTHON) {
    candidates.push(process.env.QSTACK_PYTHON);
  }
  candidates.push("python3", "python");

  let foundOlder = null;
  for (const bin of candidates) {
    const check = spawnSync(
      bin,
      [
        "-c",
        "import sys; print('.'.join(map(str, sys.version_info[:3]))); sys.exit(0 if sys.version_info >= (3, 12) else 42)",
      ],
      { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }
    );
    if (check.error) {
      continue;
    }
    if (check.status === 0) {
      return { ok: true, bin, version: (check.stdout || "").trim() };
    }
    if (check.status === 42) {
      foundOlder = (check.stdout || "").trim() || "older than 3.12";
    }
  }
  return { ok: false, foundOlder };
}

function isEphemeralNpxRoot(dirPath) {
  if (process.env.QSTACK_NPX_PERSIST === "1") {
    return true;
  }
  if (process.env.QSTACK_NPX_PERSIST === "0") {
    return false;
  }
  const normalized = dirPath.replace(/\\/g, "/");
  return (
    normalized.includes("/_npx/") ||
    normalized.includes("/npm-cache/_npx/") ||
    normalized.includes("/.npm/_npx/") ||
    /\/pnpm[^/]*\/dlx\//.test(normalized) ||
    normalized.includes("/bunx-")
  );
}

function resolvePersistDir() {
  if (process.env.QSTACK_INSTALL_DIR && process.env.QSTACK_INSTALL_DIR.trim()) {
    return path.resolve(process.env.QSTACK_INSTALL_DIR.trim());
  }
  const xdg = process.env.XDG_DATA_HOME && process.env.XDG_DATA_HOME.trim()
    ? process.env.XDG_DATA_HOME.trim()
    : path.join(os.homedir(), ".local", "share");
  return path.join(xdg, "qstack");
}

function copyEntryFiltered(src, dst) {
  fs.cpSync(src, dst, {
    recursive: true,
    force: true,
    filter: (item) => {
      const base = path.basename(item);
      return base !== "__pycache__" && !base.endsWith(".pyc") && base !== ".DS_Store";
    },
  });
}

function persistRuntimeFromNpx(pkgRoot) {
  const targetDir = resolvePersistDir();
  if (path.resolve(targetDir) === path.resolve(pkgRoot)) {
    return pkgRoot;
  }
  // Never overwrite an existing developer git checkout.
  if (fs.existsSync(path.join(targetDir, ".git"))) {
    return fs.existsSync(path.join(targetDir, "bin", "qstack")) ? targetDir : pkgRoot;
  }

  fs.mkdirSync(path.dirname(targetDir), { recursive: true });
  const stageDir = fs.mkdtempSync(path.join(path.dirname(targetDir), ".qstack-stage-"));
  try {
    for (const entry of PERSIST_ENTRIES) {
      const src = path.join(pkgRoot, entry);
      if (fs.existsSync(src)) {
        copyEntryFiltered(src, path.join(stageDir, entry));
      }
    }
    const qstackBin = path.join(stageDir, "bin", "qstack");
    if (fs.existsSync(qstackBin)) {
      fs.chmodSync(qstackBin, 0o755);
    }
    const backupDir = `${targetDir}.bak-${process.pid}`;
    const hadTarget = fs.existsSync(targetDir);
    if (hadTarget) {
      fs.rmSync(backupDir, { recursive: true, force: true });
      fs.renameSync(targetDir, backupDir);
    }
    try {
      fs.renameSync(stageDir, targetDir);
      if (hadTarget) {
        fs.rmSync(backupDir, { recursive: true, force: true });
      }
    } catch (err) {
      if (hadTarget && fs.existsSync(backupDir) && !fs.existsSync(targetDir)) {
        fs.renameSync(backupDir, targetDir);
      }
      throw err;
    }
    return targetDir;
  } catch {
    fs.rmSync(stageDir, { recursive: true, force: true });
    return pkgRoot;
  }
}

function resolveForwardArgs(rawArgs) {
  if (rawArgs.length === 0) {
    return ["install"];
  }
  const first = rawArgs[0];
  if (first === "-h" || first === "--help" || first === "help") {
    return rawArgs;
  }
  // Leading flags (e.g. `npx @qinscode/qstack --dry-run --yes`) target `install`.
  if (first.startsWith("-")) {
    return ["install", ...rawArgs];
  }
  return rawArgs;
}

function main() {
  const rawArgs = process.argv.slice(2);
  if (rawArgs.length === 1 && (rawArgs[0] === "-v" || rawArgs[0] === "--version")) {
    process.stdout.write(`qstack v${readVersion(PKG_ROOT)}\n`);
    process.exit(0);
  }

  const py = findPython312();
  if (!py.ok) {
    const detail = py.foundOlder
      ? `Python 3.12+ is required (found ${py.foundOlder}).`
      : "python3 (3.12+) was not found on PATH.";
    process.stderr.write(
      `qstack: ${detail}\n` +
      "Install Python 3.12+ (e.g. `brew install python@3.12`) and re-run.\n"
    );
    process.exit(1);
  }

  const forwardArgs = resolveForwardArgs(rawArgs);
  const isInstall = forwardArgs[0] === "install";
  const isDryRunOrHelp = forwardArgs.includes("--dry-run") || forwardArgs.includes("--help") || forwardArgs.includes("-h");

  let runtimeRoot = PKG_ROOT;
  if (isInstall && !isDryRunOrHelp && isEphemeralNpxRoot(PKG_ROOT)) {
    runtimeRoot = persistRuntimeFromNpx(PKG_ROOT);
  }

  const targetCli = path.join(runtimeRoot, "bin", "qstack");
  if (!fs.existsSync(targetCli)) {
    process.stderr.write(`qstack: missing CLI entrypoint at ${targetCli}\n`);
    process.exit(1);
  }

  const result = spawnSync(py.bin, ["-I", targetCli, ...forwardArgs], {
    stdio: "inherit",
    env: process.env,
  });

  if (result.error) {
    process.stderr.write(`qstack: failed to launch ${py.bin}: ${result.error.message}\n`);
    process.exit(1);
  }
  if (typeof result.status === "number") {
    process.exit(result.status);
  }
  process.exit(result.signal ? 130 : 1);
}

main();
