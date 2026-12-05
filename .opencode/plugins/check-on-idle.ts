/**
 * Runs scripts/check.py when a session goes idle with changed Python files, and injects a follow-up
 * message when the checks are red so the agent has to fix them or say the red state is intended.
 *
 * Ports the project's earlier Stop hook: the same green fingerprint in .git
 * skips an unchanged tree, and a per-session loop guard lets a deliberately red state through instead
 * of nagging twice in a row.
 */

import type { Plugin } from "@opencode-ai/plugin"
import { createHash } from "node:crypto"
import { existsSync } from "node:fs"
import { readFile, writeFile } from "node:fs/promises"
import { join } from "node:path"

const TAIL_LINES = 40

function pythonExe(worktree: string): string {
  const windows = join(worktree, ".venv", "Scripts", "python.exe")
  return existsSync(windows) ? windows : join(worktree, ".venv", "bin", "python")
}

export const CheckOnIdle: Plugin = async ({ client, worktree, $ }) => {
  const stamp = join(worktree, ".git", "opencode-check-ok")
  const lastNag = new Map<string, string>()
  const inFlight = new Set<string>()

  async function treeFingerprint(): Promise<string | null> {
    const status = await $`git status --porcelain -uall`.cwd(worktree).quiet().nothrow()
    if (status.exitCode !== 0) return null
    const changed = status
      .text()
      .split("\n")
      .map((line) => line.slice(3).split(" -> ").pop() ?? "")
      .map((path) => path.replace(/^"|"$/g, ""))
      .filter((path) => path.endsWith(".py"))
    if (changed.length === 0) return null
    const head = await $`git rev-parse HEAD`.cwd(worktree).quiet().nothrow()
    const digest = createHash("sha256").update(head.text().trim())
    for (const name of [...changed].sort()) {
      digest.update(name)
      try {
        digest.update(await readFile(join(worktree, name)))
      } catch {
        digest.update("<deleted>")
      }
    }
    return digest.digest("hex")
  }

  return {
    event: async ({ event }) => {
      if (event.type !== "session.idle") return
      const sessionID = event.properties.sessionID
      if (inFlight.has(sessionID)) return
      inFlight.add(sessionID)
      try {
        const fingerprint = await treeFingerprint()
        if (fingerprint === null) return
        if (lastNag.get(sessionID) === fingerprint) return
        const cached = await readFile(stamp, "utf-8").catch(() => "")
        if (cached.trim() === fingerprint) return

        const result = await $`${pythonExe(worktree)} scripts/check.py`.cwd(worktree).quiet().nothrow()
        if (result.exitCode === 0) {
          await writeFile(stamp, fingerprint)
          return
        }

        lastNag.set(sessionID, fingerprint)
        const tail = (result.stdout.toString() + result.stderr.toString())
          .split("\n")
          .slice(-TAIL_LINES)
          .join("\n")
        await client.session.promptAsync({
          path: { id: sessionID },
          body: {
            parts: [
              {
                type: "text",
                text:
                  "scripts/check.py failed on the current working tree (full output: check.log). " +
                  "Fix it, or if the red state is intended, say so explicitly in your report.\n" +
                  tail,
              },
            ],
          },
        })
      } finally {
        inFlight.delete(sessionID)
      }
    },
  }
}
