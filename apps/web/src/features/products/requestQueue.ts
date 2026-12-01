import type { QueryClient } from "@tanstack/react-query";

type WaitingRead = { priority: number; start: () => void };

/** 商品整页同时装载五个结果。给总览与主筛选优先权，并给其他业务留出数据库连接。 */
class ProductRequestQueue {
  private active = 0;
  private waiting = new Set<WaitingRead>();

  private drain = () => {
    while (this.active < 2 && this.waiting.size) {
      const next = [...this.waiting].reduce((a, b) => (a.priority <= b.priority ? a : b));
      this.waiting.delete(next);
      this.active++;
      next.start();
    }
  };

  read<T>(priority: number, signal: AbortSignal, fetch: () => Promise<T>): Promise<T> {
    signal.throwIfAborted();
    return new Promise((resolve, reject) => {
      const abort = () => {
        this.waiting.delete(entry);
        reject(signal.reason);
      };
      const entry = {
        priority,
        start: () => {
          signal.removeEventListener("abort", abort);
          Promise.resolve()
            .then(fetch)
            .then(resolve, reject)
            .finally(() => {
              this.active--;
              this.drain();
            });
        },
      };
      this.waiting.add(entry);
      signal.addEventListener("abort", abort, { once: true });
      // 同一挂载批次内，子区块的挂载顺序不能决定风险清单所需总览的优先级。
      queueMicrotask(this.drain);
    });
  }
}

const queues = new WeakMap<QueryClient, ProductRequestQueue>();
const priorities = ["overview", "catalog:main", "days", "scores", "catalog:score"];

export function readProductResource<T>(
  client: QueryClient,
  resource: string,
  signal: AbortSignal,
  fetch: () => Promise<T>,
) {
  const priority = priorities.indexOf(resource);
  if (priority === -1) return fetch();
  let queue = queues.get(client);
  if (!queue) {
    queue = new ProductRequestQueue();
    queues.set(client, queue);
  }
  return queue.read(priority, signal, fetch);
}
