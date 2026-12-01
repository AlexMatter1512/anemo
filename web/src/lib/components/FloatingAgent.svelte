<script lang="ts">
	import { tick } from 'svelte';
	import ArrowUpRight from '@lucide/svelte/icons/arrow-up-right';
	import MessageCircle from '@lucide/svelte/icons/message-circle';
	import X from '@lucide/svelte/icons/x';
	import { agentHref, getAgentChat } from '#lib/agent-chat.svelte.js';
	import { Button, buttonVariants } from '#lib/components/ui/button/index.js';

	let { projectId = '' }: { projectId?: string } = $props();
	const chat = getAgentChat();
	const fullHref = $derived(agentHref(chat.projectId || projectId, chat.currentChatId));
	let open = $state(false);
	let trigger = $state<HTMLButtonElement>();
	let panel = $state<HTMLElement>();

	async function toggle() {
		open = !open;
		if (open) {
			void chat.load();
			void chat.refreshCatalog();
		}
		await tick();
		if (open) panel?.focus();
		else trigger?.focus();
	}

	function keydown(event: KeyboardEvent) {
		if (!open || event.defaultPrevented || event.key !== 'Escape') return;
		event.preventDefault();
		void toggle();
	}
</script>

<svelte:window onkeydown={keydown} />

<aside class="pointer-events-none fixed right-3 bottom-3 z-30 grid justify-items-end gap-2 sm:right-6 sm:bottom-6" aria-label="Quick access to Agent">
	{#if open}
		<div
			id="floating-agent"
			bind:this={panel}
			role="dialog"
			aria-labelledby="floating-agent-title"
			tabindex="-1"
			class="pointer-events-auto max-h-[calc(100dvh-5rem)] w-[min(26rem,calc(100vw-1.5rem))] overflow-auto rounded-xl border bg-card shadow-lg focus:outline-none"
		>
			<header class="flex items-center justify-between gap-3 border-b px-4 py-3">
				<div class="min-w-0">
					<h2 id="floating-agent-title" class="text-sm font-semibold">Agent</h2>
					{#if chat.current}
						<p class="truncate text-xs text-muted-foreground" title={chat.current.title}>{chat.current.title || 'New chat'}</p>
					{/if}
				</div>
				<div class="flex items-center gap-1">
					<Button href={fullHref} variant="ghost" size="icon-sm" aria-label="Open full agent" onclick={() => (open = false)}>
						<ArrowUpRight aria-hidden="true" />
					</Button>
					<Button variant="ghost" size="icon-sm" aria-label="Close agent" onclick={toggle}>
						<X aria-hidden="true" />
					</Button>
				</div>
			</header>
			<div class="p-3 sm:p-4">
				{#if chat.current}
					{#await import('./AgentPanel.svelte')}
						<p role="status" class="text-sm text-muted-foreground">Loading conversation…</p>
					{:then { default: Panel }}
						<Panel compact />
					{:catch}
						<p role="alert" class="text-sm text-destructive">Couldn’t load the agent. Reload this page and try again.</p>
					{/await}
				{:else if chat.loading || chat.opening}
					<p role="status" class="text-sm text-muted-foreground">Loading conversation…</p>
				{:else}
					<div class="grid justify-items-start gap-3">
						<p class="text-sm text-muted-foreground">Start or open a conversation on the Agent page.</p>
						<Button href={fullHref} size="sm" onclick={() => (open = false)}>Open Agent</Button>
					</div>
				{/if}
			</div>
		</div>
	{/if}

	<button
		bind:this={trigger}
		type="button"
		class={buttonVariants({ class: 'pointer-events-auto rounded-full px-4 shadow-lg' })}
		aria-expanded={open}
		aria-controls={open ? 'floating-agent' : undefined}
		onclick={toggle}
	>
		<MessageCircle aria-hidden="true" /> Agent
	</button>
</aside>
