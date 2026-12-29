import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"

// ~/.config/opencode/plugins/agent-done-notify.ts
//
// Desktop notification when an OpenCode turn ends.
//
// OpenCode's built-in `attention.notifications` only emits OSC 9 terminal
// escapes, so nothing reaches swaync. This plugin shells out to notify-send
// instead, reusing the same 41-wide title format as the rest of the desktop.

const TITLE_WIDTH = 41
const FILLER = "\u2500" // ─
const ICON = "\uead2" // same glyph as the Waybar/Eww restart notification
const EXPIRE_MS = "8000"
const MAX_BODY = 240

const width = (s: string) => [...s].length

// FILLER... <icon> <label> FILLER..., exactly TITLE_WIDTH wide.
function buildTitle(label: string) {
  const inner = ` ${ICON} ${label} `
  const rest = TITLE_WIDTH - width(inner)
  if (rest < 2) {
    return FILLER.repeat(TITLE_WIDTH - 2) + " " + label.slice(0, TITLE_WIDTH - 4)
  }
  const left = Math.floor(rest / 2)
  return FILLER.repeat(left) + inner + FILLER.repeat(rest - left)
}

function notify(title: string, body: string) {
  execFile(
    "notify-send",
    [
      "-t",
      EXPIRE_MS,
      "-h",
      "string:x-canonical-private-synchronous:agent-done",
      title,
      body,
    ],
    () => {},
  )
}

export default Plugin.define({
  id: "agent-done-notify",
  setup(ctx) {
    const controller = new AbortController()

    void (async () => {
      for await (const event of ctx.event.subscribe({
        types: ["session.execution.succeeded"],
        signal: controller.signal,
      })) {
        try {
          const sessionID = event.data.sessionID

          // Label: the session title, set from the first prompt.
          let label = "OpenCode"
          try {
            const session = await ctx.session.get({ sessionID })
            if (session?.title) label = session.title
          } catch {}

          // Body: the last assistant message, best effort.
          let body = "Response finished"
          try {
            const messages = await ctx.session.context({ sessionID })
            const last = [...messages].reverse().find((m) => m.type === "assistant")
            const text = last?.content
              ?.filter((c) => c.type === "text")
              .map((c) => c.text)
              .join(" ")
              .trim()
            if (text) body = text.length > MAX_BODY ? text.slice(0, MAX_BODY) + "…" : text
          } catch {}

          notify(buildTitle(label), body)
        } catch {}
      }
    })()

    return () => controller.abort()
  },
})
