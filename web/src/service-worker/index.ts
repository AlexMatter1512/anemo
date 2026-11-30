import { version } from '$app/env';
import { assets, immutable, prerendered } from '$app/manifest';
import { self } from '$app/service-worker';

const cachePrefix = 'anemo-shell-';
const cacheName = `${cachePrefix}${version}`;

function isApiPath(pathname: string) {
	return pathname === '/api' || pathname.startsWith('/api/');
}

const shellPaths = new Set(
	[...immutable, ...assets, ...prerendered]
		.map(({ path }) => new URL(path, self.registration.scope).pathname)
		.filter((pathname) => !isApiPath(pathname))
);

self.addEventListener('install', (event) => {
	event.waitUntil(
		caches.open(cacheName).then((cache) =>
			cache.addAll([...shellPaths].map((path) => new Request(path, { cache: 'reload' })))
		)
	);
});

self.addEventListener('activate', (event) => {
	async function activate() {
		const names = await caches.keys();
		await Promise.all(
			names
				.filter((name) => name.startsWith(cachePrefix) && name !== cacheName)
				.map((name) => caches.delete(name))
		);
		await self.clients.claim();
	}

	event.waitUntil(activate());
});

self.addEventListener('fetch', (event) => {
	const { request } = event;
	if (request.method !== 'GET') return;

	const { origin, pathname } = new URL(request.url);
	if (origin !== self.location.origin || isApiPath(pathname) || !shellPaths.has(pathname)) return;

	const cached = () => caches.match(pathname, { cacheName });
	if (request.mode === 'navigate') {
		event.respondWith(fetch(request).catch(async () => (await cached()) ?? Response.error()));
		return;
	}

	event.respondWith(cached().then((response) => response ?? fetch(request)));
});
