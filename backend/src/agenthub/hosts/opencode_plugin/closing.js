/** What the terminal part tells the server part: the person has left this session. */
export const Closing = {
  id: "agenthub",
  methods: { closed: { input: { type: "object" }, output: { type: "object" } } },
  events: {},
}
