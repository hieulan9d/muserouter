export const MEDIA_WORKERS = 5;

export async function runWithConcurrency<T, R>(items: T[], limit: number, worker: (item: T, idx: number) => Promise<R>): Promise<R[]> {
    const failures:unknown[]=[];
    const results = new Array<R>(items.length);
    let nextIdx = 0;
    const runners = Array.from({ length: Math.min(limit, items.length) }, async () => {
        while (nextIdx < items.length) {
            const i = nextIdx++;
            try {results[i] = await worker(items[i], i);} catch(error){failures.push(error);}
        }
    });
    await Promise.all(runners);
    if (failures.length) throw new Error(failures.map(e=>String(e)).join(" | "));
    return results;
}
