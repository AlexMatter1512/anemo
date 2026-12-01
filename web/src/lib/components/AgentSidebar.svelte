<script lang="ts">
	import { onMount } from 'svelte';
	import Bot from '@lucide/svelte/icons/bot';
	import History from '@lucide/svelte/icons/history';
	import Plus from '@lucide/svelte/icons/plus';
	import SlidersHorizontal from '@lucide/svelte/icons/sliders-horizontal';
	import X from '@lucide/svelte/icons/x';
	import { agentTools, getAgentChat } from '#lib/agent-chat.svelte.js';
	import { getAgentSidebar, maxAgentWidth, minAgentWidth } from '#lib/agent-sidebar.svelte.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import AgentPanel from './AgentPanel.svelte';

	let { viewport, overlay }: { viewport: number; overlay: boolean } = $props();
	const sidebar = getAgentSidebar();
	const chat = getAgentChat();
	const maxWidth = $derived(maxAgentWidth(viewport));
	const width = $derived(Math.min(sidebar.width, maxWidth));
	let panel = $state<HTMLElement>();
	let section = $state<'history' | 'tools'>();
	let dragStartX = 0;
	let dragStartWidth = 0;

	onMount(() => panel?.focus({ preventScroll: true }));

	function dismiss(event: KeyboardEvent) {
		if (event.key === 'Escape' && !event.defaultPrevented && (overlay || panel?.contains(document.activeElement))) {
			if (section) section = undefined;
			else sidebar.close();
		}
	}

	function resize(next: number) {
		sidebar.width = Math.min(maxWidth, Math.max(minAgentWidth, next));
	}

	function startResize(event: PointerEvent & { currentTarget: HTMLElement }) {
		if (event.button !== 0) return;
		dragStartX = event.clientX;
		dragStartWidth = width;
		event.currentTarget.setPointerCapture(event.pointerId);
	}

	function dragResize(event: PointerEvent & { currentTarget: HTMLElement }) {
		if (event.currentTarget.hasPointerCapture(event.pointerId)) resize(dragStartWidth + dragStartX - event.clientX);
	}

	function resizeWithKeys(event: KeyboardEvent) {
		switch (event.key) {
			case 'ArrowLeft': resize(width + 24); break;
			case 'ArrowRight': resize(width - 24); break;
			case 'Home': resize(minAgentWidth); break;
			case 'End': resize(maxWidth); break;
			default: return;
		}
		event.preventDefault();
	}

	function toggleSection(next: typeof section) {
		section = section === next ? undefined : next;
		if (section === 'history' && chat.loaded) void chat.refreshChats();
	}

	function startNew() {
		chat.startNew();
		section = undefined;
	}

	async function open(id: string) {
		if (await chat.open(id)) section = undefined;
	}

	function toggleTool(id: (typeof agentTools)[number]['id'], checked: boolean) {
		const selected = chat.active.enabledTools.filter((tool) => tool !== id);
		chat.active.enabledTools = checked ? [...selected, id] : selected;
	}

	function followEvidence() {
		if (overlay) sidebar.close(false);
	}
</script>

<svelte:window onkeydown={dismiss} />

<aside
	id="agent-sidebar"
	bind:this={panel}
	aria-labelledby="agent-sidebar-heading"
	tabindex="-1"
	class={[
		'z-30 flex h-dvh min-w-0 flex-col overflow-visible border-l bg-background outline-none',
		overlay ? 'fixed inset-0' : 'sticky top-0 shrink-0 self-start'
	]}
	style:width={overlay ? '100%' : `${width}px`}
>
	{#if !overlay}
		<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions (the adjustable ARIA separator needs pointer and keyboard input) -->
		<div
			role="separator"
			tabindex="0"
			aria-label="Resize Agent sidebar"
			aria-controls="agent-sidebar"
			aria-orientation="vertical"
			aria-valuemin={minAgentWidth}
			aria-valuemax={maxWidth}
			aria-valuenow={width}
			class="absolute inset-y-0 -left-1 z-10 w-2 cursor-col-resize touch-none select-none outline-none hover:bg-ring/25 focus-visible:bg-ring/50 active:bg-ring/50"
			onpointerdown={startResize}
			onpointermove={dragResize}
			onkeydown={resizeWithKeys}
		></div>
	{/if}

	<header class="flex h-16 shrink-0 items-center justify-between gap-2 border-b px-3">
		<div class="flex min-w-0 items-center gap-2">
			<span class="grid size-8 shrink-0 place-items-center rounded-lg border bg-primary/10 text-sidebar-primary" aria-hidden="true">
				<Bot class="size-4" />
			</span>
			<div class="min-w-0">
				<h2 id="agent-sidebar-heading" class="text-sm font-semibold">Agent</h2>
				{#if chat.current?.title}
					<p class="truncate text-xs text-muted-foreground" title={chat.current.title}>{chat.current.title}</p>
				{/if}
			</div>
		</div>
		<div class="flex shrink-0 items-center gap-0.5">
			<Button size="icon-sm" variant="ghost" aria-label="Chat history" title="Chat history" aria-expanded={section === 'history'} aria-controls={section === 'history' ? 'agent-history' : undefined} onclick={() => toggleSection('history')}>
				<History aria-hidden="true" />
			</Button>
			<Button size="icon-sm" variant="ghost" aria-label="New chat" title="New chat" onclick={startNew}>
				<Plus aria-hidden="true" />
			</Button>
			{#if !chat.active.readOnly}
				<Button size="icon-sm" variant="ghost" aria-label="Tool settings" title="Tool settings" aria-expanded={section === 'tools'} aria-controls={section === 'tools' ? 'agent-tools' : undefined} onclick={() => toggleSection('tools')}>
					<SlidersHorizontal aria-hidden="true" />
				</Button>
			{/if}
			<Button size="icon-sm" variant="ghost" aria-label="Close Agent" title="Close Agent" onclick={() => sidebar.close()}>
				<X aria-hidden="true" />
			</Button>
		</div>
	</header>

	{#if section === 'history'}
		<section id="agent-history" class="max-h-[min(40dvh,20rem)] shrink-0 overflow-y-auto overscroll-contain border-b bg-muted/35 p-3" aria-labelledby="agent-history-heading">
			<h3 id="agent-history-heading" class="mb-1.5 px-2 text-sm font-medium">Chat history</h3>
			{#if chat.chatsError}
				<p role="alert" class="px-2 text-xs text-destructive">{chat.chatsError}</p>
				<Button size="xs" variant="outline" class="mt-2" onclick={() => chat.load()}>Retry</Button>
			{:else if !chat.loaded}
				<p role="status" class="px-2 text-xs text-muted-foreground">Loading chats…</p>
			{:else if chat.chats.length}
				<ul>
					{#each chat.chats as item (item.id)}
						<li>
							<button type="button" class="block w-full min-w-0 rounded-md px-2 py-1.5 text-left hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring aria-[current=true]:bg-accent" aria-current={item.id === chat.currentChatId ? 'true' : undefined} onclick={() => void open(item.id)}>
								<span class="block truncate text-sm font-medium">{item.title || 'New chat'}</span>
									{#if item.can_continue === false}
										<span class="block truncate text-xs text-muted-foreground">{item.owner_name} · Read only</span>
									{/if}
							</button>
						</li>
					{/each}
				</ul>
			{:else}
				<p class="px-2 text-xs text-muted-foreground">Your chats will appear here.</p>
			{/if}
		</section>
	{:else if section === 'tools' && !chat.active.readOnly}
		<div id="agent-tools" class="max-h-[min(42dvh,18rem)] shrink-0 overflow-y-auto overscroll-contain border-b bg-muted/35 p-3">
			<fieldset disabled={chat.active.sending} class="space-y-2 disabled:opacity-65">
				<legend class="mb-1.5 text-sm font-medium">Allow Agent to use</legend>
				{#each agentTools as tool (tool.id)}
					<label class="flex items-center gap-2 text-sm">
						<input type="checkbox" class="size-4 accent-primary" checked={chat.active.enabledTools.includes(tool.id)} onchange={(event) => toggleTool(tool.id, event.currentTarget.checked)} />
						{tool.label}
					</label>
				{/each}
			</fieldset>
		</div>
	{/if}

	{#if chat.opening || (chat.loading && !chat.loaded)}
		<p role="status" class="px-4 py-4 text-sm text-muted-foreground">Opening conversation…</p>
	{:else}
		{#if chat.openError}
			<p role="alert" class="px-4 pt-3 text-xs text-destructive">{chat.openError}</p>
		{/if}
		<AgentPanel onFollowEvidence={followEvidence} />
	{/if}
</aside>
