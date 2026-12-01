export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/api/live") {
      const origin = (env.SPORTLIVE_API_ORIGIN || "").replace(/\/+$/, "");

      if (!origin) {
        return Response.json(
          { error: "backend_not_connected", games: [] },
          { status: 503 }
        );
      }

      const target = new URL(url.pathname + url.search, origin);
      return fetch(new Request(target, request));
    }

    return env.ASSETS.fetch(request);
  }
};
