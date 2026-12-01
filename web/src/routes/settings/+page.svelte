<script lang="ts">
	import ArrowUpRight from '@lucide/svelte/icons/arrow-up-right';
	import { getSettingsUser, settingsHref, settingsSections } from '#lib/settings.js';

	const settingsUser = getSettingsUser();
	const admin = $derived(settingsUser()?.role === 'admin');
</script>

<svelte:head>
	<title>Settings | Anemo Studio</title>
</svelte:head>

<h1 class="text-3xl font-semibold tracking-tight">Settings</h1>
{#if admin}
	<ul class="mt-6 grid gap-3 sm:grid-cols-2" aria-label="Settings sections">
		{#each settingsSections.slice(1) as { route, label, description, icon: Icon } (route)}
			<li>
				<a
					href={settingsHref(route)}
					class="group flex h-full gap-3 rounded-xl border bg-card p-4 outline-none transition-colors hover:border-primary/45 focus-visible:ring-2 focus-visible:ring-ring sm:p-5"
				>
					<span class="grid size-9 shrink-0 place-items-center rounded-lg border bg-muted/60 text-sidebar-primary">
						<Icon class="size-4" aria-hidden="true" />
					</span>
					<div class="min-w-0 flex-1">
						<h2 class="font-semibold">{label}</h2>
						<p class="mt-1 text-sm text-muted-foreground">{description}</p>
					</div>
					<ArrowUpRight class="size-4 shrink-0 text-muted-foreground group-hover:text-sidebar-primary" aria-hidden="true" />
				</a>
			</li>
		{/each}
	</ul>
{/if}
