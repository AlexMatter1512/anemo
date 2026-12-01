<script lang="ts">
	import { afterNavigate, goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import ArrowLeft from '@lucide/svelte/icons/arrow-left';
	import MessageSquare from '@lucide/svelte/icons/message-square';
	import PanelLeftClose from '@lucide/svelte/icons/panel-left-close';
	import PanelLeftOpen from '@lucide/svelte/icons/panel-left-open';
	import Plus from '@lucide/svelte/icons/plus';
	import { agentHref, getAgentChat } from '#lib/agent-chat.svelte.js';
	import AgentPanel from '#lib/components/AgentPanel.svelte';
	import { Button, buttonVariants } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { settingsHref } from '#lib/settings.js';

	const chat = getAgentChat();
	const projectHref = $derived(chat.projectId
		? `${resolve('/')}?${new URLSearchParams({ project: chat.projectId })}`
		: resolve('/'));
	let desktopHistory = $state(true);
	let mobileHistory = $state(false);

	afterNavigate(({ from, to }) => {
		if (!to || to.route.id !== '/agent') return;
		const chatId = to.url.searchParams.get('chat');
		const projectId = to.url.searchParams.get('project');
		if (chatId && (chat.currentChatId !== chatId || chat.opening)) void chat.open(chatId);
		else if (!chatId && projectId && (chat.projectId !== projectId || chat.opening)) chat.startNew(projectId);
		if (from?.route.id !== '/agent' && chat.loaded) void chat.refreshCatalog();
		void chat.load();
	});

	function startNew() {
		chat.startNew(chat.projectId);
		mobileHistory = false;
		void goto(agentHref(chat.projectId), { reset: false });
	}

	function changeProject(id: string) {
		const draft = chat.currentChatId ? '' : chat.active.draft;
		chat.startNew(id);
		chat.active.draft = draft;
		void goto(agentHref(id), { reset: false });
	}

	function bookmarkChat() {
		if (page.route.id !== '/agent' || page.url.searchParams.has('chat') || !chat.currentChatId) return;
		void goto(agentHref(chat.projectId, chat.currentChatId), { replace: true, reset: false });
	}
</script>

<svelte:head>
	<title>Agent | Anemo Studio</title>
</svelte:head>

{#snippet historyNavigation()}
	<div class="flex min-h-0 flex-1 flex-col gap-5">
		<Button onclick={startNew} variant="outline" class="w-full justify-start gap-2 bg-background shadow-xs" disabled={!chat.loaded || chat.opening}>
			<Plus aria-hidden="true" /> New chat
		</Button>
		<nav aria-label="Chat history" class="flex min-h-0 flex-1 flex-col">
			<h2 class="px-2 text-xs font-medium text-muted-foreground">Chat history</h2>
			{#if chat.chatsError}
				<p role="alert" class="px-2 pt-2 text-xs text-destructive">{chat.chatsError}</p>
				<Button size="sm" variant="ghost" class="w-fit" onclick={() => chat.load()}>Retry history</Button>
			{:else if !chat.loaded}
				<p role="status" class="px-2 pt-2 text-xs text-muted-foreground">Loading chats…</p>
			{:else if !chat.chats.length}
				<p class="px-2 pt-2 text-xs text-muted-foreground">Saved chats will appear here.</p>
			{:else}
				<ul class="mt-2 min-h-0 space-y-0.5 overflow-y-auto overscroll-contain">
					{#each chat.chats as item (item.id)}
						<li>
							<a
								href={agentHref(item.project_id, item.id)}
								aria-current={chat.currentChatId === item.id ? 'page' : undefined}
								onclick={() => (mobileHistory = false)}
								class="flex items-start gap-2.5 rounded-lg px-2.5 py-2 outline-none hover:bg-sidebar-accent focus-visible:ring-2 focus-visible:ring-sidebar-ring aria-[current=page]:bg-sidebar-accent"
							>
								<MessageSquare class="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
								<span class="grid min-w-0 flex-1 gap-0.5">
									<span class="truncate text-sm font-medium">{item.title || 'New chat'}</span>
									<span class="truncate text-xs text-muted-foreground">{item.project_name}</span>
								</span>
							</a>
						</li>
					{/each}
				</ul>
			{/if}
		</nav>
	</div>
{/snippet}

<div class="flex h-dvh flex-col overflow-hidden bg-background">
	<header class="shrink-0 border-b bg-background">
		<div class="flex min-h-14 items-center justify-between gap-2 px-3 sm:px-5">
			<div class="flex min-w-0 items-center gap-2.5">
				<Button
					variant="ghost"
					size="icon-sm"
					class="hidden md:inline-flex"
					aria-label={desktopHistory ? 'Hide chat history' : 'Show chat history'}
					aria-expanded={desktopHistory}
					aria-controls={desktopHistory ? 'agent-desktop-history' : undefined}
					onclick={() => (desktopHistory = !desktopHistory)}
				>
					{#if desktopHistory}<PanelLeftClose aria-hidden="true" />{:else}<PanelLeftOpen aria-hidden="true" />{/if}
				</Button>
				<Dialog.Root bind:open={mobileHistory}>
					<Dialog.Trigger class={buttonVariants({ variant: 'ghost', size: 'icon-sm', class: 'md:hidden' })} aria-label="Open chat history">
						<PanelLeftOpen aria-hidden="true" />
					</Dialog.Trigger>
					<Dialog.Content class="top-0 bottom-0 left-0 flex w-[min(20rem,85vw)] max-w-none translate-x-0 translate-y-0 flex-col gap-4 rounded-none border-r bg-sidebar p-4 text-sidebar-foreground sm:max-w-none">
						<Dialog.Title class="pr-10">Agent</Dialog.Title>
						<Dialog.Description class="sr-only">Choose a saved chat or start a new one.</Dialog.Description>
						{@render historyNavigation()}
					</Dialog.Content>
				</Dialog.Root>
				<h1 class="truncate text-base font-semibold">Agent</h1>
				<Button
					variant="ghost"
					size="icon-sm"
					class={desktopHistory ? 'md:hidden' : ''}
					aria-label="New chat"
					onclick={startNew}
					disabled={!chat.loaded || chat.opening}
				>
					<Plus aria-hidden="true" />
				</Button>
			</div>
			<div class="flex items-center gap-1.5 sm:gap-2">
				<Button href={projectHref} variant="ghost" size="sm" aria-label={chat.projectId ? 'Back to project' : 'All projects'}>
					<ArrowLeft aria-hidden="true" /> <span class="hidden sm:inline">{chat.projectId ? 'Back to project' : 'All projects'}</span>
				</Button>
				<Button href={settingsHref()} variant="outline" size="sm">Settings</Button>
			</div>
		</div>
	</header>

	<div class="flex min-h-0 flex-1">
		{#if desktopHistory}
			<aside id="agent-desktop-history" class="hidden w-64 shrink-0 flex-col border-r border-sidebar-border bg-sidebar p-3 text-sidebar-foreground md:flex" aria-label="Agent sidebar">
				{@render historyNavigation()}
			</aside>
		{/if}

		<main class="flex min-h-0 min-w-0 flex-1 flex-col">
			{#if chat.opening}
				<p role="status" class="m-5 text-sm text-muted-foreground">Loading chat…</p>
			{:else if chat.openError}
				<div class="mx-auto my-6 flex w-full max-w-3xl flex-wrap items-center gap-2 px-4 sm:px-7">
					<p role="alert" class="text-sm text-destructive">{chat.openError}</p>
					<Button onclick={startNew} size="sm" variant="outline">Start a new chat</Button>
				</div>
			{:else}
				<AgentPanel {changeProject} onChatCreated={bookmarkChat} />
			{/if}
		</main>
	</div>
</div>
