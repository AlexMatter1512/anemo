<script lang="ts">
	import { tick } from 'svelte';
	import SvelteMarkdown, { buildUnsupportedHTML, excludeRenderersOnly } from '@humanspeak/svelte-markdown';
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import ArrowUpRight from '@lucide/svelte/icons/arrow-up-right';
	import Film from '@lucide/svelte/icons/film';
	import ListVideo from '@lucide/svelte/icons/list-video';
	import LoaderCircle from '@lucide/svelte/icons/loader-circle';
	import ScanLine from '@lucide/svelte/icons/scan-line';
	import Waves from '@lucide/svelte/icons/waves';
	import { Button } from '#lib/components/ui/button/index.js';
	import { agentHref, frameHref, getAgentChat, modelKey, providerName, type AgentCitation } from '#lib/agent-chat.svelte.js';
	import { clock } from '#lib/domain.js';
	import AgentActivity from './AgentActivity.svelte';

	let { compact = false, changeProject, onChatCreated }: {
		compact?: boolean;
		changeProject?: (id: string) => void;
		onChatCreated?: () => void;
	} = $props();

	const chat = getAgentChat();
	const conversation = $derived(chat.active);
	const project = $derived(chat.projects.find(({ id }) => id === chat.projectId));
	const model = $derived(chat.models.find((entry) => modelKey(entry) === chat.modelId));
	const remaining = $derived(Math.max(0, chat.dailyLimit - chat.usedToday));
	const canSend = $derived(Boolean(chat.loaded && project && model && remaining && conversation.loaded
		&& conversation.draft.trim() && !conversation.loading && !conversation.sending && !chat.opening && !chat.modelSaving));
	const lastTurn = $derived(conversation.turns.at(-1));
	const scrollKey = $derived([
		chat.currentChatId, lastTurn?.id, lastTurn?.status, conversation.sending
	].join(':'));
	const markdownRenderers = {
		...excludeRenderersOnly(['image']),
		html: buildUnsupportedHTML()
	};
	const starters = [
		{ icon: ScanLine, label: 'Find an octopus', prompt: 'When did an octopus show up?' },
		{ icon: ListVideo, label: 'Prioritize clips', prompt: 'Which clips are worth checking?' },
		{ icon: Waves, label: 'Find motion', prompt: 'Where is the most motion in this project?' }
	];
	const selectClass = 'h-8 min-w-0 w-full truncate rounded-md border bg-background px-2 text-xs font-medium text-foreground focus-visible:outline-2 focus-visible:outline-ring dark:bg-input/30';
	let history = $state<HTMLDivElement>();
	let input = $state<HTMLTextAreaElement>();
	let form = $state<HTMLFormElement>();

	$effect(() => {
		const active = conversation;
		if (active.sending || !active.turns.some((turn) => turn.status === 'running')) return;
		const timer = setInterval(() => { void active.load(true); }, 2000);
		return () => clearInterval(timer);
	});

	$effect(() => {
		const element = history;
		void scrollKey;
		if (element) element.scrollTop = element.scrollHeight;
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!canSend) return;
		const wasNew = !chat.currentChatId;
		await chat.send();
		if (wasNew && chat.currentChatId) onChatCreated?.();
	}

	function fillPrompt(prompt: string) {
		conversation.draft = prompt;
		void tick().then(() => input?.focus());
	}

	function evidenceHref(url: string, citations: AgentCitation[]) {
		const citation = citations.find(({ href }) => href === url);
		return citation ? frameHref(citation, chat.projectId) ?? '' : '';
	}

	function sendOnEnter(event: KeyboardEvent) {
		if (event.key !== 'Enter' || event.shiftKey || event.isComposing || !canSend) return;
		event.preventDefault();
		form?.requestSubmit();
	}

	async function changeModel(event: Event & { currentTarget: HTMLSelectElement }) {
		const select = event.currentTarget;
		if (!await chat.changeModel(select.value)) {
			select.value = model ? chat.modelId : '';
		}
	}
</script>

<div class={compact ? 'flex min-h-0 flex-col gap-3' : 'flex min-h-0 min-w-0 flex-1 flex-col'}>
	<div
		bind:this={history}
		role="log"
		aria-label="Agent conversation"
		class={compact
			? 'max-h-[min(19rem,44dvh)] min-h-24 overflow-y-auto overscroll-contain'
			: 'min-h-0 flex-1 overflow-y-auto overscroll-contain'}
	>
		<div class={compact ? 'space-y-4' : 'mx-auto space-y-6 w-full max-w-3xl px-4 py-6 sm:px-7 sm:py-9'}>
			{#each conversation.turns as turn (turn.id)}
				<div class="space-y-3">
					<p class="ml-auto w-fit max-w-[88%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-primary/10 px-4 py-2.5 text-sm wrap-break-word">
						{turn.prompt}
					</p>
					<div class={compact ? 'min-w-0 text-sm' : 'flex min-w-0 items-start gap-3 text-sm sm:gap-4'}>
						{#if !compact}
							<span class="mt-0.5 grid size-8 shrink-0 place-items-center rounded-lg border bg-background text-sidebar-primary" aria-hidden="true">
								<Film class="size-4" />
							</span>
						{/if}
						<div class="min-w-0 flex-1 space-y-1.5">
							<p class="text-xs font-medium text-muted-foreground">{providerName[turn.provider]} · {turn.model}</p>
							{#if turn.status === 'running'}
								<p role="status" class="flex items-center gap-2 text-sm text-muted-foreground">
									<LoaderCircle class="size-4 shrink-0 motion-safe:animate-spin" aria-hidden="true" />
									Working on this question…
								</p>
							{/if}
							<AgentActivity activity={turn.activity} running={turn.status === 'running'} />
							{#if turn.status === 'complete'}
								<div class="agent-markdown text-pretty leading-relaxed wrap-break-word">
									<SvelteMarkdown
										source={turn.answer}
										renderers={markdownRenderers}
										sanitizeUrl={(url, { type }) => type === 'link' ? evidenceHref(url, turn.citations) : ''}
									>
										{#snippet link({ href, children })}
											{#if href}
												<a class="font-medium text-primary underline underline-offset-2 dark:text-sidebar-primary" {href}>
													{@render children?.()}
												</a>
											{:else}
												{@render children?.()}
											{/if}
										{/snippet}
									</SvelteMarkdown>
								</div>
								{#if turn.citations.length}
									<ul class="mt-2 flex flex-wrap gap-1.5" aria-label="Video references">
										{#each turn.citations as citation, index (index)}
											{@const href = frameHref(citation, chat.projectId)}
											{#if href}
												<li>
													<a class="inline-flex items-center gap-1.5 rounded-md border bg-card px-2 py-1 text-xs text-primary hover:underline dark:text-sidebar-primary" {href}>
														<span>{citation.video_name} · {clock(citation.timestamp)} · Frame {citation.frame + 1}</span>
														<ArrowUpRight class="size-3 shrink-0" aria-hidden="true" />
													</a>
												</li>
											{/if}
										{/each}
									</ul>
								{/if}
							{:else if turn.status === 'failed'}
								<p class="text-muted-foreground">{turn.answer || 'This request failed.'}</p>
							{/if}
						</div>
					</div>
				</div>
			{:else}
				{#if conversation.loading}
					<p role="status" class="text-sm text-muted-foreground">Loading conversation…</p>
				{:else if compact}
					{#if chat.projectId}
						<p class="text-sm text-muted-foreground">Ask about this project’s videos.</p>
					{:else}
						<Button href={agentHref()} variant="outline" size="sm">Open Agent to choose a project</Button>
					{/if}
				{:else}
					<div class="mx-auto max-w-xl py-6 sm:py-14">
						<span class="mb-4 grid size-11 place-items-center rounded-xl border bg-primary/10 text-sidebar-primary" aria-hidden="true">
							<Film class="size-5" />
						</span>
						<h2 class="text-2xl font-semibold tracking-tight sm:text-3xl">Ask about your footage</h2>
						<p class="mt-2 max-w-md text-sm text-muted-foreground">
							Help find species, compare clips, or locate a moment you can inspect frame by frame.
						</p>
						<div class="mt-6 grid gap-2 sm:grid-cols-3">
							{#each starters as { icon: Icon, label, prompt } (label)}
								<button type="button" class="flex items-center gap-2 rounded-xl border bg-card px-3 py-2.5 text-left text-sm font-medium hover:border-primary/40 hover:bg-muted/40 focus-visible:outline-2 focus-visible:outline-ring sm:flex-col sm:items-start" onclick={() => fillPrompt(prompt)}>
									<Icon class="size-4 shrink-0 text-sidebar-primary" aria-hidden="true" />
									{label}
								</button>
							{/each}
						</div>
					</div>
				{/if}
			{/each}
			{#if conversation.historyError}
				<div class="flex flex-wrap items-center gap-2 text-sm">
					<p role="alert" class="text-destructive">{conversation.historyError}</p>
					<Button size="sm" variant="outline" onclick={() => conversation.load()}>Retry history</Button>
				</div>
			{/if}
		</div>
	</div>

	<div class={compact ? 'min-w-0' : 'mx-auto w-full max-w-3xl shrink-0 px-4 pb-4 sm:px-7 sm:pb-6'}>
		<form bind:this={form} onsubmit={submit} class="min-w-0 overflow-hidden rounded-xl border bg-card shadow-xs focus-within:ring-1 focus-within:ring-ring/40">
			<label class="block">
				<span class="sr-only">Your question</span>
				<textarea
					bind:this={input}
					bind:value={conversation.draft}
					rows={compact ? 2 : 3}
					maxlength={4000}
					placeholder="Ask about your videos"
					onkeydown={sendOnEnter}
					class="block w-full resize-none bg-transparent px-3 py-2.5 text-sm outline-none placeholder:text-muted-foreground"
				></textarea>
			</label>
			<div class="flex items-end gap-2 px-2.5 pb-2.5">
				{#if !compact}
					<div class="grid min-w-0 flex-1 grid-cols-2 gap-2">
						<label class="grid min-w-0 gap-1 text-xs text-muted-foreground">
							Project
							<select
								class={selectClass}
								value={project?.id ?? ''}
								onchange={(event) => changeProject?.(event.currentTarget.value)}
								disabled={conversation.sending || !chat.projects.length}
							>
								<option value="" disabled>{chat.loaded ? 'Select project' : 'Loading projects…'}</option>
								{#each chat.projects as entry (entry.id)}
									<option value={entry.id}>{entry.name}</option>
								{/each}
							</select>
						</label>
						<label class="grid min-w-0 gap-1 text-xs text-muted-foreground">
							Model
							<select
								class={selectClass}
								value={model ? chat.modelId : ''}
								onchange={changeModel}
								disabled={conversation.sending || chat.modelSaving || !chat.models.length}
							>
								{#if !chat.models.length || !model}
									<option value="" disabled>{chat.loaded ? 'Select model' : 'Loading models…'}</option>
								{/if}
								{#each chat.models as entry (modelKey(entry))}
									<option value={modelKey(entry)}>{providerName[entry.provider]} · {entry.model}</option>
								{/each}
							</select>
						</label>
					</div>
				{/if}
				<Button type="submit" size={compact ? 'icon-sm' : 'icon'} aria-label="Send" class="ml-auto rounded-lg" disabled={!canSend}>
					<ArrowUp aria-hidden="true" />
				</Button>
			</div>
		</form>

		{#if conversation.sendError || chat.modelSaveError}
			<p role="alert" class="mt-2 text-xs text-destructive">{conversation.sendError || chat.modelSaveError}</p>
		{:else if chat.projectError || chat.modelError}
			<div class="mt-2 flex flex-wrap items-center gap-2 text-xs">
				<p role="alert" class="text-destructive">{chat.projectError || chat.modelError}</p>
				<Button size="xs" variant="outline" onclick={() => chat.refreshCatalog()}>Retry</Button>
			</div>
		{:else if chat.loaded && !chat.projects.length}
			<p class="mt-2 text-xs text-muted-foreground">Create a project to start a conversation.</p>
		{:else if chat.loaded && !chat.models.length}
			<p class="mt-2 text-xs text-muted-foreground">Ask your admin to enable an agent model for your account.</p>
		{:else if compact && chat.loaded && chat.projectId && !model}
			<p class="mt-2 text-xs text-muted-foreground">
				This model is unavailable. <a class="font-medium underline" href={agentHref(chat.projectId, chat.currentChatId)}>Open Agent to choose another model.</a>
			</p>
		{:else if model}
			<div class="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-muted-foreground">
				<p>{chat.dailyLimit === 0 ? 'Agent requests are disabled for your account.' : `${remaining} of ${chat.dailyLimit} requests left today.`}</p>
				{#if !compact}<p>The selected provider may receive project details and frames needed to answer.</p>{/if}
			</div>
		{/if}
	</div>
</div>

<style>
	.agent-markdown :global(p + p) { margin-top: .5em; }
	.agent-markdown :global(ul) { list-style: disc; padding-inline-start: 1.4em; }
	.agent-markdown :global(ol) { list-style: decimal; padding-inline-start: 1.4em; }
	.agent-markdown :global(h1),
	.agent-markdown :global(h2),
	.agent-markdown :global(h3) { font-weight: 600; }
	.agent-markdown :global(pre) { overflow-x: auto; }
	.agent-markdown :global(table) { display: block; overflow-x: auto; }
	.agent-markdown :global(td),
	.agent-markdown :global(th) { border: 1px solid var(--border); padding: .2em .5em; }
</style>
