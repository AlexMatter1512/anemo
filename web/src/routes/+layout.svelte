<script lang="ts">
	import './layout.css';
	import { page } from '$app/state';
	import { ModeWatcher } from 'mode-watcher';
	import { AgentChat, setAgentChat } from '#lib/agent-chat.svelte.js';
	import FloatingAgent from '#lib/components/FloatingAgent.svelte';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	const chat = setAgentChat(new AgentChat());

	$effect(() => {
		const project = page.url.searchParams.get('project');
		if (project) chat.projectId = project;
	});
</script>

<ModeWatcher />
{@render children()}
{#if page.route.id !== '/agent' && !page.route.id?.startsWith('/settings')}
	<FloatingAgent />
{/if}
