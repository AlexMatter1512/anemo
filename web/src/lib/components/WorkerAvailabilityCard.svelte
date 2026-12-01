<script lang="ts">
	import * as Card from '#lib/components/ui/card/index.js';
	import { getWorkerAvailability } from '#lib/worker-availability.svelte.js';

	const availability = getWorkerAvailability();
	const roles = [
		{ role: 'cpu', label: 'CPU' },
		{ role: 'ml', label: 'ML' }
	] as const;
</script>

<Card.Root size="sm" class="mb-5">
	<Card.Header>
		<Card.Title><h2>Active workers</h2></Card.Title>
	</Card.Header>
	<Card.Content>
		<dl class="flex flex-wrap gap-8">
			{#each roles as { role, label } (role)}
				<div>
					<dt class="text-xs text-muted-foreground">{label}</dt>
					<dd class="text-2xl font-semibold tabular-nums">{availability.snapshot?.[role] ?? '—'}</dd>
				</div>
			{/each}
		</dl>
		{#if !availability.checked}
			<p role="status" class="mt-2 text-sm text-muted-foreground">Checking worker availability…</p>
		{:else if roles.some(({ role }) => availability.snapshot?.[role] == null)}
			<p role="status" class="mt-2 text-sm text-muted-foreground">Worker availability unknown.</p>
		{/if}
	</Card.Content>
</Card.Root>
