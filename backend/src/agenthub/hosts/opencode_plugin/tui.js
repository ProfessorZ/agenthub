/**
 * Runs inside the terminal. The server cannot see a terminal close, so this part tells it.
 */
import { Closing } from "./closing.js"

const TURNS = [
  "session.execution.started",
  "session.execution.succeeded",
  "session.execution.failed",
  "session.execution.interrupted",
]
// Closing the terminal must not feel slow.
const GOODBYE_MS = 1_000

export default {
  id: "agenthub",
  setup(context) {
    const used = new Set()
    // Other terminals share the server. Only a turn of the session on screen counts as this one's.
    const note = ({ data }) => {
      const route = context.ui.router.current()
      if (route.type === "session" && route.sessionID === data.sessionID) used.add(data.sessionID)
    }
    const stops = TURNS.map((type) => context.data.on(type, note))
    const close = (sessionID) => {
      const directory = context.data.session.get(sessionID)?.location?.directory
      const location = { directory: directory ?? context.location.directory }
      return context.client.rpc(Closing).closed({ sessionID }, { location })
    }
    return async () => {
      stops.forEach((stop) => stop?.())
      const goodbyes = Promise.allSettled([...used].map(close))
      await Promise.race([goodbyes, new Promise((resolve) => setTimeout(resolve, GOODBYE_MS))])
    }
  },
}
