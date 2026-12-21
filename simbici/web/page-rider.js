// The local rider this page was opened as (server.py index; riders.js). Everything the page
// changes says so, and a page left open while another rider took over loads again instead of
// changing their data.
export const pageRider = (typeof document !== 'undefined' && document.querySelector('meta[name="simbici-rider"]')?.content) || 'default';

export const reload = () => location.replace('/');

if (typeof window !== 'undefined') {
  const plain = window.fetch.bind(window);
  window.fetch = async (input, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (typeof input !== 'string' || !input.startsWith('/') || method === 'GET' || method === 'HEAD') return plain(input, init);
    const r = await plain(input, { ...init, headers: { ...Object.fromEntries(new Headers(init.headers)), 'X-Simbici-Rider': pageRider } });
    if (r.status === 409 && (await r.clone().json().catch(() => ({}))).code === 'rider_changed') reload();
    return r;
  };
}
