const tiers = new Map([
  ["fractal-slave", "routine"],
  ["fractal-scribe", "routine"],
  ["fractal-comitter", "routine"],
  ["fractal-prompter", "routine"],
  ["fractal-architect", "heavy"],
  ["fractal-inspector", "heavy"],
  ["fractal-sentinel", "heavy"],
])
const minimax = { routine: "MiniMax-M3.1-Flash", heavy: "MiniMax-M4" }
const routes = new Map([
  ["openai", { routine: "gpt-6.2-sol", heavy: "gpt-6.3-astra" }],
  ["xiaomi-token-plan-sgp", { routine: "mimo-v2.6-flash", heavy: "mimo-v2.6-pro" }],
  ["minimax-coding-plan", minimax],
  ["minimax-cn-coding-plan", minimax],
])

export default {
  id: "fractal-route",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", async ({ tool, agent, sessionID, input }) => {
      if (tool !== "subagent" || agent !== "fractal-lead" || !input || input.sessionID || input.model) return
      const tier = tiers.get(input.agent)
      if (!tier) return
      // Snapshot the selected session model at native tool dispatch, not the request-only resolver.
      const unavailable = () => new Error("Fractal routing: cannot read the selected lead model")
      let parent
      try {
        parent = await ctx.session.get({ sessionID })
      } catch {
        throw unavailable()
      }
      if (parent?.parentID) return
      if (parent?.agent !== agent || !parent.model?.providerID || !parent.model.id) throw unavailable()
      const { providerID, id, variant } = parent.model
      const pair = routes.get(providerID)
      const mapped = pair && (providerID === "openai" || Object.values(pair).includes(id))
      if (/[#/]/.test(providerID) || (!mapped && (id.includes("#") || variant?.includes("#")))) {
        throw new Error("Fractal routing: selected model cannot be represented as a tool model")
      }
      const suffix = !mapped && variant && variant !== "default" ? `#${variant}` : ""
      input.model = `${providerID}/${mapped ? pair[tier] : id}${suffix}`
    })
  },
}
