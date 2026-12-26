/** What runs now: a double press does a thing once. */
export class Guard {
  #running = new Set<string>()

  /** False when it runs already. */
  start(what: string): boolean {
    if (this.#running.has(what)) return false
    this.#running.add(what)
    return true
  }

  end(what: string): void {
    this.#running.delete(what)
  }
}
