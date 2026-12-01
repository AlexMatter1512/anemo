<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import ArrowLeft from '@lucide/svelte/icons/arrow-left';
	import MessageCircle from '@lucide/svelte/icons/message-circle';
	import { agentHref, getAgentChat } from '#lib/agent-chat.svelte.js';
	import AgentPanel from '#lib/components/AgentPanel.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { settingsHref } from '#lib/settings.js';

	const chat = getAgentChat();
	const projectHref = $derived(chat.projectId
		? `${resolve('/')}?${new URLSearchParams({ project: chat.projectId })}`
		: resolve('/'));

	function changeProject(id: string) {
		chat.projectId = id;
		void goto(agentHref(id), { reset: false });
	}
</script>

<svelte:head>
	<title>Agent | Anemo Studio</title>
</svelte:head>

<div class="min-h-dvh bg-muted/30">
	<header class="border-b bg-background">
		<div class="mx-auto flex min-h-15 max-w-5xl items-center justify-between gap-3 px-4 sm:px-7">
			<Button href={projectHref} variant="ghost" size="sm">
				<ArrowLeft aria-hidden="true" /> {chat.projectId ? 'Back to project' : 'All projects'}
			</Button>
			<Button href={settingsHref()} variant="outline" size="sm">Settings</Button>
		</div>
	</header>
	<main class="mx-auto grid max-w-5xl gap-5 px-4 py-6 sm:px-7 sm:py-9">
		<h1 class="flex items-center gap-3 text-3xl font-semibold tracking-tight">
			<span class="grid size-9 place-items-center rounded-lg bg-primary/10 text-primary">
				<MessageCircle class="size-5" aria-hidden="true" />
			</span>
			Agent
		</h1>
		<div class="rounded-xl border bg-card p-4 sm:p-6">
			<AgentPanel {changeProject} />
		</div>
	</main>
</div>
