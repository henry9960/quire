// Keep upstream errors out of the UI: they can contain credentials or response bodies.
export function failure(text) {
  if (/diamwall|cloudflare|anti.bot|browser check/i.test(text)) return 'blocked';
  if (/no download link|empty file|(?:404|410) (?:not found|gone)/i.test(text)) return 'link';
  if (/ConnectError|ConnectTimeout|getaddrinfo|nodename nor servname|name resolution|connection attempts failed|certificate_verify/i.test(text)) return 'unreachable';
  if (/expected json|non-json|jsondecodeerror|unexpected token.*<|html instead/i.test(text)) return 'html';
  if (/HTTP\D{0,15}429|status(?: code)?\D{0,15}429|429 Too Many|rate.limit/i.test(text)) return 'rate';
  if (/HTTP\D{0,15}503|status(?: code)?\D{0,15}503|503 Service/i.test(text)) return 'unavailable';
  if (/virtual environment not found|\.venv is corrupted|no module named|cannot find (?:module|package)|ENOENT|nltk_data|Resource.*punkt.*not found/i.test(text)) return 'setup';
  if (/client error '4.*\/user\/login|credentials|login failed|sign.in|unauthorized|401|403/i.test(text)) return 'auth';
  if (/timed?\s*out|timeout/i.test(text)) return 'timeout';
  return 'upstream';
}

export function unwrap(result) {
  if (result.isError) throw Object.assign(new Error(), { code: failure(JSON.stringify(result)) });
  let data = result.structuredContent;
  if (data === undefined) {
    const text = (result.content || []).filter(c => c.type === 'text').map(c => c.text).join('\n');
    try { data = JSON.parse(text); }
    catch { throw Object.assign(new Error(), { code: /^\s*</.test(text) ? 'html' : 'protocol' }); }
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw Object.assign(new Error(), { code: 'protocol' });
  if (data.error) throw Object.assign(new Error(), { code: failure(JSON.stringify(data.error)) });
  return data;
}

export function toolFor(operation, source, names) {
  if (source !== 'zlibrary') throw Object.assign(new Error(), { code: 'version' });
  const tool = { search: 'search_books',
    download: 'download_book_to_file', limits: 'get_download_limits' }[operation];
  if (!tool || !names.includes(tool)) throw Object.assign(new Error(), { code: 'version' });
  return tool;
}
