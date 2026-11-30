// JSON boundaries: commands 32 KiB, metadata 4 KiB, broker replies 4 MiB.
// Callers must decode bytes with TextDecoder('utf-8', {fatal:true}) first.
const BYTE_CAPS = new Set([4096, 32768, 4194304]);
const NUMBER_OR_LITERAL = /(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/y;
export function strictJson(text, maxBytes = 32768, { maxNodes = 4096, maxDepth = 24 } = {}) {
  if (
    typeof text !== 'string' ||
    !BYTE_CAPS.has(maxBytes) ||
    !Number.isSafeInteger(maxNodes) ||
    maxNodes < 1 ||
    maxNodes > 100000 ||
    !Number.isSafeInteger(maxDepth) ||
    maxDepth < 0 ||
    maxDepth > 32 ||
    Buffer.byteLength(text, 'utf8') > maxBytes
  )
    throw Error('json_limit');
  let i = 0,
    nodes = 0;
  const fail = () => {
    throw Error('invalid_json');
  };
  const space = () => {
    while (text[i] === ' ' || text[i] === '\t' || text[i] === '\r' || text[i] === '\n') i++;
  };
  function string() {
    if (text[i] !== '"') fail();
    const start = i++;
    while (i < text.length) {
      const ch = text[i++];
      if (ch === '"') {
        try {
          return JSON.parse(text.slice(start, i));
        } catch {
          fail();
        }
      }
      if (ch === '\\') {
        if (i >= text.length) fail();
        i++;
      } else if (ch.charCodeAt(0) < 32) fail();
    }
    fail();
  }
  // Depth starts at zero; nodes count each JSON value, including containers.
  function value(depth) {
    if (depth > maxDepth || ++nodes > maxNodes) fail();
    space();
    const ch = text[i];
    if (ch === '"') {
      string();
      return;
    }
    if (ch === '{') {
      i++;
      space();
      const keys = new Set();
      if (text[i] === '}') {
        i++;
        return;
      }
      while (i < text.length) {
        space();
        const key = string();
        if (keys.has(key)) fail();
        keys.add(key);
        space();
        if (text[i++] !== ':') fail();
        value(depth + 1);
        space();
        if (text[i] === '}') {
          i++;
          return;
        }
        if (text[i++] !== ',') fail();
      }
      fail();
    }
    if (ch === '[') {
      i++;
      space();
      if (text[i] === ']') {
        i++;
        return;
      }
      while (i < text.length) {
        value(depth + 1);
        space();
        if (text[i] === ']') {
          i++;
          return;
        }
        if (text[i++] !== ',') fail();
      }
      fail();
    }
    // A sticky expression scans in place; large replies avoid repeated suffix copies.
    NUMBER_OR_LITERAL.lastIndex = i;
    const token = NUMBER_OR_LITERAL.exec(text);
    if (!token) fail();
    if (!['true', 'false', 'null'].includes(token[0]) && !Number.isFinite(Number(token[0]))) fail();
    i = NUMBER_OR_LITERAL.lastIndex;
  }
  value(0);
  space();
  if (i !== text.length) fail();
  return JSON.parse(text);
}
