<script lang="ts">
	import { api, media, type Job, type Label, type Mask } from '#lib/domain.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Progress } from '#lib/components/ui/progress/index.js';
	import FishRangeFields from './FishRangeFields.svelte';
	import { fishError, fishPath, frameBounds, type FishBuildDetail, type FishRange } from './fish-workflow.js';

	type Prompt = { frame: number; x: number; y: number; positive: boolean };
	type SamMode = 'preview' | 'propagate';
	type Tracking = { mode: SamMode; frame: number; revision: number; job: Job };
	type Result = { mask: Mask | null; observed_frames: number };

	let { build, frameCount, classes, onAdded, onClose }: {
		build: FishBuildDetail;
		frameCount: number;
		classes: Label[];
		onAdded: (next: FishBuildDetail) => void;
		onClose: () => void;
	} = $props();

	let range = $state<FishRange>({ scope: 'full' });
	let selected = $state(0);
	let prompts = $state<Prompt[]>([]);
	let include = $state(true);
	let tracking = $state.raw<Tracking | null>(null);
	let overlay = $state.raw<{ id: string; frame: number; result: Result } | null>(null);
	let observed = $state<number | null>(null);
	let error = $state('');
	let busy = $state(false);
	let species = $state('');
	let failedFrame = $state(-1);
	let base = $derived(fishPath(build.id) + '/sam');
	let intervals = $derived(build.intervals ?? []);
	let bounds = $derived(frameBounds(range, intervals, frameCount));
	let frame = $derived(bounds ? Math.min(bounds.last, Math.max(bounds.first, selected)) : 0);
	let points = $derived(prompts.filter((point) => bounds && point.frame >= bounds.first && point.frame <= bounds.last));
	let framePoints = $derived(points.filter((point) => point.frame === frame));
	let seeded = $derived(points.some((point) => point.positive));
	let runningId = $derived(tracking && ['queued', 'running'].includes(tracking.job.status) ? tracking.job.id : '');
	let completedId = $derived(tracking?.job.status === 'completed' ? tracking.job.id : '');
	let locked = $derived(busy || !!runningId);
	let mask = $derived(overlay && overlay.id === completedId && overlay.frame === frame ? overlay.result.mask : null);

	$effect(() => {
		const id = runningId;
		if (!id) return;
		const controller = new AbortController();
		let timer: ReturnType<typeof setTimeout> | undefined;
		async function poll() {
			try {
				const job = await api<Job>('/jobs/' + encodeURIComponent(id), 'GET', undefined, controller.signal);
				if (controller.signal.aborted || tracking?.job.id !== id) return;
				tracking = { ...tracking, job };
				if (job.status === 'failed') error = job.error || job.message;
				if (!['queued', 'running'].includes(job.status)) return;
			} catch (reason) {
				if (controller.signal.aborted) return;
				error = fishError(reason);
			}
			timer = setTimeout(poll, 1000);
		}
		void poll();
		return () => {
			controller.abort();
			clearTimeout(timer);
		};
	});

	$effect(() => {
		const id = completedId;
		const index = frame;
		const path = base;
		if (!id || (tracking?.mode === 'preview' && tracking.frame !== index)) return;
		const controller = new AbortController();
		void api<Result>(path + '/' + encodeURIComponent(id) + '/frames/' + index, 'GET', undefined, controller.signal)
			.then((result) => {
				if (controller.signal.aborted) return;
				overlay = { id, frame: index, result };
				observed = result.observed_frames;
			})
			.catch((reason) => {
				if (!controller.signal.aborted) error = fishError(reason);
			});
		return () => controller.abort();
	});

	function paintOverlay(element: HTMLCanvasElement) {
		const current = mask;
		if (!current) return;
		const [height, width] = current.size;
		const context = element.getContext('2d');
		if (!width || !height || !context) return;
		element.width = width;
		element.height = height;
		context.fillStyle = 'rgba(56, 189, 248, .48)';
		let offset = 0;
		for (const [index, length] of current.counts.entries()) {
			const end = offset + length;
			if (index % 2) {
				while (offset < end) {
					const x = offset % width;
					const span = Math.min(width - x, end - offset);
					context.fillRect(x, Math.floor(offset / width), span, 1);
					offset += span;
				}
			}
			offset = end;
		}
	}

	function resetResult() {
		tracking = null;
		overlay = null;
		observed = null;
		error = '';
	}

	function place(event: MouseEvent & { currentTarget: HTMLButtonElement }) {
		const box = event.currentTarget.getBoundingClientRect();
		const x = event.detail ? (event.clientX - box.left) / box.width : 0.5;
		const y = event.detail ? (event.clientY - box.top) / box.height : 0.5;
		prompts.push({ frame, x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)), positive: !seeded || include });
		resetResult();
	}

	function undo() {
		const index = prompts.findLastIndex((point) => point.frame === frame);
		if (index !== -1) prompts.splice(index, 1);
		resetResult();
	}

	async function request(operation: () => Promise<void>) {
		if (busy) return;
		busy = true;
		error = '';
		try {
			await operation();
		} catch (reason) {
			error = fishError(reason);
		} finally {
			busy = false;
		}
	}

	function run(mode: SamMode) {
		if (!bounds || !seeded || locked) return;
		const revision = build.revision;
		const index = frame;
		void request(async () => {
			const job = await api<Job>(base, 'POST', { revision, mode, frame: index, prompts: points, ...range });
			resetResult();
			tracking = { mode, frame: index, revision, job };
		});
	}

	function cancel() {
		if (!runningId) return;
		void request(async () => {
			await api('/jobs/' + encodeURIComponent(runningId) + '/cancel', 'POST');
			resetResult();
		});
	}

	function add() {
		if (!completedId || !observed || tracking?.mode !== 'propagate') return;
		const { revision } = tracking;
		void request(async () => {
			const label = species.trim();
			const next = await api<FishBuildDetail>(base + '/' + encodeURIComponent(completedId) + '/add', 'POST',
				{ revision, ...(label ? { species: label } : {}) });
			onAdded(next);
		});
	}
</script>

<section class="grid gap-4 border-t pt-4" aria-label="Add fish track with SAM 2">
	<div>
		<h3 class="font-semibold">Add track manually</h3>
		<p class="fish-quiet mt-1">Place Include points on the fish and Exclude points on nearby pixels before tracking it.</p>
	</div>
	<fieldset class="grid gap-3" disabled={locked}>
		<legend class="sr-only">Tracking range</legend>
		<FishRangeFields {intervals} {frameCount} {range} onRange={(next) => { range = next; resetResult(); }} />
	</fieldset>
	{#if bounds}
		<div class="grid gap-4 lg:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
			<div class="grid content-start gap-2">
				{#if failedFrame === frame}
					<p class="rounded-md border p-3 text-sm" role="status">The indexed image for this frame is unavailable.</p>
				{:else}
					{#key frame}
						<button type="button" class="relative block w-full overflow-hidden rounded-md border text-left disabled:cursor-not-allowed"
							disabled={locked}
							aria-label={'Place ' + ((!seeded || include) ? 'include' : 'exclude') + ' point on frame ' + (frame + 1)}
							onclick={place}>
							<img class="block w-full" src={media(build.video_id) + '/frames/' + frame}
								alt={'Video frame ' + (frame + 1)} onerror={() => (failedFrame = frame)} />
							{#if mask}
								<canvas {@attach paintOverlay} class="pointer-events-none absolute inset-0 size-full" aria-hidden="true"></canvas>
							{/if}
							{#each framePoints as point (point)}
								<span class={'pointer-events-none absolute size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow ' + (point.positive ? 'bg-sky-500' : 'bg-rose-500')}
									style:left={(point.x * 100) + '%'} style:top={(point.y * 100) + '%'}></span>
							{/each}
						</button>
					{/key}
				{/if}
				<label class="grid gap-1 text-sm">
					Frame {frame + 1} of {frameCount}
					<input type="range" class="w-full accent-sky-600" min={bounds.first} max={bounds.last}
						value={frame} oninput={(event) => (selected = event.currentTarget.valueAsNumber)} />
				</label>
				<div class="flex gap-2">
					<Button size="sm" variant="outline" disabled={frame <= bounds.first} onclick={() => (selected = frame - 1)}>Previous frame</Button>
					<Button size="sm" variant="outline" disabled={frame >= bounds.last} onclick={() => (selected = frame + 1)}>Next frame</Button>
				</div>
			</div>
			<div class="grid content-start gap-3">
				<div class="flex flex-wrap gap-2" role="group" aria-label="Point tool">
					<Button variant={include ? 'default' : 'outline'} aria-pressed={include} disabled={locked} onclick={() => (include = true)}>Include point</Button>
					<Button variant={include ? 'outline' : 'default'} aria-pressed={!include} disabled={!seeded || locked} onclick={() => (include = false)}>Exclude point</Button>
					<Button variant="ghost" disabled={!framePoints.length || locked} onclick={undo}>Undo last point</Button>
				</div>
				<div class="flex flex-wrap gap-2">
					<Button variant="outline" disabled={!seeded || locked} onclick={() => run('preview')}>Preview this frame</Button>
					<Button class="fish-primary" disabled={!seeded || locked} onclick={() => run('propagate')}>Track selected range</Button>
				</div>
				{#if runningId && tracking}
					<div class="grid gap-1">
						<p class="fish-quiet" role="status">{tracking.job.message || 'Tracking fish'}</p>
						<Progress max={1} value={tracking.job.progress} aria-label="SAM tracking progress" class="[&_[data-slot=progress-indicator]]:bg-sky-600" />
						<div><Button size="sm" variant="outline" disabled={busy} onclick={cancel}>Cancel tracking</Button></div>
					</div>
				{/if}
				{#if completedId && observed !== null}
					<p class="fish-quiet" role="status">{observed ? 'Mask found on ' + observed + (observed === 1 ? ' frame.' : ' frames.') : 'No fish mask found. Adjust the points and try again.'}</p>
				{/if}
				<label class="grid gap-1.5 text-sm font-medium">
					Species name (optional)
					<Input maxlength={140} list="fish-sam-classes" bind:value={species} disabled={locked} />
				</label>
				<datalist id="fish-sam-classes">
					{#each classes as label (label.id)}<option value={label.name}></option>{/each}
				</datalist>
			</div>
		</div>
	{/if}
	{#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}
	<div class="flex flex-wrap gap-2">
		<Button class="fish-primary" disabled={locked || !completedId || !observed || tracking?.mode !== 'propagate'} onclick={add}>Add track</Button>
		<Button variant="outline" disabled={locked} onclick={onClose}>Close</Button>
	</div>
</section>
