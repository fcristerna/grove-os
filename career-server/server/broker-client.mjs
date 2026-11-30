// Poll the two inherited anonymous pipes without occupying libuv workers.
import { Socket } from 'node:net';
import { strictJson } from './json-limits.mjs';
const CAP = 4 * 1024 * 1024;
export function brokerClient(readFD, writeFD, binding) {
  if (
    !Number.isInteger(readFD) ||
    !Number.isInteger(writeFD) ||
    readFD < 3 ||
    writeFD < 3 ||
    readFD === writeFD
  )
    throw Error('broker_fds_refused');
  const incoming = new Socket({ fd: readFD, readable: true, writable: false });
  const outgoing = new Socket({ fd: writeFD, readable: false, writable: true });
  let buffer = Buffer.alloc(0),
    serial = 0,
    closed = false,
    closedReason = 'closed';
  const pending = new Map(),
    expired = new Set();
  const close = (reason = 'closed') => {
    if (closed) return;
    closedReason =
      typeof reason === 'string' && /^[a-z_]{1,100}$/.test(reason) ? reason : 'transport';
    closed = true;
    for (const { reject, timer } of pending.values()) {
      clearTimeout(timer);
      reject(Error('broker_unavailable'));
    }
    pending.clear();
    incoming.destroy();
    outgoing.destroy();
  };
  incoming.on('data', (chunk) => {
    try {
      buffer = Buffer.concat([buffer, chunk]);
      if (buffer.length > CAP + 65536) throw Error('broker_response_bound');
      let index;
      while ((index = buffer.indexOf(10)) >= 0) {
        const raw = buffer.subarray(0, index);
        buffer = buffer.subarray(index + 1);
        if (raw.length > CAP) throw Error('broker_response_bound');
        const message = strictJson(new TextDecoder('utf-8', { fatal: true }).decode(raw), CAP, {
          maxNodes: 100000,
          maxDepth: 32,
        });
        if (
          !message ||
          message.contextID !== binding.contextID ||
          message.datasetID !== binding.datasetID ||
          message.realm !== binding.realm ||
          message.instanceID !== binding.instanceID ||
          !Number.isSafeInteger(message.id)
        )
          throw Error('broker_response_binding');
        const task = pending.get(message.id);
        if (!task) {
          if (expired.delete(message.id)) continue;
          throw Error('broker_unknown_response');
        }
        pending.delete(message.id);
        clearTimeout(task.timer);
        if (message.ok === true && message.value && typeof message.value === 'object')
          task.resolve(message.value);
        else task.reject(Error('broker_unavailable'));
      }
    } catch (error) {
      close(error.message);
    }
  });
  incoming.on('end', () => close('eof'));
  incoming.on('error', () => close('read_error'));
  outgoing.on('error', () => close('write_error'));
  async function call(operation, params = null) {
    if (closed) throw Error('broker_closed_' + closedReason);
    if (pending.size >= 4) throw Error('broker_busy');
    const id = ++serial;
    const request = JSON.stringify({ id, operation, params }) + '\n';
    if (Buffer.byteLength(request) > 65536) throw Error('broker_request_bound');
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pending.delete(id);
        expired.add(id);
        if (expired.size > 256) expired.delete(expired.values().next().value);
        reject(Error('broker_timeout'));
      }, 45000);
      pending.set(id, { resolve, reject, timer });
      outgoing.write(request, (error) => {
        if (error) {
          clearTimeout(timer);
          pending.delete(id);
          reject(Error('broker_unavailable'));
        }
      });
    });
  }
  return { call, close };
}
