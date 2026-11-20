// Standardized Cloudflare Worker proxy: custom domain -> Google Cloud Run.
//
// Cloud Run routes requests by Host header, so a bare CNAME to *.run.app
// returns Google's 404. This Worker re-addresses each request to the
// run.app origin hostname (env.ORIGIN) while keeping visitors on CANONICAL_HOST.
// Injected bindings: ORIGIN, CANONICAL_HOST.

export default {
    async fetch(request, env) {
        const url = new URL(request.url);

        // Enforce one canonical hostname (e.g. www -> apex).
        if (env.CANONICAL_HOST && url.hostname !== env.CANONICAL_HOST) {
            url.hostname = env.CANONICAL_HOST;
            return Response.redirect(url.toString(), 301);
        }

        const publicOrigin = url.origin;
        url.hostname = env.ORIGIN;
        url.protocol = "https:";
        url.port = "";

        const response = await fetch(new Request(url, request), { redirect: "manual" });

        // Rewrite absolute redirects emitted by origin so visitors stay on canonical domain.
        const location = response.headers.get("Location");
        if (location && env.ORIGIN && location.includes(env.ORIGIN)) {
            const headers = new Headers(response.headers);
            headers.set("Location", location.replace(/^https?:\/\/[^/]+/, publicOrigin));
            return new Response(response.body, {
                status: response.status,
                statusText: response.statusText,
                headers,
            });
        }
        return response;
    },
};
