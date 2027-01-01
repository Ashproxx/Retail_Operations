export class ApiError extends Error {
  constructor(message, status) {super(message); this.status = status;}
}

export function createApi(token, expired) {
  const pending = new Set();
  let closed = false;
  const request = async (path, body, method = 'POST', exportRevision = null) => {
    if (closed) throw new DOMException('Workspace closed', 'AbortError');
    const controller = new AbortController();
    pending.add(controller);
    try {
      const response = await fetch('/api/' + path, {
        method: body === undefined ? 'GET' : method,
        cache: 'no-store', credentials: 'same-origin', signal: controller.signal,
        headers: {'Content-Type': 'application/json', ...(token ? {Authorization: 'Bearer ' + token} : {}),
          ...(exportRevision ? {'If-Match':'"'+exportRevision+'"'} : {})},
        ...(body === undefined ? {} : {body: JSON.stringify(body)}),
      });
      if (closed) throw new DOMException('Workspace closed', 'AbortError');
      if (response.status === 401) {
        expired();
        throw new ApiError('Your session ended. Sign in or reconnect to continue.', 401);
      }
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        const fallback = response.status === 409 ? 'This record changed. Refresh it before trying again.' : 'The request could not be completed. Try again.';
        throw new ApiError(typeof data.detail === 'string' ? data.detail : fallback, response.status);
      }
      const data = exportRevision ? await response.blob() : await response.json();
      if (closed) throw new DOMException('Workspace closed', 'AbortError');
      return data;
    } finally {pending.delete(controller);}
  };
  request.close = () => {closed = true; for (const c of pending) c.abort(); pending.clear();};
  return request;
}

export const title = value => String(value).replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
export const display = value => value == null ? 'Not recorded' : typeof value === 'number' ? new Intl.NumberFormat('en-IN',{maximumFractionDigits:2}).format(value) : Array.isArray(value) ? value.join(', ') : String(value);
