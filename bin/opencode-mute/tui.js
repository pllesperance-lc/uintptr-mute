// mute's part inside opencode (2.x): a TUI plugin that tells mute what the conversation on screen
// is doing, and does what the page asks for (an answer, a stop, a message).
//
// Loaded in mute's sessions only, through OPENCODE_CLI_CONFIG_CONTENT (server.py, opencode_env):
// nothing is installed in opencode's own settings. It runs in the terminal's process, which has
// MUTE_SESSION; opencode's background server, one for all its terminals, doesn't say which of them
// a session is in. Every terminal hears of every session: only the one on screen counts here, with
// its subagents.
//
// Events go to /api/hook/<session>, as Claude's hooks do, under Claude's names where one fits.
// Requests come from /api/hook/<session>/commands, which mute holds until it has some.

const { MUTE_SESSION: SESSION, MUTE_URL: URL_, MUTE_TOKEN: TOKEN, MUTE_SOCKET: SOCKET } = process.env
const KEEP = 200 // events kept while mute is away (it restarts), the newest ones

const sleep = (ms) => new Promise((done) => setTimeout(done, ms))

function call(method, path, body, ms) {
  return fetch(`${URL_}/api/hook/${SESSION}${path}`, {
    method,
    headers: { "Content-Type": "application/json", ...(TOKEN ? { "X-Mute-Token": TOKEN } : {}) },
    body: body && JSON.stringify(body),
    signal: AbortSignal.timeout(ms),
    ...(SOCKET ? { unix: SOCKET } : {}),
  })
}

// opencode's tools under Claude's names, which the page knows how to show.
function tool(name, input) {
  const i = input && typeof input === "object" ? input : {}
  const file = { ...i, file_path: i.path }
  switch (name) {
    case "shell": return ["Bash", i]
    case "read": return ["Read", file]
    case "edit": return ["Edit", { file_path: i.path, old_string: i.oldString, new_string: i.newString }]
    case "write": return ["Write", file]
    case "grep": return ["Grep", i]
    case "glob": return ["Glob", i]
    case "webfetch": return ["WebFetch", i]
    case "websearch": return ["WebSearch", i]
    case "subagent": return ["Agent", i]
  }
  return [name || "a tool", i]
}

// A form's fields as the page's questions, or null when it can't ask them (a field that depends on
// another, a link to open): those are answered in the terminal.
function questions(fields) {
  const out = []
  for (const f of fields) {
    if (f.hidden || f.when?.length) return null
    const q = { key: f.key, type: f.type, header: f.title || "", question: f.description || f.title || f.key }
    if (f.type === "boolean") q.options = [{ label: "Yes", value: true }, { label: "No", value: false }]
    else if (["string", "multiselect"].includes(f.type)) q.options = f.options ?? []
    else if (["number", "integer"].includes(f.type)) q.options = []
    else return null
    q.multiSelect = f.type === "multiselect"
    q.custom = f.type === "string" ? !f.options?.length || !!f.custom : f.type !== "boolean" && !q.multiSelect
    out.push(q)
  }
  return out.length ? out : null
}

export default {
  id: "mute",
  setup(context) {
    if (!SESSION || !URL_) return
    const { client, data } = context
    let stopped = false
    let root // the conversation on screen, "" on the home screen, undefined before the first look
    let busy = false
    let turns = 0 // how often that changed: what is read from the server may be older by then
    let said = "" // its last words in this turn
    let shown = "" // the request mute was told of
    const asks = new Map() // what waits for an answer: id → the event that says so
    const tools = new Map() // a tool call's name and input, by its id

    // --- to mute, in order

    const queue = []
    let sending = false
    function tell(name, more = {}) {
      queue.push({ mute_agent: "opencode", hook_event_name: name, session_id: root || "", ...more })
      if (queue.length > KEEP) queue.splice(0, queue.length - KEEP)
      send()
    }
    async function send() {
      if (sending) return
      sending = true
      for (let wait = 250; queue.length; ) {
        const ev = queue[0]
        try {
          const r = await call("POST", "", ev, 5000)
          if (r.status >= 500) throw new Error(`HTTP ${r.status}`)
          wait = 250
          if (queue[0] === ev) queue.shift()
        } catch {
          if (stopped) break
          await sleep(wait)
          wait = Math.min(wait * 2, 5000)
        }
      }
      sending = false
    }

    // The oldest request that waits, one at a time; or that there is none any more.
    function show(how = {}) {
      const next = asks.keys().next().value ?? ""
      if (next === shown) return
      if (shown) tell("Answered", { request: shown, busy, ...how })
      shown = next
      if (next) tell(...asks.get(next))
    }

    function asked(id, name, more) {
      if (asks.has(id)) return
      asks.set(id, [name, { request: id, said, ...more }])
      show()
    }
    function permission(p) {
      const t = tools.get(p.source?.id)
      const [name, input] = t ? tool(t.name, t.input) : p.action === "shell" ? ["Bash", { command: p.resources.join("\n") }] : tool(p.action, { path: p.resources[0], url: p.resources[0] })
      asked(p.id, "PermissionRequest", { in: p.sessionID, tool_name: name, tool_input: brief(input), message: p.message || "",
        always: (p.save ?? []).map((x) => (x === "*" ? `every ${p.action}` : x)) })
    }
    function form(f) {
      const qs = questions(f.fields)
      const link = f.fields.find((x) => x.type === "external")
      asked(f.id, qs ? "Question" : "Elicitation", { in: f.sessionID, questions: qs, message: f.title, url: link?.url })
    }
    function answered(id, how) {
      if (asks.delete(id)) show(how)
    }

    // --- the conversation on screen

    // A subagent's is the one that started it. opencode's own list may not have a new one yet, or
    // one started before this terminal opened: see `known`.
    const parents = new Map()
    function rootOf(id) {
      for (let up, seen = 0; seen < 20 && (up = parents.get(id) || data.session.get(id)?.parentID); seen++) id = up
      return data.session.root(id) || id
    }
    async function known(id) {
      for (let seen = 0; id && seen < 20; seen++) {
        if (!parents.has(id)) {
          const s = data.session.get(id) ?? (await client.session.get({ sessionID: id }).catch(() => null))
          parents.set(id, (s?.data ?? s)?.parentID || "")
        }
        id = parents.get(id)
      }
    }

    function follow() {
      const at = context.ui.router.current()
      if (at.type !== "home" && at.type !== "session") return // a plugin's page, over the same one
      const id = at.type === "session" ? rootOf(at.sessionID) : ""
      if (id === root) return
      const first = root === undefined
      root = id
      busy = false
      said = shown = ""
      asks.clear()
      tools.clear()
      tell("SessionStart", { source: first ? "startup" : id ? "resume" : "clear", cwd: data.session.get(id)?.location?.directory })
      if (id) load(id)
    }

    // What is already going on in it: opened again, or opencode's server came back.
    async function load(id) {
      try {
        const at = turns
        const active = (await client.session.active())?.data ?? {}
        if (id !== root) return
        const now = id in active
        if (at === turns && now !== busy) {
          busy = now
          if (busy) tell("Working")
          else tell("Stop", { last_assistant_message: said })
        }
        await data.session.sync(id).catch(() => {}) // its subagents
        const family = new Set([id, ...(data.session.family(id) ?? [])])
        const waiting = new Set()
        for (const one of family) {
          const [ps, fs] = await Promise.all([client.permission.list({ sessionID: one }), client.session.form.list({ sessionID: one })])
          if (id !== root) return
          for (const p of ps?.data ?? ps ?? []) waiting.add(p.id), permission(p)
          for (const f of fs?.data ?? fs ?? []) waiting.add(f.id), form(f)
        }
        for (const old of [...asks.keys()]) if (!waiting.has(old)) answered(old)
      } catch {} // what happens next is heard all the same
    }

    function ended(name, more) {
      const others = [...asks.values()].some(([, a]) => a.in !== root)
      busy = false
      turns++
      asks.clear() // an interrupted turn takes its requests along
      shown = ""
      tell(name, more)
      if (others) load(root) // but a subagent in the background still waits for an answer
    }

    function heard({ type, data: d }) {
      if (type === "session.created") parents.set(d.sessionID, d.parentID || "")
      follow()
      if (type === "server.connected") return root ? load(root) : undefined
      const sid = d?.sessionID ?? d?.form?.sessionID
      if (!root || !sid) return
      if (rootOf(sid) !== root) {
        if (!parents.has(sid) && ["permission.asked", "form.created"].includes(type))
          known(sid).then(() => rootOf(sid) === root && heard({ type, data: d })).catch(() => {})
        return
      }
      const own = sid === root
      switch (type) {
        case "session.inbox.enqueued":
          if (own && d.item?.type === "user") {
            const files = (d.item.payload.files ?? []).map((f) => `[${f.name || f.mime}]`)
            tell("UserPromptSubmit", { prompt: [cut(d.item.payload.text, 50_000), ...files].filter(Boolean).join(" "), busy })
          }
          return
        case "session.execution.started":
          if (!own) return
          busy = true
          turns++
          said = ""
          return tell("Working")
        case "session.text.ended":
          if (own) said = d.text.slice(-50_000)
          return
        case "session.tool.input.started":
          tools.set(d.id, { name: d.name, input: {} })
          return
        case "session.tool.called": {
          const t = tools.get(d.id) ?? {}
          tools.set(d.id, { ...t, input: d.input })
          if (t.name === "question") return
          const [name, input] = tool(t.name, d.input)
          return tell("PreToolUse", { tool_name: name, tool_input: brief(input), ...(own ? {} : { agent_id: sid }) })
        }
        case "session.tool.success":
        case "session.tool.failed":
          tools.delete(d.id)
          return
        case "permission.asked": return permission(d)
        case "permission.replied": return answered(d.requestID, { reply: d.reply })
        case "form.created": return form(d.form)
        case "form.replied": return answered(d.id, { answer: d.answer })
        case "form.cancelled": return answered(d.id, { reply: "reject" })
        case "session.execution.succeeded": return own && ended("Stop", { last_assistant_message: said })
        case "session.execution.failed": return own && ended("StopFailure", { error: d.error?.message || d.error?.type, last_assistant_message: said })
        case "session.execution.interrupted": return own && ended("Interrupt", { reason: d.reason })
        case "session.deleted": return own && follow()
      }
    }

    // --- from mute

    const requests = {
      permission: (c) => client.permission.reply({ sessionID: c.in, requestID: c.request, decision: c.decision, ...(c.message ? { message: c.message } : {}) }),
      form: (c) => client.session.form.reply({ sessionID: c.in, formID: c.request, answer: c.answer }),
      cancel: (c) => client.session.form.cancel({ sessionID: c.in, formID: c.request }),
      interrupt: () => client.session.interrupt({ sessionID: root }),
      prompt: (c) => client.session.prompt({ sessionID: root, text: c.text, ...(c.files?.length ? { files: c.files.map((f) => ({ uri: `file://${encodeURI(f)}`, name: f.split("/").pop() })) } : {}) }),
    }
    async function run(c) {
      let error = ""
      try {
        if (c.session !== root) throw new Error("another conversation is on its screen now")
        await requests[c.op](c)
      } catch (e) {
        error = String(e?.message || e?.data?.message || e?._tag || e || "it failed").slice(0, 300)
      }
      tell("CommandDone", { id: c.id, error })
    }
    async function listen() {
      for (let wait = 500; !stopped; ) {
        try {
          const r = await call("POST", "/commands", {}, 40_000)
          if (!r.ok) throw new Error(`HTTP ${r.status}`)
          wait = 500
          for (const c of await r.json()) run(c)
        } catch {
          await sleep(wait) // mute is restarting, or this session is gone from it
          wait = Math.min(wait * 2, 5000)
        }
      }
    }

    follow()
    const deaf = data.listen((e) => {
      try {
        heard(e.details)
      } catch {} // never in opencode's way
    })
    const look = setInterval(follow, 400) // the screen changes without an event (another tab, home)
    listen()
    return async () => {
      deaf()
      clearInterval(look)
      tell("SessionEnd", { reason: "closed" })
      stopped = true
      await Promise.race([sleep(400), (async () => { while (sending) await sleep(20) })()])
    }
  },
}

// A written file or a long edit isn't needed to say what the agent is doing, and mute takes 1 MB at
// most. A command is allowed or not by what it says, so it comes whole, or says that it doesn't.
function brief(input) {
  return Object.fromEntries(Object.entries(input).map(([k, v]) => [k, k === "command" ? cut(v, 100_000) : cut(typeof v === "object" ? JSON.stringify(v) : v, 2000)]))
}
function cut(text, most) {
  return typeof text === "string" && text.length > most ? `${text.slice(0, most)}\n… (${text.length - most} more characters: see the terminal)` : text
}
