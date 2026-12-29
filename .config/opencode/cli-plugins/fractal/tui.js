import { Plugin } from "@opencode/plugin/tui"

// Read individual Session.Info records, never a potentially rolled-up session.cost(id).
function usage(label, sessions) {
  function sum(read, format = String) {
    const values = sessions.map(read)
    return values.every(value => Number.isFinite(value) && value >= 0)
      ? format(values.reduce((total, value) => total + value, 0))
      : "unavailable"
  }

  const cost = sum(s => s?.cost, n => `$${n}`)
  const input = sum(s => s?.tokens?.input)
  const output = sum(s => s?.tokens?.output)
  const reasoning = sum(s => s?.tokens?.reasoning)
  const read = sum(s => s?.tokens?.cache?.read)
  const write = sum(s => s?.tokens?.cache?.write)
  return `${label}: ${cost}\nInput ${input} · Output ${output} · Reasoning ${reasoning}\nCache read ${read} · write ${write}`
}

export default Plugin.define({
  id: "fractal.visibility",
  setup({ data, ui, keymap, storage }) {
    const session = data.session
    const [seen, update] = storage.memory("blockers", { initial: { ids: [] } })

    function alert(kind, request) {
      const route = ui.router.current()
      if (route.type !== "session" || route.sessionID === request.sessionID) return
      const root = session.root(request.sessionID)
      if (root !== route.sessionID || session.get(root)?.agent !== "fractal-lead") return
      if (seen.ids.includes(request.id)) return
      update(state => {
        state.ids.push(request.id)
        if (state.ids.length > 128) state.ids.shift()
      })
      // Leave system notifications and sounds to OpenCode's attention preferences.
      ui.toast.show({
        title: "Fractal needs your input",
        message: `Review the pending child ${kind} in this session.`,
        variant: "warning",
        duration: 8000,
      })
    }

    keymap.layer(() => ({
      mode: "global",
      commands: [{
        id: "fractal.usage",
        title: "Show Fractal session usage",
        slash: { name: "fractal-usage" },
        run() {
          const route = ui.router.current()
          if (route.type !== "session") {
            return ui.toast.show({ message: "Open a session to view usage." })
          }
          const root = session.root(route.sessionID)
          const info = session.get(root)
          if (!info || info.parentID) {
            return ui.toast.show({ message: "Root session data unavailable." })
          }
          const ids = new Set(session.family(root))
          ids.delete(root)
          const children = Array.from(ids, id => session.get(id))
          return ui.dialog.alert({
            title: "OpenCode model usage estimate",
            message: [
              usage("Root", [info]),
              children.length ? usage(`Descendants (${children.length})`, children) : "No known descendants.",
              "Cached session totals in tokens and USD. Reported estimates, not provider bills or subscription charges.",
            ].join("\n\n"),
          })
        },
      }],
    }))

    const permission = data.on("permission.asked", event => alert("permission request", event.data))
    const form = data.on("form.created", event => alert("question or form", event.data.form))
    return () => {
      permission()
      form()
    }
  },
})
