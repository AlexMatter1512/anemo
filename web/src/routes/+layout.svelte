<script lang="ts">
	import './layout.css';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { ModeWatcher } from 'mode-watcher';
	import { AgentChat, setAgentChat } from '#lib/agent-chat.svelte.js';
	import FloatingAgent from '#lib/components/FloatingAgent.svelte';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	const chat = setAgentChat(new AgentChat());
	let mounted = $state(false);
	const projectId = $derived(mounted && page.route.id === '/' ? page.url.searchParams.get('project') ?? '' : '');

	onMount(() => {
		mounted = true;
		chat.resume();
	});
</script>

<ModeWatcher />
{@render children()}
{#if page.route.id !== '/agent' && !page.route.id?.startsWith('/settings')}
	<FloatingAgent {projectId} />
{/if}
