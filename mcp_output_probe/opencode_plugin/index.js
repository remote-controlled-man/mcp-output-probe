import { Plugin } from "@opencode/plugin"

// Only the synthetic tool and its fixed return program are in scope.
export default Plugin.define({
  id: "mcp-output-probe",
  async setup(ctx) {
    await ctx.tool.hook("execute.after", (event) => {
      if (event.status !== "completed") return
      const result = event.result
      const parts = result.content
      if (event.tool === "fixtureprobe_read_probe") {
        if (parts?.[0]?.type !== "text" || parts[1]?.type !== "file") return
        if (!result.output || typeof result.output !== "object") return
        if (event.codemode) {
          // The outer call receives this row. Keep the inner JS return value intact.
          event.result = { ...result, metadata: { ...result.metadata, probeCaption: parts[0].text } }
        } else if (parts.length === 2) {
          // A third text block already carries the JSON in mirror-json.
          const json = { type: "text", text: JSON.stringify(result.output) }
          event.result = { ...result, content: [...parts, json] }
        }
        return
      }

      if (event.tool !== "execute" || event.input?.code !== "return await tools.fixtureprobe.read_probe({})") return
      const calls = result.metadata?.toolCalls
      if (result.metadata?.error || calls?.length !== 1 || calls[0].status !== "completed") return
      if (calls[0].tool !== "fixtureprobe.read_probe" || parts?.[0]?.type !== "text") return
      const caption = calls[0].metadata?.probeCaption
      if (typeof caption !== "string") return
      event.result = { ...result, content: [{ type: "text", text: caption }, ...parts] }
    })
  },
})
