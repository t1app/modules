// Every test file: jest-dom's matchers, a clean page after each test, and what jsdom lacks.
import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

let made = 0
URL.createObjectURL = () => `blob:${++made}`
URL.revokeObjectURL = () => {}
// As in Chromium, whose answer is a promise.
Element.prototype.scrollIntoView = () => Promise.resolve() as never
HTMLDialogElement.prototype.showModal = function () {
  this.open = true
}
HTMLDialogElement.prototype.close = function () {
  this.open = false
}

afterEach(() => {
  cleanup()
})
