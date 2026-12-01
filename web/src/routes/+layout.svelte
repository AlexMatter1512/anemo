<script lang="ts">
	import './layout.css';
	import { afterNavigate } from '$app/navigation';
	import { onMount } from 'svelte';
	import { ModeWatcher } from 'mode-watcher';
	import { AgentChat, setAgentChat } from '#lib/agent-chat.svelte.js';
	import { AgentSidebarState, dockBreakpoint, setAgentSidebar } from '#lib/agent-sidebar.svelte.js';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	const chat = setAgentChat(new AgentChat());
	const sidebar = setAgentSidebar(new AgentSidebarState(chat));
	let viewport = $state(dockBreakpoint);
	const overlay = $derived(viewport < dockBreakpoint);

	onMount(() => { chat.resume(); });

	afterNavigate(({ from, to }) => {
		if (!to || to.route.id !== '/' || to.url.searchParams.get('agent') !== '1') return;
		const project = to.url.searchParams.get('project') ?? '';
		const id = to.url.searchParams.get('chat') ?? '';
		if (from?.url.searchParams.get('agent') === '1' && from.url.searchParams.get('chat') === id
			&& (from.url.searchParams.get('project') ?? '') === project) return;
		void sidebar.show(project, id);
	});
</script>

<svelte:window bind:innerWidth={viewport} />

<ModeWatcher />
<div class="flex min-h-dvh min-w-0">
	<div class="@container/workspace min-w-0 flex-1" inert={sidebar.open && overlay}>
		{@render children()}
	</div>
	{#if sidebar.open}
		{#await import('#lib/components/AgentSidebar.svelte')}
			<p class="sr-only" role="status">Loading Agent…</p>
		{:then { default: Sidebar }}
			<Sidebar {viewport} {overlay} />
		{:catch}
			<div class="fixed inset-x-0 bottom-0 z-30 flex items-center justify-between gap-3 border-t bg-card p-3 text-sm">
				<p role="alert">Couldn’t load the Agent. Reload this page and try again.</p>
				<button type="button" class="rounded border px-2 py-1" onclick={() => sidebar.close()}>Dismiss</button>
			</div>
		{/await}
	{/if}
</div>
