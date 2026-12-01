import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { randomBytes } from "node:crypto";
import path from "node:path";
import { pathToFileURL } from "node:url";

const USER_CONFIG = {
  autoloopDir: "/app",
  home: process.env.AGENT_AUTOLOOP_HOME ?? "/data",
  secretsDir: process.env.TRADE_SECRETS_DIR ?? "/run/trade-secrets",
  workerScript: "/bridge/worker.py",
  workerPython: "python3",
  capacity: 1,
  maintenanceCron: "* * * * *",
  listen: "0.0.0.0:3350",
  publicUrl: "http://127.0.0.1:19350",
};

function argumentsOf(argv) {
  const settings = { ...USER_CONFIG };
  const names = {
    "autoloop-dir": "autoloopDir", home: "home", "secrets-dir": "secretsDir", "worker-script": "workerScript",
    "worker-python": "workerPython", capacity: "capacity", "maintenance-cron": "maintenanceCron",
    listen: "listen", "public-url": "publicUrl",
  };
  for (let index = 0; index < argv.length; index += 2) {
    const field = names[argv[index]?.replace(/^--/, "")];
    const value = argv[index + 1];
    if (!field || value === undefined) throw new Error("Unknown bootstrap argument");
    settings[field] = field === "capacity" ? Number(value) : value;
  }
  if (!Number.isInteger(settings.capacity) || settings.capacity < 1) throw new Error("Invalid worker capacity");
  return settings;
}

function privateFile(filename, value) {
  const temporary = filename + ".tmp";
  writeFileSync(temporary, value, { mode: 0o600 });
  chmodSync(temporary, 0o600);
  renameSync(temporary, filename);
  chmodSync(filename, 0o600);
}

function secret(filename) {
  if (!existsSync(filename)) privateFile(filename, randomBytes(32).toString("base64url") + "\n");
  const value = readFileSync(filename, "utf8").trim();
  if (!/^[A-Za-z0-9_-]{43}$/.test(value)) throw new Error("Invalid service key file");
  chmodSync(filename, 0o600);
  return value;
}

async function bootstrap(settings) {
  process.env.AGENT_AUTOLOOP_HOME = path.resolve(settings.home);
  const home = process.env.AGENT_AUTOLOOP_HOME;
  const secretsDir = path.resolve(settings.secretsDir);
  for (const directory of [home, secretsDir]) {
    mkdirSync(directory, { recursive: true, mode: 0o700 });
    chmodSync(directory, 0o700);
  }
  for (const name of ["api", "internal", "operator"]) secret(path.join(secretsDir, name + ".key"));
  const configFile = path.join(home, "config.json");
  const rulesFile = path.join(home, "rules.json");
  if (!existsSync(rulesFile)) {
    const command = (rule) => [settings.workerPython, settings.workerScript, "--rule", rule];
    const rules = {
      timezone: "Asia/Shanghai",
      askFirst: [],
      sources: { trade: { name: "Trade business events" } },
      agents: {
        "trade-business": { name: "Trade business", worker: "trade-worker", use: "command", command: command("trade-events"), timeout: 5 },
        "trade-tick": { name: "Trade maintenance", worker: "trade-worker", use: "command", command: command("trade-maintenance"), timeout: 5 },
      },
      channels: {},
      rules: [
        { name: "trade-events", when: { source: "trade", types: ["trade.*"] }, to: "trade-business", cwd: path.resolve(settings.autoloopDir),
          group: "trade-processing", tell: "needed", emits: { source: "trade", types: ["trade.*"] } },
        { name: "trade-maintenance", when: { cron: settings.maintenanceCron }, to: "trade-tick", cwd: path.resolve(settings.autoloopDir),
          group: "trade-processing", tell: "needed", emits: { source: "trade", types: ["trade.*"] } },
      ],
    };
    privateFile(rulesFile, JSON.stringify(rules, null, 2) + "\n");
  }
  const rulesModule = await import(pathToFileURL(path.join(settings.autoloopDir, "protocol/rules.ts")).href);
  rulesModule.parseRules(readFileSync(rulesFile, "utf8"), Date.now(), "Asia/Shanghai");
  const runtime = await import(pathToFileURL(path.join(settings.autoloopDir, "host/runtime.ts")).href);
  try {
    if (!existsSync(configFile)) {
      const source = runtime.addKey("source", "trade");
      const owner = runtime.addKey("owner", "trade-operator");
      const config = {
        url: "http://127.0.0.1:" + settings.listen.split(":").at(-1),
        hub: { listen: settings.listen, publicUrl: settings.publicUrl },
        worker: { name: "trade-worker", key: runtime.addKey("worker", "trade-worker"), capacity: settings.capacity },
        source: { name: "trade", key: source }, owner,
      };
      privateFile(path.join(secretsDir, "source.key"), source + "\n");
      privateFile(path.join(secretsDir, "owner.key"), owner + "\n");
      privateFile(configFile, JSON.stringify(config, null, 2) + "\n");
    }
    const config = JSON.parse(readFileSync(configFile, "utf8"));
    if (config.source?.key !== secret(path.join(secretsDir, "source.key")) ||
        config.owner !== secret(path.join(secretsDir, "owner.key"))) throw new Error("Hub and service key files disagree");
    if (!runtime.whose("source", config.source.key) || !runtime.whose("owner", config.owner) ||
        !runtime.whose("worker", config.worker?.key)) throw new Error("Hub credential registration is incomplete");
    chmodSync(configFile, 0o600);
    chmodSync(path.join(home, "master.key"), 0o600);
    console.log("Trade automation bootstrap ready; credentials remain in private key files.");
  } finally {
    runtime.db.close();
  }
}

bootstrap(argumentsOf(process.argv.slice(2))).catch(() => {
  console.error("Trade automation bootstrap failed; inspect private configuration and key-file consistency.");
  process.exitCode = 1;
});
