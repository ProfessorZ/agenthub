/**
 * Shows OpenCode's sessions on the Agenthub board, and adds the board's tools and skills.
 *
 * OpenCode loads this once per folder, inside a server that may serve many folders and terminals.
 * Each copy hears the events of all of them, so it only reports sessions that live in its own folder.
 *
 * It must never get in the agent's way: an error thrown in a session hook would fail the user's turn.
 */
import { spawn } from "node:child_process"
import { readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { Closing } from "./closing.js"

const FOLDER = fileURLToPath(new URL(".", import.meta.url))
// Written by `agenthub setup`: where Python, the board and its tools are on this machine.
const config = JSON.parse(readFileSync(`${FOLDER}config.json`, "utf8"))
const HOOK_MS = 5_000
// Progress only proves that a busy session is still alive. One report per interval is enough.
const REFRESH_MS = 20_000
// Nothing tells the server that a terminal was killed. An idle session gives its name back after
// this long, and gets it again (if it is still free) when it goes on.
const IDLE_MS = 15 * 60_000

const STARTED = ["session.execution.started"]
const FINISHED = ["session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"]
const ASKED = ["permission.asked", "form.created"]
const ANSWERED = ["permission.replied", "form.replied", "form.cancelled"]
const TOOL_DONE = ["session.tool.success", "session.tool.failed"]
const GONE = ["session.deleted", "session.archived"]
const MOVED = ["session.moved"]
const EVENTS = [STARTED, FINISHED, ASKED, ANSWERED, TOOL_DONE, GONE, MOVED].flat()

/** Run the hook with one event and return what it prints. Never fails. */
const runHook = (payload) =>
  new Promise((resolve) => {
    try {
      const command = ["-I", `${FOLDER}hooks/agenthub_hook.py`, "opencode", config.database]
      const child = spawn(config.python, command, { cwd: FOLDER, stdio: ["pipe", "pipe", "ignore"] })
      const limit = setTimeout(() => child.kill("SIGKILL"), HOOK_MS)
      const finish = (said) => {
        clearTimeout(limit)
        resolve(said)
      }
      let said = ""
      child.stdout.on("data", (chunk) => {
        said += chunk
      })
      child.stdin.on("error", () => {})
      child.on("error", () => finish(""))
      child.on("close", () => finish(said))
      child.stdin.end(JSON.stringify(payload))
    } catch {
      resolve("")
    }
  })

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

const introduction = (said) => {
  try {
    return JSON.parse(said).hookSpecificOutput.additionalContext
  } catch {
    return undefined
  }
}

const createReporter = (ctx) => {
  const sessions = new Map()
  const roots = new Map()
  let queue = Promise.resolve()

  // One at a time, so that the board learns of the events in the order they happened.
  const send = (session, event, reason) => {
    const payload = { hook_event_name: event, session_id: session.id, cwd: session.cwd, reason }
    queue = queue.then(() => runHook(payload))
    return queue
  }

  const findRoot = async (id) => {
    const info = await ctx.session.get({ sessionID: id })
    return info.parentID ? rootOf(info.parentID) : { id: info.id, cwd: info.location.directory }
  }

  /** Find the session a person works in. Helpers run in sessions of their own below it. */
  const rootOf = (id) => {
    if (!roots.has(id)) {
      const forget = () => {
        roots.delete(id)
      }
      roots.set(id, findRoot(id).catch(forget))
    }
    return roots.get(id)
  }

  /** Start the session on the board and return the text that tells the model its name. */
  const introduce = (session) => {
    const answered = send(session, "SessionStart").then((said) => {
      // Without an answer this is empty again, and the next turn asks once more.
      session.introduced = introduction(said)
      return session.introduced
    })
    // The model waits for this. A stuck hook may cost it one pause, but not one per call.
    return Promise.race([answered, pause(HOOK_MS)])
  }

  /** Return what is known about the session behind an id, unless it belongs to another copy. */
  const track = async (id) => {
    const root = await rootOf(id)
    if (root?.cwd !== ctx.location.directory) return undefined
    if (!sessions.has(root.id)) {
      const session = { ...root, busy: new Set(), waiting: new Map(), left: false, told: "", at: 0 }
      sessions.set(root.id, session)
      session.introduced = introduce(session)
    }
    return sessions.get(root.id)
  }

  const forget = (id) => {
    clearTimeout(sessions.get(id)?.idle)
    sessions.delete(id)
  }

  const end = (session) => {
    forget(session.id)
    return send(session, "SessionEnd")
  }

  /** Count someone out: the session itself or a helper in it. */
  const settle = ({ busy, waiting }, id) => {
    busy.delete(id)
    // A permission request that was interrupted never gets an answer.
    for (const [request, asker] of waiting) if (asker === id) waiting.delete(request)
  }

  const update = (session, id, { type, data }) => {
    const { busy, waiting } = session
    if (ASKED.includes(type)) waiting.set(data.id ?? data.form.id, id)
    else if (ANSWERED.includes(type)) waiting.delete(data.requestID ?? data.id)
    else if (!FINISHED.includes(type)) busy.add(id)
    else settle(session, id)
  }

  /** Tell the board how the session is doing: its helpers count as much as itself. */
  const report = (session) => {
    const { busy, waiting, told, at, left } = session
    const event = waiting.size > 0 ? "PermissionRequest" : busy.size > 0 ? "UserPromptSubmit" : "Stop"
    clearTimeout(session.idle)
    if (event === "Stop") {
      if (left) return void end(session)
      session.idle = setTimeout(() => end(session), IDLE_MS)
      session.idle.unref()
    }
    if (event === told && Date.now() - at < REFRESH_MS) return
    Object.assign(session, { told: event, at: Date.now() })
    send(session, event)
  }

  return {
    handle: async (event) => {
      const { type, data } = event
      const id = data.sessionID ?? data.form?.sessionID
      if (GONE.includes(type)) {
        // OpenCode cannot look up a deleted session, but its own copy still has it here.
        if (sessions.has(id)) return void end(sessions.get(id))
        // A helper that is gone cannot finish any more, so its session must not wait for it.
        const involves = ({ busy, waiting }) => busy.has(id) || [...waiting.values()].includes(id)
        for (const session of [...sessions.values()].filter(involves)) {
          settle(session, id)
          report(session)
        }
        return
      }
      if (MOVED.includes(type)) {
        // The copy for the new folder takes over with the next event. If it was faster, the hook
        // sees that the session is in another folder by now, and leaves it alone.
        roots.clear()
        const session = sessions.get(id)
        if (session === undefined) return
        forget(id)
        send(session, "SessionEnd", "moved")
        return
      }
      const session = await track(id)
      if (session === undefined) return
      if (STARTED.includes(type) && id === session.id) {
        session.left = false
        session.introduced ??= introduce(session)
      }
      update(session, id, event)
      report(session)
    },
    /** Return the text that tells the model the session's name. Helpers get none. */
    introductionFor: async (id) => {
      const session = await track(id)
      return session?.id === id ? session.introduced : undefined
    },
    /** The terminal has closed. The server still finishes the turn, if there is one. */
    leave: (id) => {
      const session = sessions.get(id)
      if (session === undefined) return
      if (session.busy.size + session.waiting.size > 0) session.left = true
      else end(session)
    },
    endAll: () => Promise.all([...sessions.values()].map(end)),
  }
}

const follow = async (ctx, reporter, signal) => {
  while (!signal.aborted) {
    try {
      for await (const event of ctx.event.subscribe({ types: EVENTS, signal })) {
        await reporter.handle(event).catch(() => {})
      }
    } catch {
      // OpenCode drops a listener that falls behind. Listen again.
    }
    if (!signal.aborted) await pause(1_000)
  }
}

const readSkill = (skill) => {
  const path = `${FOLDER}skills/${skill.id}/SKILL.md`
  return { ...skill, path, content: readFileSync(path, "utf8").replace(/^---\n.*?\n---\n/s, "") }
}

export default {
  id: "agenthub",
  async setup(ctx) {
    const reporter = createReporter(ctx)
    const skills = config.skills.map(readSkill)
    await ctx.mcp.transform((editor) => editor.set("agenthub", config.server))
    await ctx.skill.transform((editor) => skills.forEach((skill) => editor.add(skill)))
    await ctx.session.hook("context", async (request) => {
      const text = await reporter.introductionFor(request.sessionID).catch(() => undefined)
      if (text) request.system.push({ type: "text", text })
    })
    await ctx.rpc.register(Closing, {
      closed: async ({ sessionID }) => {
        reporter.leave(sessionID)
        return {}
      },
    })
    const stop = new AbortController()
    follow(ctx, reporter, stop.signal)
    return async () => {
      stop.abort()
      await reporter.endAll()
    }
  },
}
