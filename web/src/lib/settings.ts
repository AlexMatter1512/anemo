import { resolve } from '$app/paths';
import { createContext } from 'svelte';
import Bot from '@lucide/svelte/icons/bot';
import Settings from '@lucide/svelte/icons/settings';
import Users from '@lucide/svelte/icons/users';

export type SettingsUser = { username: string; role: 'admin' | 'member' };

export const settingsSections = [
	{ route: '/settings', label: 'Overview', icon: Settings, description: '' },
	{ route: '/settings/agent', label: 'Agent providers', icon: Bot, description: 'Configure model providers, shared keys, and agent instructions.' },
	{ route: '/settings/team', label: 'Team', icon: Users, description: 'Invite teammates, manage agent access, and review activity.' }
] as const;

export function settingsHref(route: (typeof settingsSections)[number]['route'] = '/settings') {
	return `${resolve(route)}/`;
}

export const [getSettingsUser, setSettingsUser] = createContext<() => SettingsUser | null>();
