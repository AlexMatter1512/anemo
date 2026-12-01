<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { toggleMode } from 'mode-watcher';
	import Film from '@lucide/svelte/icons/film';
	import LogOut from '@lucide/svelte/icons/log-out';
	import Moon from '@lucide/svelte/icons/moon';
	import Sun from '@lucide/svelte/icons/sun';
	import AgentToggle from '#lib/components/AgentToggle.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { api, ApiError, errorText } from '#lib/domain.js';
	import { setSettingsUser, settingsHref, settingsSections, type SettingsUser } from '#lib/settings.js';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let user = $state<SettingsUser | null>(null);
	let loading = $state(true);
	let issue = $state('');
	let request: AbortController | undefined;
	const admin = $derived(user?.role === 'admin');
	const overview = $derived(page.route.id === '/settings');
	setSettingsUser(() => user);

	async function load() {
		request?.abort();
		const current = new AbortController();
		request = current;
		loading = true;
		issue = '';
		try {
			const signal = AbortSignal.any([current.signal, AbortSignal.timeout(10_000)]);
			user = await api<SettingsUser>('/settings', 'GET', undefined, signal);
		} catch (error) {
			if (current.signal.aborted) return;
			if (error instanceof ApiError && error.status === 401) {
				window.location.assign(`/auth/login?${new URLSearchParams({ next: page.url.pathname + page.url.search })}`);
				return;
			}
			issue = errorText(error);
		} finally {
			if (!current.signal.aborted) loading = false;
		}
	}

	onMount(() => {
		void load();
		return () => request?.abort();
	});
</script>

<div class="min-h-dvh bg-muted/30">
	<header class="border-b bg-background">
		<div class="mx-auto flex min-h-16 max-w-6xl items-center justify-between gap-3 px-4 sm:px-7">
			<a href={resolve('/')} class="flex min-w-0 items-center gap-2.5 rounded-md font-semibold tracking-tight">
				<span class="grid size-8 shrink-0 place-items-center rounded-md bg-primary text-primary-foreground">
					<Film class="size-4" aria-hidden="true" />
				</span>
				<span class="truncate">Anemo Studio</span>
			</a>
			<div class="flex min-w-0 items-center gap-2 sm:gap-3">
				{#if user}
					<span class="hidden max-w-40 truncate text-sm text-muted-foreground sm:inline" title={user.username}>
						{user.username}
					</span>
				{/if}
				<AgentToggle />
				<Button variant="outline" size="icon-sm" aria-label="Toggle color theme" onclick={toggleMode}>
					<Moon class="dark:hidden" aria-hidden="true" /><Sun class="hidden dark:inline" aria-hidden="true" />
				</Button>
				<form method="post" action="/auth/logout">
					<Button type="submit" variant="outline" size="sm">
						<LogOut aria-hidden="true" /> Sign out
					</Button>
				</form>
			</div>
		</div>
	</header>

	<div class={`mx-auto grid max-w-6xl gap-5 px-4 py-6 sm:px-7 sm:py-9 @3xl/workspace:gap-8 ${admin ? '@3xl/workspace:grid-cols-[12.5rem_minmax(0,1fr)]' : ''}`}>
		{#if admin}
			<nav aria-label="Settings navigation" class="flex flex-wrap gap-1 self-start rounded-xl border border-sidebar-border bg-sidebar p-1.5 text-sidebar-foreground @3xl/workspace:sticky @3xl/workspace:top-5 @3xl/workspace:flex-col @3xl/workspace:p-2">
				{#each settingsSections as { route, label, icon: Icon } (route)}
					<Button
						href={settingsHref(route)}
						variant="ghost"
						aria-current={page.route.id === route ? 'page' : undefined}
						class="h-9 flex-1 justify-center gap-1.5 px-2 text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground dark:hover:bg-sidebar-accent aria-[current=page]:bg-sidebar-accent aria-[current=page]:text-sidebar-primary @3xl/workspace:flex-none @3xl/workspace:justify-start @3xl/workspace:gap-2.5 @3xl/workspace:px-3"
					>
						<Icon aria-hidden="true" />
						{label}
					</Button>
				{/each}
			</nav>
		{/if}
		<main class="min-w-0">
			{#if loading}
				<p role="status" class="text-sm text-muted-foreground">Loading settings…</p>
			{:else if issue}
				<div class="flex flex-wrap items-center gap-3 rounded-xl border bg-card p-4 text-sm">
					<p role="alert" class="text-destructive">{issue}</p>
					<Button size="sm" variant="outline" onclick={load}>Retry</Button>
				</div>
			{:else if admin || overview}
				{@render children()}
			{:else}
				<h1 class="text-3xl font-semibold tracking-tight">Settings</h1>
				<p class="mt-2 text-sm text-muted-foreground">An administrator can manage this section.</p>
				<Button href={settingsHref()} size="sm" variant="outline" class="mt-4">Back to settings</Button>
			{/if}
		</main>
	</div>
</div>
