<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { legacyAgentHref } from '#lib/agent-chat.svelte.js';

	onMount(() => {
		const project = page.url.searchParams.get('project') ?? '';
		const chat = page.url.searchParams.get('chat') ?? '';
		let cancelled = false;
		void legacyAgentHref(project, chat).then((href) => {
			if (!cancelled) void goto(href, { replaceState: true });
		});
		return () => { cancelled = true; };
	});
</script>

<p class="p-4 text-sm text-muted-foreground" role="status">Opening Agent sidebar…</p>
