const MAX_CACHE_BYTES = 32 * 1024 * 1024;
const MAX_CACHED_FRAMES = 24;
const MAX_PREFETCH_REQUESTS = 2;

type FrameRequest = { controller: AbortController; promise: Promise<Blob> };
type Selection = { url: string; neighbors: Set<string>; ready: boolean };

export class VideoFrameCache {
	private frames = new Map<string, Blob>();
	private requests = new Map<string, FrameRequest>();
	private bytes = 0;
	private selection: Selection | undefined;

	select(url: string, neighbors: readonly string[]): Promise<Blob> {
		const previous = this.selection;
		const cached = this.frames.get(url);
		const selection = { url, neighbors: new Set(neighbors), ready: cached !== undefined };
		selection.neighbors.delete(url);
		this.selection = selection;

		for (const [pendingUrl, pending] of this.requests) {
			if (pendingUrl === url) continue;
			if (selection.ready && pendingUrl !== previous?.url && selection.neighbors.has(pendingUrl)) {
				selection.neighbors.delete(pendingUrl);
				continue;
			}
			this.requests.delete(pendingUrl);
			pending.controller.abort();
		}

		if (cached !== undefined) {
			this.frames.delete(url);
			this.frames.set(url, cached);
			this.prefetch();
			return Promise.resolve(cached);
		}

		const demand = this.request(url);
		void demand.then(() => {
			if (this.selection !== selection) return;
			selection.ready = true;
			this.prefetch();
		}, () => {});
		return demand;
	}

	cancel(): void {
		this.selection = undefined;
		for (const request of this.requests.values()) request.controller.abort();
		this.requests.clear();
	}

	forget(url: string): void {
		const frame = this.frames.get(url);
		if (frame === undefined) return;
		this.frames.delete(url);
		this.bytes -= frame.size;
	}

	clear(): void {
		this.cancel();
		this.frames.clear();
		this.bytes = 0;
	}

	private request(url: string): Promise<Blob> {
		const existing = this.requests.get(url);
		if (existing) return existing.promise;
		const controller = new AbortController();
		const { signal } = controller;
		// Register the request before fetch starts so a same-turn scrub can reuse or cancel it.
		const promise = Promise.resolve().then(async () => {
			try {
				signal.throwIfAborted();
				const response = await fetch(url, { signal, cache: 'no-store' });
				if (!response.ok) throw new Error('Frame request failed (' + response.status + ').');
				const blob = await response.blob();
				signal.throwIfAborted();
				this.remember(url, blob);
				return blob;
			} finally {
				if (this.requests.get(url)?.controller === controller) {
					this.requests.delete(url);
					this.prefetch();
				}
			}
		});
		this.requests.set(url, { controller, promise });
		return promise;
	}

	private prefetch(): void {
		const selection = this.selection;
		if (!selection?.ready) return;
		for (const url of selection.neighbors) {
			if (this.requests.size >= MAX_PREFETCH_REQUESTS) return;
			selection.neighbors.delete(url);
			if (!this.frames.has(url)) void this.request(url).catch(() => {});
		}
	}

	private remember(url: string, blob: Blob): void {
		if (blob.size > MAX_CACHE_BYTES) return;
		this.forget(url);
		this.frames.set(url, blob);
		this.bytes += blob.size;
		for (const oldest of this.frames.keys()) {
			if (this.bytes <= MAX_CACHE_BYTES && this.frames.size <= MAX_CACHED_FRAMES) break;
			this.forget(oldest);
		}
	}
}
