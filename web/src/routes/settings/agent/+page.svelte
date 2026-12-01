<script lang="ts">
	import { onMount } from 'svelte';
	import { api, errorText } from '#lib/domain.js';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Input } from '#lib/components/ui/input/index.js';

	type ProviderId = 'openai' | 'gemini';
	type Provider = { id: ProviderId; label: string; has_key: boolean; models: string[]; round_limits: Record<string, number> };
	type Settings = {
		system_prompt: string;
		encryption_ready: boolean;
		max_models: number;
		default_round_limit: number;
		max_round_limit: number;
		providers: Provider[];
	};
	type ProviderDraft = Omit<Provider, 'models'> & {
		apiKey: string;
		saved: string[];
		selected: string[];
		savedRoundLimits: Record<string, number>;
		catalog: string[];
		search: string;
		discovering: boolean;
		discovered: boolean;
		discoveryError: string;
	};
	type Target = 'prompt' | ProviderId;
	type Mutation =
		| { action: 'save_prompt'; system_prompt: string }
		| { action: 'save_key'; provider: ProviderId; api_key: string }
		| { action: 'save_models'; provider: ProviderId; models: string[]; round_limits: Record<string, number> }
		| { action: 'remove_key'; provider: ProviderId };

	const settingsPath = '/settings/agent';
	const textareaClass =
		'border-input focus-visible:border-ring focus-visible:ring-ring/50 dark:bg-input/30 block w-full resize-y rounded-md border bg-transparent px-2.5 py-2 text-sm shadow-xs outline-none focus-visible:ring-3 disabled:opacity-50';

	let providers = $state<ProviderDraft[]>([]);
	let systemPrompt = $state('');
	let encryptionReady = $state(false);
	let maxModels = $state(0);
	let defaultRoundLimit = $state(5);
	let maxRoundLimit = $state(12);
	let loading = $state(true);
	let loadError = $state('');
	let pending = $state<Target | null>(null);
	let feedback = $state<{ target: Target; message: string; failed: boolean } | null>(null);

	onMount(() => {
		void load();
	});

	async function load() {
		loading = true;
		loadError = '';
		try {
			const settings = await api<Settings>(settingsPath);
			systemPrompt = settings.system_prompt;
			encryptionReady = settings.encryption_ready;
			maxModels = settings.max_models;
			defaultRoundLimit = settings.default_round_limit;
			maxRoundLimit = settings.max_round_limit;
			providers = settings.providers.map(({ id, label, has_key, models, round_limits }) => ({
				id,
				label,
				has_key,
				apiKey: '',
				saved: models,
				selected: [...models],
				round_limits: { ...round_limits },
				savedRoundLimits: round_limits,
				catalog: [],
				search: '',
				discovering: false,
				discovered: false,
				discoveryError: ''
			}));
			for (const provider of providers) {
				if (provider.has_key && encryptionReady) void discover(provider);
			}
		} catch (error) {
			loadError = errorText(error);
		} finally {
			loading = false;
		}
	}

	async function save(target: Target, body: Mutation, message: string) {
		if (pending) return null;
		pending = target;
		feedback = null;
		try {
			const result = await api<{ saved: true; models?: string[] }>(settingsPath, 'POST', body);
			feedback = { target, message, failed: false };
			return result;
		} catch (error) {
			feedback = { target, message: errorText(error), failed: true };
			return null;
		} finally {
			pending = null;
		}
	}

	async function savePrompt(event: SubmitEvent) {
		event.preventDefault();
		await save('prompt', { action: 'save_prompt', system_prompt: systemPrompt }, 'System prompt saved.');
	}

	async function saveKey(event: SubmitEvent, provider: ProviderDraft) {
		event.preventDefault();
		const key = provider.apiKey.trim();
		if (!key || provider.discovering) return;
		const saved = await save(
			provider.id,
			{ action: 'save_key', provider: provider.id, api_key: key },
			`${provider.label} API key saved.`
		);
		if (saved) {
			provider.has_key = true;
			provider.apiKey = '';
			provider.catalog = saved.models ?? [];
			provider.discovered = true;
			provider.discoveryError = '';
		}
	}

	async function removeKey(provider: ProviderDraft) {
		const saved = await save(
			provider.id,
			{ action: 'remove_key', provider: provider.id },
			`${provider.label} API key removed.`
		);
		if (saved) {
			provider.has_key = false;
			provider.apiKey = '';
			provider.catalog = [];
			provider.discovered = false;
			provider.discoveryError = '';
		}
	}

	async function discover(provider: ProviderDraft) {
		if (!provider.has_key || provider.discovering) return;
		provider.discovering = true;
		provider.discoveryError = '';
		try {
			const result = await api<{ models: string[] }>(`${settingsPath}/${provider.id}/models`);
			provider.catalog = result.models;
			provider.discovered = true;
		} catch (error) {
			provider.discoveryError = errorText(error);
		} finally {
			provider.discovering = false;
		}
	}

	function visibleModels(provider: ProviderDraft) {
		const search = provider.search.trim().toLowerCase();
		return [...new Set([...provider.catalog, ...provider.saved, ...provider.selected])]
			.filter((model) => model.toLowerCase().includes(search))
			.sort();
	}

	function updateSelection(provider: ProviderDraft, model: string, checked: boolean) {
		if (checked) {
			if (provider.selected.length < maxModels && !provider.selected.includes(model)) {
				provider.selected.push(model);
			}
		} else {
			provider.selected = provider.selected.filter((selected) => selected !== model);
		}
	}

	function hasModelChanges(provider: ProviderDraft) {
		return provider.saved.length !== provider.selected.length ||
			provider.selected.some((model) => !provider.saved.includes(model) ||
				provider.round_limits[model] !== provider.savedRoundLimits[model]);
	}

	function validRoundLimits(provider: ProviderDraft) {
		return provider.selected.every((model) => {
			const limit = provider.round_limits[model] ?? defaultRoundLimit;
			return Number.isInteger(limit) && limit >= 1 && limit <= maxRoundLimit;
		});
	}

	async function saveModels(provider: ProviderDraft) {
		if (!hasModelChanges(provider) || !validRoundLimits(provider) || provider.discovering) return;
		const roundLimits = Object.fromEntries(provider.selected.map((model) => [
			model, provider.round_limits[model] ?? defaultRoundLimit
		]));
		const saved = await save(
			provider.id,
			{ action: 'save_models', provider: provider.id, models: [...provider.selected], round_limits: roundLimits },
			`${provider.label} model settings saved.`
		);
		if (saved) {
			provider.saved = [...provider.selected];
			provider.round_limits = { ...roundLimits };
			provider.savedRoundLimits = roundLimits;
		}
	}
</script>

<svelte:head>
	<title>Agent providers | Anemo Studio</title>
</svelte:head>

{#snippet notice(target: Target)}
	{#if feedback?.target === target}
		{#if feedback.failed}
			<p role="alert" class="text-sm text-destructive">{feedback.message}</p>
		{:else}
			<p role="status" class="text-sm text-muted-foreground">{feedback.message}</p>
		{/if}
	{/if}
{/snippet}

<div class="grid gap-6">
	<header class="grid gap-2">
		<h1 class="text-3xl font-semibold tracking-tight">Agent providers</h1>
		<p class="text-sm text-muted-foreground">
			Configure the shared provider keys and models. Grant individual model access in Team.
		</p>
	</header>

	{#if loading}
		<p role="status" class="text-sm text-muted-foreground">Loading agent settings…</p>
	{:else if loadError}
		<Card.Root>
			<Card.Content class="flex flex-wrap items-center justify-between gap-3">
				<p role="alert" class="text-sm text-destructive">{loadError}</p>
				<Button variant="outline" size="sm" onclick={() => void load()}>Retry</Button>
			</Card.Content>
		</Card.Root>
	{:else}
		{#if !encryptionReady}
			<p role="status" class="rounded-md border bg-muted/50 p-3 text-sm text-muted-foreground">
				Set <code class="break-all font-mono text-foreground">STUDIO_AGENT_ENCRYPTION_KEY</code>
				on Studio to save provider API keys.
			</p>
		{/if}

		<Card.Root>
			<form class="grid gap-5" aria-labelledby="agent-system-prompt-heading" onsubmit={savePrompt}>
				<Card.Header>
					<Card.Title id="agent-system-prompt-heading" role="heading" aria-level={2}>System prompt</Card.Title>
					<Card.Description>Instructions shared by every agent conversation.</Card.Description>
				</Card.Header>
				<Card.Content class="grid gap-2">
					<label class="sr-only" for="agent-system-prompt">System prompt</label>
					<textarea
						id="agent-system-prompt"
						class={textareaClass}
						rows="5"
						maxlength="8000"
						bind:value={systemPrompt}
						disabled={pending !== null}
					></textarea>
					{@render notice('prompt')}
				</Card.Content>
				<Card.Footer>
					<Button type="submit" disabled={pending !== null}>
						{pending === 'prompt' ? 'Saving…' : 'Save system prompt'}
					</Button>
				</Card.Footer>
			</form>
		</Card.Root>

		<div class="grid gap-4 md:grid-cols-2">
			{#each providers as provider (provider.id)}
				<Card.Root class="grid grid-rows-[auto_1fr_auto]" aria-busy={pending === provider.id || provider.discovering}>
					<Card.Header>
						<Card.Title role="heading" aria-level={2}>{provider.label}</Card.Title>
						<Card.Action>
							<Badge variant={provider.has_key ? 'secondary' : 'outline'}>
								{provider.has_key ? 'Key saved' : 'No key'}
							</Badge>
						</Card.Action>
					</Card.Header>
					<Card.Content class="grid min-w-0 content-start gap-5">
						<form
							class="grid gap-3"
							aria-label={`${provider.label} API key`}
							onsubmit={(event) => saveKey(event, provider)}
						>
							<div class="grid gap-2">
								<label for={`${provider.id}-api-key`} class="text-sm font-medium">API key</label>
								<Input
									id={`${provider.id}-api-key`}
									type="password"
									autocomplete="new-password"
									spellcheck={false}
									maxlength={2048}
									bind:value={provider.apiKey}
									disabled={!encryptionReady || pending !== null}
									placeholder={provider.has_key ? 'Enter a replacement key' : 'Enter an API key'}
								/>
							</div>
							<div class="flex flex-wrap gap-2">
								<Button
									type="submit"
									size="sm"
									variant="outline"
									disabled={!encryptionReady || !provider.apiKey.trim() || pending !== null || provider.discovering}
								>Save key</Button>
								{#if provider.has_key}
									<Button
										type="button"
										size="sm"
										variant="ghost"
										onclick={() => void removeKey(provider)}
										disabled={pending !== null || provider.discovering}
									>Remove key</Button>
								{/if}
							</div>
						</form>
						<fieldset class="grid min-w-0 gap-2 rounded-md border p-3">
							<legend class="px-1 text-sm font-medium">Models</legend>
							<div class="flex items-center justify-between gap-2">
								<p class="text-xs text-muted-foreground">{provider.selected.length} of {maxModels} selected</p>
								<Button
									type="button"
									size="sm"
									variant="ghost"
									onclick={() => void discover(provider)}
									disabled={!provider.has_key || !encryptionReady || pending !== null || provider.discovering}
								>Refresh</Button>
							</div>
							{#if provider.discovering}
								<p role="status" class="text-xs text-muted-foreground">Loading models…</p>
							{:else if provider.discoveryError}
								<p role="alert" class="text-xs text-destructive">{provider.discoveryError}</p>
							{:else if !provider.has_key}
								<p class="text-xs text-muted-foreground">Save a key to fetch available models.</p>
							{/if}
							{#if provider.catalog.length || provider.saved.length || provider.selected.length}
								<label class="sr-only" for={`${provider.id}-search-models`}>Search {provider.label} models</label>
								<Input
									id={`${provider.id}-search-models`}
									type="search"
									bind:value={provider.search}
									placeholder="Find a model"
								/>
								<ul class="max-h-52 divide-y overflow-y-auto rounded-md border">
									{#each visibleModels(provider) as model (model)}
										{@const selected = provider.selected.includes(model)}
										<li class="flex flex-wrap items-center justify-between gap-x-2 px-2 py-1.5">
											<label class="flex min-w-0 items-start gap-2">
												<input
													type="checkbox"
													class="mt-1 size-4 shrink-0 accent-primary"
													checked={selected}
													disabled={pending !== null || (!selected && provider.selected.length >= maxModels)}
													onchange={(event) => updateSelection(provider, model, event.currentTarget.checked)}
												/>
												<span class="min-w-0 break-all text-sm">
													{model}
													{#if provider.discovered && !provider.catalog.includes(model)}
														<span class="block text-xs text-muted-foreground">Unavailable from provider</span>
													{/if}
												</span>
											</label>
											{#if selected}
												<label class="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
													Rounds
													<Input
														type="number"
														min={1}
														max={maxRoundLimit}
														value={provider.round_limits[model] ?? defaultRoundLimit}
														oninput={(event) => { provider.round_limits[model] = event.currentTarget.valueAsNumber; }}
														aria-label={`Maximum rounds for ${model}`}
														disabled={pending !== null}
														class="h-7 w-16"
													/>
												</label>
											{/if}
										</li>
									{:else}
										<li class="px-2 py-1.5 text-xs text-muted-foreground">No matching models.</li>
									{/each}
								</ul>
								{#if provider.selected.length}
									<p class="text-xs text-muted-foreground">Rounds include the final answer. Enter 1–{maxRoundLimit}.</p>
								{/if}
							{:else if provider.discovered && !provider.discovering && !provider.discoveryError}
								<p class="text-xs text-muted-foreground">The provider returned no models.</p>
							{/if}
						</fieldset>
						{@render notice(provider.id)}
					</Card.Content>
					<Card.Footer>
						<Button
							type="button"
							onclick={() => void saveModels(provider)}
							disabled={pending !== null || provider.discovering || !hasModelChanges(provider) || !validRoundLimits(provider)}
						>
							Save models
						</Button>
					</Card.Footer>
				</Card.Root>
			{/each}
		</div>
	{/if}
</div>
