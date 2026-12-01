<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { agentHref } from '#lib/agent-chat.svelte.js';

	onMount(() => {
		const project = page.url.searchParams.get('project') ?? '';
		const chat = page.url.searchParams.get('chat') ?? '';
		void goto(agentHref(project, chat), { replaceState: true });
	});
</script>

<p class="p-4 text-sm text-muted-foreground" role="status">Opening Agent sidebar…</p>
