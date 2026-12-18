/** Stands in for the browser's EventSource; tests fire events by hand. */
export class FakeEventSource extends EventTarget {
  readonly CONNECTING = 0;
  readonly OPEN = 1;
  readonly CLOSED = 2;
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;

  emit(name: string, payload: unknown) {
    this.dispatchEvent(
      new MessageEvent(name, { data: JSON.stringify(payload) }),
    );
  }

  /** The stream drops; readyState is what the browser does next. */
  fail(readyState: number) {
    this.readyState = readyState;
    this.onerror?.();
  }
}
