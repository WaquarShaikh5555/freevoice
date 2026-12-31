// Cloudflare Pages Function: same-origin /api proxy for the static export.
// Set BACKEND_URL to the HTTPS FastAPI Space URL. No credentials are stored here.
export async function onRequest(context) {
  const request = context.request;
  if (request.method !== 'GET' && request.method !== 'POST') {
    return new Response(JSON.stringify({ detail: 'Method not allowed' }), {
      status: 405,
      headers: { 'content-type': 'application/json', allow: 'GET, POST' },
    });
  }

  const incoming = new URL(request.url);
  const clonePath = '/api/moss';
  const isCloneRequest = incoming.pathname === clonePath || incoming.pathname.startsWith(`${clonePath}/`);
  const backendUrl = isCloneRequest ? context.env.CLONE_BACKEND_URL : context.env.BACKEND_URL;
  if (!backendUrl) {
    return new Response(JSON.stringify({ detail: 'Backend proxy is not configured.' }), {
      status: 503,
      headers: { 'content-type': 'application/json' },
    });
  }
  const parsed = new URL(backendUrl);
  if (parsed.protocol !== 'https:') {
    return new Response(JSON.stringify({ detail: 'The production backend proxy requires HTTPS.' }), {
      status: 500,
      headers: { 'content-type': 'application/json' },
    });
  }

  let suffix;
  if (isCloneRequest) {
    suffix = incoming.pathname === clonePath ? '' : incoming.pathname.slice(clonePath.length);
  } else {
    suffix = incoming.pathname === '/api' ? '' : incoming.pathname.slice(4);
  }
  const target = `${backendUrl.replace(/\/$/, '')}${suffix}${incoming.search}`;
  const headers = new Headers(request.headers);
  ['host', 'connection', 'content-length', 'transfer-encoding'].forEach((name) => headers.delete(name));

  try {
    const response = await fetch(target, {
      method: request.method,
      headers,
      body: request.method === 'POST' ? request.body : undefined,
      duplex: 'half',
      redirect: 'manual',
    });
    const responseHeaders = new Headers(response.headers);
    responseHeaders.delete('content-length');
    responseHeaders.delete('content-encoding');
    responseHeaders.set('x-content-type-options', 'nosniff');
    responseHeaders.set('referrer-policy', 'no-referrer');
    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: responseHeaders,
    });
  } catch (error) {
    return new Response(JSON.stringify({ detail: 'The inference backend could not be reached.' }), {
      status: 502,
      headers: { 'content-type': 'application/json' },
    });
  }
}
