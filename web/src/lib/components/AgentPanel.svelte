<script lang="ts">
	import { tick } from 'svelte';
	import { Popover } from 'bits-ui';
	import SvelteMarkdown, { buildUnsupportedHTML, excludeRenderersOnly } from '@humanspeak/svelte-markdown';
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import ArrowUpRight from '@lucide/svelte/icons/arrow-up-right';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import Cpu from '@lucide/svelte/icons/cpu';
	import Film from '@lucide/svelte/icons/film';
	import ListVideo from '@lucide/svelte/icons/list-video';
	import LoaderCircle from '@lucide/svelte/icons/loader-circle';
	import ScanLine from '@lucide/svelte/icons/scan-line';
	import Waves from '@lucide/svelte/icons/waves';
	import { Button, buttonVariants } from '#lib/components/ui/button/index.js';
	import { frameHref, getAgentChat, modelKey, providerName, type AgentCitation } from '#lib/agent-chat.svelte.js';
	import { clock, readable } from '#lib/domain.js';
	import AgentActivity from './AgentActivity.svelte';

	let { onFollowEvidence }: {
		onFollowEvidence: () => void;
	} = $props();

	const chat = getAgentChat();
	const conversation = $derived(chat.active);
	const model = $derived(chat.models.find((entry) => modelKey(entry) === chat.modelId));
	const efforts = $derived(model?.reasoning_efforts ?? []);
	const remaining = $derived(Math.max(0, chat.dailyLimit - chat.usedToday));
	const lastTurn = $derived(conversation.turns.at(-1));
	const canSend = $derived(Boolean(chat.loaded && chat.projectId && model && remaining && conversation.loaded
		&& !conversation.readOnly && lastTurn?.status !== 'running' && conversation.draft.trim()
		&& !conversation.loading && !conversation.sending && !chat.opening && !chat.modelSaving));
	const scrollKey = $derived([
		chat.currentChatId, lastTurn?.id, lastTurn?.status, lastTurn?.answer.length, conversation.sending
	].join(':'));
	const markdownRenderers = {
		...excludeRenderersOnly(['image']),
		html: buildUnsupportedHTML()
	};
	const attachmentPreview = /^\/api\/agent\/chats\/([0-9a-f]{32})\/turns\/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\/attachments\/[0-2]\.jpg$/;
	const starters = [
		{ icon: ScanLine, label: 'Find an octopus', prompt: 'When did an octopus show up?' },
		{ icon: ListVideo, label: 'Prioritize clips', prompt: 'Which clips are worth checking?' },
		{ icon: Waves, label: 'Find motion', prompt: 'Where is the most motion in this project?' }
	];
	const selectClass = 'h-8 min-w-0 w-full truncate rounded-md border bg-background px-2 text-xs font-medium text-foreground focus-visible:outline-2 focus-visible:outline-ring dark:bg-input/30';
	let history = $state<HTMLDivElement>();
	let input = $state<HTMLTextAreaElement>();
	let form = $state<HTMLFormElement>();
	let shouldScroll = true;
	let previousTurn = '';

	$effect(() => {
		const active = conversation;
		if (active.sending || !active.turns.some((turn) => turn.status === 'running')) return;
		const timer = setInterval(() => { void active.load(true); }, 2000);
		return () => clearInterval(timer);
	});

	$effect(() => {
		const element = history;
		const turn = lastTurn?.id ?? '';
		if (previousTurn !== turn) shouldScroll = true;
		previousTurn = turn;
		void scrollKey;
		if (element && shouldScroll) element.scrollTop = element.scrollHeight;
	});

	function submit(event: SubmitEvent) {
		event.preventDefault();
		if (canSend) void chat.send();
	}

	function fillPrompt(prompt: string) {
		conversation.draft = prompt;
		void tick().then(() => input?.focus());
	}

	function evidenceHref(url: string, citations: AgentCitation[]) {
		const citation = citations.find(({ href }) => href === url);
		return citation ? frameHref(citation, chat.projectId) ?? '' : '';
	}

	function canPreviewAttachment(href: string, turnId: string) {
		const match = attachmentPreview.exec(href);
		return match?.[1] === chat.currentChatId && match?.[2] === turnId;
	}

	function followEvidence(event: MouseEvent) {
		if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) onFollowEvidence();
	}

	function trackScroll(event: Event & { currentTarget: HTMLDivElement }) {
		const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
		shouldScroll = scrollHeight - scrollTop - clientHeight < 48;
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

<div class="flex min-h-0 min-w-0 flex-1 flex-col">
	<div
		bind:this={history}
		role="log"
		aria-label="Agent conversation"
		class="min-h-0 flex-1 overflow-y-auto overscroll-contain"
		onscroll={trackScroll}
	>
		<div class="mx-auto w-full max-w-2xl space-y-5 px-4 py-5">
			{#each conversation.turns as turn (turn.id)}
				{@const attachments = turn.attachments?.filter(({ href }) => canPreviewAttachment(href, turn.id))}
				<div class="space-y-3">
					<div class="ml-auto w-fit max-w-[88%] space-y-2 rounded-2xl rounded-br-md bg-primary/10 px-4 py-2.5 text-sm">
						<p class="whitespace-pre-wrap wrap-break-word">{turn.prompt}</p>
						{#if attachments?.length}
							<ul class="flex flex-wrap gap-2" aria-label="Attached crops">
								{#each attachments as { href, label } (href)}
									<li class="w-20 min-w-0">
										<figure>
											<img
												src={href}
												alt={label}
												width="80"
												height="80"
												loading="lazy"
												decoding="async"
												class="size-20 rounded-lg border bg-background object-contain"
											/>
											<figcaption aria-hidden="true" class="mt-1 line-clamp-2 text-xs leading-tight text-muted-foreground wrap-break-word" title={label}>{label}</figcaption>
										</figure>
									</li>
								{/each}
							</ul>
						{/if}
					</div>
					<div class="flex min-w-0 items-start gap-2.5 text-sm">
						<span class="mt-0.5 grid size-7 shrink-0 place-items-center rounded-lg border bg-background text-sidebar-primary" aria-hidden="true">
							<Film class="size-3.5" />
						</span>
						<div class="min-w-0 flex-1 space-y-1.5">
							<p class="text-xs font-medium text-muted-foreground">{providerName[turn.provider]} · {turn.model}</p>
							{#if turn.status === 'running'}
								<p role="status" class="flex items-center gap-2 text-sm text-muted-foreground">
									<LoaderCircle class="size-4 shrink-0 motion-safe:animate-spin" aria-hidden="true" />
									{turn.answer ? 'Responding…' : 'Working on this question…'}
								</p>
							{/if}
							<AgentActivity activity={turn.activity} running={turn.status === 'running'} />
							{#if turn.status === 'complete' || (turn.status === 'running' && turn.answer)}
								<div class="agent-markdown text-pretty leading-relaxed wrap-break-word">
									<SvelteMarkdown
										source={turn.answer}
										renderers={markdownRenderers}
										sanitizeUrl={(url, { type }) => type === 'link' ? evidenceHref(url, turn.citations) : ''}
									>
										{#snippet link({ href, children })}
											{#if href}
												<a class="font-medium text-primary underline underline-offset-2 dark:text-sidebar-primary" {href} onclick={followEvidence}>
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
													<a class="inline-flex items-center gap-1.5 rounded-md border bg-card px-2 py-1 text-xs text-primary hover:underline dark:text-sidebar-primary" {href} onclick={followEvidence}>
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
				{:else if conversation.readOnly}
					<p class="text-sm text-muted-foreground">No messages yet.</p>
				{:else}
					<div class="mx-auto max-w-xl py-5">
						<span class="mb-4 grid size-11 place-items-center rounded-xl border bg-primary/10 text-sidebar-primary" aria-hidden="true">
							<Film class="size-5" />
						</span>
						<h3 class="text-xl font-semibold tracking-tight">Ask about your footage</h3>
						<p class="mt-2 max-w-md text-sm text-muted-foreground">
							Help find species, compare clips, or locate a moment you can inspect frame by frame.
						</p>
						<div class="mt-4 grid gap-2">
							{#each starters as { icon: Icon, label, prompt } (label)}
								<button type="button" class="flex items-center gap-2 rounded-xl border bg-card px-3 py-2.5 text-left text-sm font-medium hover:border-primary/40 hover:bg-muted/40 focus-visible:outline-2 focus-visible:outline-ring" onclick={() => fillPrompt(prompt)}>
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

	{#if conversation.readOnly}
		<p class="shrink-0 border-t px-4 py-3 text-xs text-muted-foreground">Read-only chat from {conversation.summary?.owner_name}.</p>
	{:else}
	<div class="mx-auto w-full max-w-2xl shrink-0 px-3 pb-3">
		<form bind:this={form} onsubmit={submit} class="min-w-0 rounded-xl border bg-card shadow-xs focus-within:ring-1 focus-within:ring-ring/40">
			<label class="block">
				<span class="sr-only">Your question</span>
				<textarea
					bind:this={input}
					bind:value={conversation.draft}
					rows="3"
					maxlength={4000}
					placeholder="Ask about your videos"
					onkeydown={sendOnEnter}
					class="block w-full resize-none bg-transparent px-3 py-2.5 text-sm outline-none placeholder:text-muted-foreground"
				></textarea>
			</label>
			<div class="flex items-center justify-between gap-2 px-2.5 pb-2.5">
				<Popover.Root>
					<Popover.Trigger
						class={buttonVariants({ variant: 'outline', size: 'sm', class: 'min-w-0 max-w-[80%] px-2 text-xs' })}
						aria-label="Model and thinking effort"
						disabled={conversation.sending || !chat.models.length}
					>
						<Cpu class="shrink-0" aria-hidden="true" />
						<span class="truncate" title={model?.model}>{model?.model ?? 'Select model'}</span>
						<ChevronDown class="shrink-0 opacity-65" aria-hidden="true" />
					</Popover.Trigger>
					<Popover.Portal>
						<Popover.Content side="top" align="end" sideOffset={8} class="z-40 grid w-64 max-w-[calc(100vw-1.5rem)] gap-3 rounded-xl border bg-popover p-3 text-popover-foreground shadow-lg" aria-label="Model settings">
							<label class="grid gap-1 text-xs font-medium">
								Model
								<select class={selectClass} value={model ? chat.modelId : ''} onchange={changeModel} disabled={conversation.sending || chat.modelSaving}>
									{#if !model}<option value="" disabled>Select model</option>{/if}
									{#each chat.models as entry (modelKey(entry))}
										<option value={modelKey(entry)}>{providerName[entry.provider]} · {entry.model}</option>
									{/each}
								</select>
							</label>
							{#if efforts.length}
								<label class="grid gap-1 text-xs font-medium">
									Thinking effort
									<select class={selectClass} bind:value={conversation.reasoningEffort} disabled={conversation.sending || chat.modelSaving}>
										<option value="">Default</option>
										{#each efforts as effort (effort)}
											<option value={effort}>{readable(effort)}</option>
										{/each}
									</select>
								</label>
							{/if}
						</Popover.Content>
					</Popover.Portal>
				</Popover.Root>
				<Button type="submit" size="icon-sm" aria-label="Send" class="shrink-0 rounded-lg" disabled={!canSend}>
					<ArrowUp aria-hidden="true" />
				</Button>
			</div>
		</form>

		{#if conversation.sendError || chat.modelSaveError}
			<p role="alert" class="mt-2 text-xs text-destructive">{conversation.sendError || chat.modelSaveError}</p>
		{:else if chat.modelError}
			<div class="mt-2 flex flex-wrap items-center gap-2 text-xs">
				<p role="alert" class="text-destructive">{chat.modelError}</p>
				<Button size="xs" variant="outline" onclick={() => chat.refreshCatalog()}>Retry</Button>
			</div>
		{:else if chat.loaded && !chat.models.length}
			<p class="mt-2 text-xs text-muted-foreground">Ask your admin to enable an agent model for your account.</p>
		{:else if chat.loaded && chat.projectId && !model}
			<p class="mt-2 text-xs text-muted-foreground">Choose an available model to continue.</p>
		{:else if model}
			<div class="mt-2 space-y-0.5 text-xs text-muted-foreground">
				<p>{chat.dailyLimit === 0 ? 'Agent requests are disabled for your account.' : `${remaining} of ${chat.dailyLimit} requests left today.`}</p>
				<p>The provider may receive project details and frames needed to answer.</p>
			</div>
		{/if}
	</div>
	{/if}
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
