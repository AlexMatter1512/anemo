export class VideoScrubSeek {
	private target: { element: HTMLVideoElement; time: number } | undefined;
	private requestedTime: number | undefined;
	private animation: number | undefined;

	constructor(private readonly present: (element: HTMLVideoElement, time: number) => void) {}

	move(element: HTMLVideoElement, time: number) {
		const first = this.target?.element !== element;
		if (first) this.cancel();
		this.target = { element, time };
		if (first && !element.seeking) this.seekLatest();
		else this.schedule();
	}

	seeked(element: HTMLVideoElement) {
		if (this.target?.element !== element) return;
		this.present(element, element.currentTime);
		this.schedule();
	}

	cancel() {
		if (this.animation !== undefined) cancelAnimationFrame(this.animation);
		this.animation = undefined;
		this.target = undefined;
		this.requestedTime = undefined;
	}

	private schedule() {
		if (this.animation !== undefined || !this.target || this.target.element.seeking
			|| this.requestedTime === this.target.time) return;
		// Keep one decoder seek in flight and skip intermediate pointer positions.
		this.animation = requestAnimationFrame(() => {
			this.animation = undefined;
			this.seekLatest();
		});
	}

	private seekLatest() {
		if (!this.target || this.target.element.seeking || this.requestedTime === this.target.time) return;
		const { element, time } = this.target;
		this.requestedTime = time;
		if (element.currentTime === time) this.present(element, time);
		else element.currentTime = time;
	}
}
