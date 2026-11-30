// A bounded in-memory queue. Only caller-classified reads may be retired.
export function createWorkQueue({
  capacity = 24,
  concurrency = 3,
  error = (status, code) => Object.assign(Error(code), { status, code }),
} = {}) {
  if (
    !Number.isSafeInteger(capacity) ||
    capacity < 1 ||
    capacity > 24 ||
    !Number.isSafeInteger(concurrency) ||
    concurrency < 1 ||
    concurrency > 3
  )
    throw Error('queue_limits');
  const pending = [];
  let active = 0;
  function prune() {
    for (let i = pending.length - 1; i >= 0; i--) {
      const item = pending[i];
      if (item.cancelled?.()) {
        pending.splice(i, 1);
        item.reject(error(408, 'read_cancelled'));
      }
    }
  }
  function drain() {
    while (active < concurrency && pending.length) {
      const item = pending.shift();
      if (item.cancelled?.()) {
        item.reject(error(408, 'read_cancelled'));
        continue;
      }
      active++;
      Promise.resolve()
        .then(() => {
          if (item.cancelled?.()) throw error(408, 'read_cancelled');
          return item.work();
        })
        .then(item.resolve, item.reject)
        .finally(() => {
          active--;
          drain();
        });
    }
  }
  function run(work, cancelled = null) {
    prune();
    if (cancelled?.()) return Promise.reject(error(408, 'read_cancelled'));
    if (pending.length >= capacity) return Promise.reject(error(429, 'local_queue_full'));
    return new Promise((resolve, reject) => {
      pending.push({ work, cancelled, resolve, reject });
      drain();
    });
  }
  return { run, state: () => ({ active, pending: pending.length, capacity, concurrency }) };
}
