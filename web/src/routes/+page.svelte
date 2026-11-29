<script lang="ts">
	import { toggleMode } from 'mode-watcher';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	const createdDate = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeZone: 'UTC' });
</script>

<svelte:head>
	<title>Projects | Anemo Studio</title>
</svelte:head>

<div class="min-h-screen bg-muted/30">
	<header class="border-b bg-background">
		<div class="mx-auto flex h-16 max-w-4xl items-center justify-between gap-4 px-5 sm:px-8">
			<span class="font-semibold tracking-tight">Anemo Studio</span>
			<Button variant="outline" size="sm" onclick={toggleMode}>
				<span class="dark:hidden">Dark mode</span>
				<span class="hidden dark:inline">Light mode</span>
			</Button>
		</div>
	</header>

	<main class="mx-auto max-w-4xl px-5 py-10 sm:px-8 sm:py-14">
		<h1 class="mb-6 text-3xl font-semibold tracking-tight">Projects</h1>
		<div class="overflow-hidden rounded-xl border bg-card text-card-foreground shadow-xs">
			<Table.Root class="table-fixed" aria-label="Projects">
				<Table.Header class="bg-muted/50">
					<Table.Row>
						<Table.Head scope="col" class="px-4">Name</Table.Head>
						<Table.Head scope="col" class="w-36 px-4 text-right sm:w-44">Created</Table.Head>
					</Table.Row>
				</Table.Header>
				<Table.Body>
					{#if data.projects === null}
						<Table.Row>
							<Table.Cell colspan={2} class="px-4 py-6 whitespace-normal text-muted-foreground">
								Couldn’t load projects. Check that the API is running and reload.
							</Table.Cell>
						</Table.Row>
					{:else}
						{#each data.projects as project (project.id)}
							<Table.Row>
								<Table.Cell class="px-4 py-3 whitespace-normal wrap-break-word font-medium">
									{project.name}
								</Table.Cell>
								<Table.Cell class="px-4 py-3 text-right text-muted-foreground">
									<time datetime={project.created_at}>{createdDate.format(new Date(project.created_at))}</time>
								</Table.Cell>
							</Table.Row>
						{:else}
							<Table.Row>
								<Table.Cell colspan={2} class="px-4 py-6 text-muted-foreground">No projects yet.</Table.Cell>
							</Table.Row>
						{/each}
					{/if}
				</Table.Body>
			</Table.Root>
		</div>
	</main>
</div>
