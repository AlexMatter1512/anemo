import { createContext, onMount } from 'svelte';
import { api, type WorkerInventory } from '#lib/domain.js';

type WorkerAvailability = {
	readonly snapshot: WorkerInventory | null;
	readonly checked: boolean;
};

const [getWorkerAvailability, setWorkerAvailability] = createContext<WorkerAvailability>();
export { getWorkerAvailability };

export function provideWorkerAvailability() {
	let snapshot = $state.raw<WorkerInventory | null>(null);
	let checked = $state(false);
	setWorkerAvailability({
		get snapshot() { return snapshot; },
		get checked() { return checked; }
	});

	onMount(() => {
		const controller = new AbortController();
		let timer: ReturnType<typeof setTimeout>;

		async function poll() {
			try {
				const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
				const next = await api<WorkerInventory>('/workers', 'GET', undefined, signal);
				if (!controller.signal.aborted) snapshot = next;
			} catch {
				if (!controller.signal.aborted) snapshot = null;
			}
			if (!controller.signal.aborted) {
				checked = true;
				timer = setTimeout(poll, 5000);
			}
		}

		void poll();
		return () => {
			controller.abort();
			clearTimeout(timer);
		};
	});
}
