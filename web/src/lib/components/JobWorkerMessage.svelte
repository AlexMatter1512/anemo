<script lang="ts">
	import { type Job } from '#lib/domain.js';
	import { getWorkerAvailability } from '#lib/worker-availability.svelte.js';

	let { job, class: className = 'text-sm' }: {
		job: Pick<Job, 'status' | 'message' | 'worker_roles'>;
		class?: string;
	} = $props();

	const availability = getWorkerAvailability();
	const roles = $derived(job.worker_roles ?? []);
	const counts = $derived(roles.map((role) => availability.snapshot?.[role]));
	const offline = $derived(job.status === 'queued' && counts.includes(0));
	const message = $derived.by(() => {
		if (job.status !== 'queued' || !roles.length) return job.message;
		if (offline) return 'No active worker for this kind of job';
		if (!availability.checked) return 'Checking worker availability…';
		if (counts.some((count) => count == null)) return 'Worker availability unknown';
		const busy = availability.snapshot?.busy;
		const next = roles.find((role) => role !== 'control');
		if ((roles.includes('control') && busy?.control) || (next && busy?.[next])) return 'Waiting for a worker';
		return job.message || 'Queued';
	});
</script>

{#if message}
	<p role="status" class={[className, offline ? 'text-destructive' : 'text-muted-foreground']}>{message}</p>
{/if}
