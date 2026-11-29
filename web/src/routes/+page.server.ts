import { ANEMO_API_URL } from '$app/env/private';
import type { PageServerLoad } from './$types';

type Project = {
	id: string;
	name: string;
	created_at: string;
};

export const load: PageServerLoad = async ({ fetch }) => {
	try {
		const response = await fetch(new URL('/api/projects', ANEMO_API_URL), {
			signal: AbortSignal.timeout(5_000)
		});
		if (!response.ok) return { projects: null };

		const projects: Project[] = await response.json();
		return { projects: Array.isArray(projects) ? projects : null };
	} catch {
		return { projects: null };
	}
};
