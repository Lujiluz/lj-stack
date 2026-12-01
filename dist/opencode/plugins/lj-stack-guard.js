import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

const warned = new Set();

function warnOnce(msg) {
  if (warned.has(msg)) return;
  warned.add(msg);
  console.error(`lj-stack-guard: ${msg}`);
}

function runtimeHome() {
  if (process.env.LJS_HOME) return process.env.LJS_HOME;
  const data = process.env.XDG_DATA_HOME || join(homedir(), ".local", "share");
  return join(data, "lj-stack", "opencode");
}

async function isMainSession(ctx, sessionID) {
  try {
    const session = await ctx.session.get({ sessionID });
    return !session.parentID;
  } catch (err) {
    warnOnce(`cannot read session ${sessionID}, treating it as a subagent: ${err}`);
    return false;
  }
}

function runGuard(dir, main, paths) {
  const script = join(runtimeHome(), "core", "guard.py");
  if (!existsSync(script)) return { status: 127, stderr: `${script} not found` };
  const args = [script, "check", ...(main ? ["--main-session"] : []), ...paths];
  return spawnSync(process.env.LJS_PYTHON || "python3", args, { cwd: dir, encoding: "utf8", timeout: 10000 });
}

export default {
  id: "lj-stack-guard",
  async setup(ctx) {
    await ctx.permission.hook("evaluate", async (ev) => {
      if (ev.action !== "edit" || !ev.resources || !ev.resources.length) return;
      const dir = ctx.location.directory;
      const main = await isMainSession(ctx, ev.sessionID);
      const r = runGuard(dir, main, ev.resources.map((p) => resolve(dir, p)));
      if (r.status === 2) {
        ev.effect = "deny";
        ev.message = (r.stderr || "BLOCKED by lj-stack guard").trim();
      } else if (r.status !== 0) {
        warnOnce(`guard unavailable, edit allowed: ${r.error || (r.stderr || "").trim() || `exit ${r.status}`}`);
      }
    });
  },
};
