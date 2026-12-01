<script lang="ts">
	import { onMount } from 'svelte';
	import { api, errorText } from '#lib/domain.js';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Input } from '#lib/components/ui/input/index.js';

	type ProviderId = 'openai' | 'gemini';
	type Provider = { id: ProviderId; label: string; has_key: boolean; models: string[] };
	type Settings = { system_prompt: string; encryption_ready: boolean; providers: Provider[] };
	type ProviderDraft = Pick<Provider, 'id' | 'label' | 'has_key'> & {
		modelIds: string;
		apiKey: string;
	};
	type Target = 'prompt' | ProviderId;
	type Mutation =
		| { action: 'save_prompt'; system_prompt: string }
		| { action: 'save_provider'; provider: ProviderId; models: string; api_key: string }
		| { action: 'remove_key'; provider: ProviderId };

	const settingsPath = '/settings/agent';
	const textareaClass =
		'border-input focus-visible:border-ring focus-visible:ring-ring/50 dark:bg-input/30 block w-full resize-y rounded-md border bg-transparent px-2.5 py-2 text-sm shadow-xs outline-none focus-visible:ring-3 disabled:opacity-50';

	let providers = $state<ProviderDraft[]>([]);
	let systemPrompt = $state('');
	let encryptionReady = $state(false);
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
			providers = settings.providers.map(({ id, label, has_key, models }) => ({
				id,
				label,
				has_key,
				modelIds: models.join('\n'),
				apiKey: ''
			}));
		} catch (error) {
			loadError = errorText(error);
		} finally {
			loading = false;
		}
	}

	async function save(target: Target, body: Mutation, message: string) {
		if (pending) return false;
		pending = target;
		feedback = null;
		try {
			await api<{ saved: true }>(settingsPath, 'POST', body);
			feedback = { target, message, failed: false };
			return true;
		} catch (error) {
			feedback = { target, message: errorText(error), failed: true };
			return false;
		} finally {
			pending = null;
		}
	}

	async function savePrompt(event: SubmitEvent) {
		event.preventDefault();
		await save('prompt', { action: 'save_prompt', system_prompt: systemPrompt }, 'System prompt saved.');
	}

	async function saveProvider(event: SubmitEvent, provider: ProviderDraft) {
		event.preventDefault();
		const key = provider.apiKey.trim();
		const saved = await save(
			provider.id,
			{ action: 'save_provider', provider: provider.id, models: provider.modelIds, api_key: key },
			`${provider.label} settings saved.`
		);
		if (saved) {
			provider.has_key ||= Boolean(key);
			provider.apiKey = '';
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
				<Card.Root>
					<form
						class="grid h-full grid-rows-[auto_1fr_auto] gap-5"
						aria-labelledby={`${provider.id}-provider-heading`}
						onsubmit={(event) => saveProvider(event, provider)}
					>
						<Card.Header>
							<Card.Title id={`${provider.id}-provider-heading`} role="heading" aria-level={2}>
								{provider.label}
							</Card.Title>
							<Card.Action>
								<Badge variant={provider.has_key ? 'secondary' : 'outline'}>
									{provider.has_key ? 'Key saved' : 'No key'}
								</Badge>
							</Card.Action>
						</Card.Header>
						<Card.Content class="grid content-start gap-4">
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
									placeholder={provider.has_key ? 'Leave blank to keep saved key' : 'Enter an API key'}
								/>
							</div>
							<div class="grid gap-2">
								<label for={`${provider.id}-model-ids`} class="text-sm font-medium">Model IDs</label>
								<textarea
									id={`${provider.id}-model-ids`}
									aria-describedby={`${provider.id}-model-hint`}
									class={`${textareaClass} font-mono`}
									rows="4"
									spellcheck={false}
									bind:value={provider.modelIds}
									disabled={pending !== null}
								></textarea>
								<p id={`${provider.id}-model-hint`} class="text-xs text-muted-foreground">
									One exact model ID per line.
								</p>
							</div>
							{@render notice(provider.id)}
						</Card.Content>
						<Card.Footer class="flex-wrap gap-2">
							<Button type="submit" disabled={pending !== null}>
								{pending === provider.id ? 'Saving…' : `Save ${provider.label}`}
							</Button>
							{#if provider.has_key}
								<Button
									type="button"
									variant="outline"
									onclick={() => void removeKey(provider)}
									disabled={pending !== null}
								>Remove {provider.label} API key</Button>
							{/if}
						</Card.Footer>
					</form>
				</Card.Root>
			{/each}
		</div>
	{/if}
</div>
