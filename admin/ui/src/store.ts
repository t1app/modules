import { useSyncExternalStore } from 'react'

/** A value outside React's tree, so that only what reads it is drawn again. */
export class Store<T> {
  #value: T
  #listeners = new Set<() => void>()

  constructor(value: T) {
    this.#value = value
  }

  get = (): T => this.#value

  set = (value: T): void => {
    if (Object.is(value, this.#value)) return
    this.#value = value
    for (const listener of this.#listeners) listener()
  }

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }
}

/** What `read` finds in the store; it must answer the same object while nothing changed. */
export function useStore<T, R>(store: Store<T>, read: (value: T) => R): R {
  return useSyncExternalStore(store.subscribe, () => read(store.get()))
}
